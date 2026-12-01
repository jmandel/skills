#!/usr/bin/env python3
"""Read and watch HL7 Confluence minutes; narrowly update an owned note bullet.

Importing this module does no I/O. Only update-note can change browser content;
it never publishes the page. Browser reads use the caller's assigned tab only.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import signal
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup, Tag

DEFAULT_ORIGIN = "https://confluence.hl7.org"
ISSUE_RE = re.compile(r"[A-Z][A-Z0-9_]*-[0-9]+")
VOTE_RE = re.compile(
    r"^(?:(?:Motion|Vote)\s*:\s*)?([^/\r\n]+?)\s*/\s*([^:\r\n]+?)"
    r"\s*:\s*([0-9]+)\s*[-\u2013]\s*([0-9]+)\s*[-\u2013]\s*([0-9]+)\s*$",
    re.IGNORECASE,
)
COUNT_RE = re.compile(r"\b[0-9]+\s*[-\u2013]\s*[0-9]+\s*[-\u2013]\s*[0-9]+\b")


class GuardError(RuntimeError):
    pass


def timestamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def normalized(value):
    return " ".join(str(value).replace("\ufeff", "").replace("\u200b", "").split())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_config(host, tab, page_id, draft_id=None, origin=DEFAULT_ORIGIN):
    if not host or not tab:
        raise GuardError("An explicit CDP host and assigned tab are required.")
    if not re.fullmatch(r"[0-9]+", str(page_id)):
        raise GuardError("page_id must be the numeric canonical Confluence page ID.")
    if draft_id is not None and not re.fullmatch(r"[0-9]+", str(draft_id)):
        raise GuardError("draft_id must be numeric.")
    parsed = urlparse(origin)
    if (parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise GuardError("Confluence origin must be an HTTPS origin without a path or credentials.")
    return {"host": host, "tab": tab, "page_id": str(page_id),
            "draft_id": str(draft_id) if draft_id is not None else None,
            "origin": origin.rstrip("/")}


# Executed again in the same synchronous task as every editor mutation. Exact
# URL components and page metadata are checked; a substring match is not identity.
IDENTITY_JS = r"""
const here = new URL(location.href);
if (here.origin !== cfg.origin) throw new Error('Assigned tab has another origin');
const meta = String(window.AJS?.Meta?.get('page-id') || '');
const urlPage = here.searchParams.get('pageId') || here.pathname.match(/\/pages\/([0-9]+)(?:\/|$)/)?.[1] || '';
const urlDraft = here.searchParams.get('draftId') || '';
if (meta && meta !== cfg.page_id) throw new Error('Assigned tab has another page ID');
if (urlPage && urlPage !== cfg.page_id) throw new Error('URL has another page ID');
if (urlDraft && (!cfg.draft_id || urlDraft !== cfg.draft_id)) throw new Error('Draft URL does not match the assigned draft ID');
if (meta !== cfg.page_id && urlPage !== cfg.page_id && !(cfg.draft_id && urlDraft === cfg.draft_id)) throw new Error('Cannot establish exact page identity');
"""


def browser_read(config):
    from cdp import CDP
    expression = r"""(async () => {
      const cfg = CONFIG;
      const checkIdentity = () => { IDENTITY };
      checkIdentity();
      const editor = window.tinymce?.get('wysiwygTextarea');
      const editorBody = editor?.getBody() || document.querySelector('#wysiwygTextarea_ifr')?.contentDocument?.body;
      const visibleBody = document.querySelector('#main-content');
      const result = {url: location.href, title: String(window.AJS?.Meta?.get('page-title') || document.title || ''),
        visibility: document.visibilityState, focused: document.hasFocus(),
        editor_html: editorBody?.innerHTML ?? null, rendered_html: visibleBody?.innerHTML ?? null};
      result.responses = await Promise.all(['current', 'draft'].map(async status => {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 10000);
        try {
          const r = await fetch('/rest/api/content/' + cfg.page_id + '?status=' + status + '&expand=body.storage,version',
            {credentials: 'same-origin', signal: controller.signal, cache: 'no-store'});
          const text = await r.text(); let data = null;
          try { data = JSON.parse(text); } catch {}
          return {requested_status: status, http_status: r.status, data};
        } catch (error) { return {requested_status: status, error: String(error)}; }
        finally { clearTimeout(timer); }
      }));
      checkIdentity();
      return result;
    })()""".replace("IDENTITY", IDENTITY_JS).replace("CONFIG", json.dumps(config))
    client = CDP(config["tab"], host=config["host"], timeout=15)
    try:
        return client.eval(expression)
    finally:
        client.close()


def issue_marker_key(tag):
    if tag.get("data-macro-name") == "jira":
        parameters = dict(part.split("=", 1) for part in tag.get("data-macro-parameters", "").split("|") if "=" in part)
        value = parameters.get("key", "").strip()
        return value if ISSUE_RE.fullmatch(value) else None
    if tag.name == "ac:structured-macro" and tag.get("ac:name") == "jira":
        parameter = tag.find("ac:parameter", attrs={"ac:name": "key"})
        value = normalized(parameter.get_text()) if parameter else ""
        return value if ISSUE_RE.fullmatch(value) else None
    if tag.name == "a" and tag.get("href"):
        url = urlparse(tag["href"])
        match = re.fullmatch(r"/browse/([A-Z][A-Z0-9_]*-[0-9]+)/?", url.path)
        if match and url.scheme in ("http", "https") and url.hostname == "jira.hl7.org":
            return match.group(1)
    return None


def own_content(tag):
    copy = BeautifulSoup(str(tag), "html.parser").find(tag.name)
    for child in copy.find_all(["ul", "ol", "table"]):
        child.decompose()
    return copy


def note_signature(html):
    soup = BeautifulSoup(html, "html.parser")
    return {"text": normalized(soup.get_text()),
            "links": [{"href": a.get("href"), "text": normalized(a.get_text())}
                      for a in soup.find_all("a")]}


def parse_votes(html, source="fixture"):
    """Extract votes only from a Jira-key-led agenda list item or table row.

    Related Jira links inside a discussion bullet do not become that agenda
    item's identity. A standalone minutes-approval motion is intentionally not
    an issue vote. Unfamiliar page layouts should be inspected, not guessed.
    """
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    linked_keys, original_markers = [], {}
    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        key = issue_marker_key(tag)
        if key:
            linked_keys.append(key)
            replacement = soup.new_tag("span")
            replacement["data-hl7-issue"] = key
            marker_id = str(len(original_markers))
            original_markers[marker_id] = str(tag)
            replacement["data-hl7-original-index"] = marker_id
            replacement.string = key
            tag.replace_with(replacement)
    candidates, agenda_roots, excluded_references = [], set(), set()
    conflicts, errors, votes, notes = [], [], [], []
    for block in soup.find_all(["li", "tr"]):
        own = own_content(block)
        markers = own.select("[data-hl7-issue]")
        keys = list(dict.fromkeys(marker["data-hl7-issue"] for marker in markers))
        if not keys:
            continue
        # A leading issue key is the agenda label. Later keys are citations.
        header = normalized(own.get_text(" ", strip=True)).lstrip("[ ")
        if not re.match(re.escape(keys[0]) + r"(?:\b|\])", header):
            continue
        if any(id(parent) in agenda_roots for parent in block.parents):
            # A key-led reference below an agenda item, including a quoted
            # historical vote, is contextual material rather than a new item.
            excluded_references.add(id(block))
            continue
        agenda_roots.add(id(block))
        if len(keys) > 1:
            for key in keys:
                conflicts.append({"issue": key, "code": "ambiguous_agenda_keys", "source": source,
                                  "message": "More than one Jira key appears in the agenda item's own label."})
            continue
        candidates.append((block, keys[0]))
    candidate_ids = {id(block): key for block, key in candidates}
    issue_counts = {}
    for block, key in candidates:
        issue_counts[key] = issue_counts.get(key, 0) + 1
        if block.name == "li":
            lines = [block] + list(block.find_all("li"))
        else:
            lines = list(block.find_all(["td", "th"], recursive=False))
        for line in lines:
            if any(id(parent) in excluded_references for parent in [line, *line.parents]):
                continue
            # The nearest enclosing agenda item owns this line. Entire
            # key-led reference subtrees have already been excluded.
            nearest = next((candidate_ids[id(parent)] for parent in [line, *line.parents]
                            if id(parent) in candidate_ids), None)
            if nearest != key:
                continue
            content = own_content(line)
            text = normalized(content.get_text(" ", strip=True))
            match = VOTE_RE.fullmatch(text)
            if match:
                mover, seconder, yes, no, abstain = match.groups()
                counts = [int(yes), int(no), int(abstain)]
                vote = f"{mover.strip()} / {seconder.strip()} : {counts[0]}-{counts[1]}-{counts[2]}"
                votes.append({"issue": key, "mover": mover.strip(), "seconder": seconder.strip(),
                              "for": counts[0], "against": counts[1], "abstain": counts[2], "vote": vote})
            elif (COUNT_RE.search(text) or re.match(r"^(?:Motion|Vote)\s*:", text, re.I)
                  or re.match(r"^[^/:]+/[^:]+:", text)):
                errors.append({"issue": key, "code": "incomplete_vote", "source": source,
                               "message": "A possible vote line does not contain an unambiguous mover / seconder : for-against-abstain.", "text": text})
            if line.name == "li" and line is not block:
                parent_list = line.parent
                if parent_list and parent_list.parent is block:
                    strong = content.find(["strong", "b"])
                    if strong and text.startswith(normalized(strong.get_text(" ", strip=True))):
                        label = normalized(strong.get_text(" ", strip=True))
                        restored = BeautifulSoup(str(line), "html.parser").find("li")
                        for marker in restored.select("[data-hl7-original-index]"):
                            original = BeautifulSoup(original_markers[marker["data-hl7-original-index"]], "html.parser")
                            marker.replace_with(original)
                        inner = "".join(str(child) for child in restored.contents)
                        notes.append({"issue": key, "label": label, "text": normalized(restored.get_text()),
                                      "html": inner, "signature": note_signature(inner)})
    for key, count in issue_counts.items():
        if count > 1:
            conflicts.append({"issue": key, "code": "duplicate_agenda_item", "source": source,
                              "message": f"The agenda contains {count} separate items for this issue."})
        recorded = [vote for vote in votes if vote["issue"] == key]
        if len(recorded) > 1:
            conflicts.append({"issue": key, "code": "multiple_votes", "source": source,
                              "message": "More than one formal vote is recorded for this agenda item."})
    return {"source": source, "votes": votes, "notes": notes, "conflicts": conflicts, "errors": errors,
            "agenda_issues": list(issue_counts), "linked_issues": list(dict.fromkeys(linked_keys)),
            "text": "\n".join(normalized(line) for line in soup.get_text("\n").splitlines() if normalized(line))}


def vote_identity(vote):
    return (normalized(vote["mover"]).casefold(), normalized(vote["seconder"]).casefold(),
            vote["for"], vote["against"], vote["abstain"])


def assemble_snapshot(raw, config):
    sources, errors, conflicts = {}, [], []
    for response in raw.get("responses", []):
        name = "published" if response["requested_status"] == "current" else "draft"
        status, data = response.get("http_status"), response.get("data")
        if name == "draft" and status in (404, 204):
            continue
        if status != 200 or not isinstance(data, dict):
            errors.append({"issue": None, "code": "source_read_failed", "source": name,
                           "message": f"Confluence {name} read failed (HTTP {status}): {response.get('error', '')}"})
            continue
        if str(data.get("id")) != config["page_id"] or data.get("status") != response["requested_status"]:
            raise GuardError(f"Confluence {name} API returned another page or status.")
        storage = data.get("body", {}).get("storage", {}).get("value")
        if not isinstance(storage, str):
            errors.append({"issue": None, "code": "missing_storage", "source": name,
                           "message": "Confluence did not return the requested storage body."})
            continue
        sources[name] = {**parse_votes(storage, name), "html": storage, "title": data.get("title"),
                         "version": data.get("version", {}).get("number"),
                         "version_when": data.get("version", {}).get("when")}
    if raw.get("editor_html") is not None:
        sources["editor"] = {**parse_votes(raw["editor_html"], "editor"), "html": raw["editor_html"]}
        selected = "editor"
    elif config.get("draft_id") and parse_qs(urlparse(raw["url"]).query).get("draftId") == [config["draft_id"]]:
        selected = "draft"
    else:
        selected = "published"
    if selected not in sources:
        raise GuardError(f"The authoritative {selected} body is unavailable; do not substitute another source silently.")
    diagnostics = []
    for name, source in sources.items():
        (errors if name == selected else diagnostics).extend(source["errors"])
        conflicts.extend(source["conflicts"])
    names = list(sources)
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            left_votes = {vote["issue"]: vote for vote in sources[left]["votes"]}
            right_votes = {vote["issue"]: vote for vote in sources[right]["votes"]}
            for issue in left_votes.keys() & right_votes.keys():
                if vote_identity(left_votes[issue]) != vote_identity(right_votes[issue]):
                    conflicts.append({"issue": issue, "code": "source_vote_disagreement", "sources": [left, right],
                                      "message": "Current source records disagree on the formal vote.",
                                      "votes": {left: left_votes[issue]["vote"], right: right_votes[issue]["vote"]}})
    # New votes in the draft are normal. Removing a vote already in the
    # current published minutes needs reconciliation, not an inferred choice.
    if selected != "published" and "published" in sources:
        selected_keys = {vote["issue"] for vote in sources[selected]["votes"]}
        for vote in sources["published"]["votes"]:
            if vote["issue"] not in selected_keys:
                conflicts.append({"issue": vote["issue"], "code": "published_vote_missing_from_active_source",
                                  "message": "The current published vote is absent from the active draft/editor."})
    title = sources.get("published", {}).get("title") or sources.get("draft", {}).get("title") or raw.get("title", "")
    dates = set(re.findall(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b", title))
    meeting_date = next(iter(dates)) if len(dates) == 1 else None
    if meeting_date:
        try:
            dt.date.fromisoformat(meeting_date)
        except ValueError:
            meeting_date = None
    chosen = sources[selected]
    result = {"observed_at": timestamp(), "state": "fresh", "page_id": config["page_id"],
              "draft_id": config.get("draft_id"), "source": selected, "url": raw["url"], "title": title,
              "meeting_date": meeting_date, "visibility": raw.get("visibility"), "focused": raw.get("focused"),
              "votes": chosen["votes"], "notes": chosen["notes"], "agenda_issues": chosen["agenda_issues"],
              "text": chosen["text"], "conflicts": conflicts, "errors": errors,
              "diagnostics": diagnostics, "sources": sources}
    result["vote_fingerprint"] = digest({"source": selected, "votes": result["votes"],
                                         "conflicts": conflicts, "errors": errors})
    return result


def read_snapshot(host, tab, page_id, draft_id=None, origin=DEFAULT_ORIGIN):
    """Fresh browser/API read. Never reads a watcher cache or changes focus."""
    config = validate_config(host, tab, page_id, draft_id, origin)
    return assemble_snapshot(browser_read(config), config)


def record_event(directory, event, **details):
    item = {"time": timestamp(), "event": event, **details}
    with (directory / "events.jsonl").open("a") as stream:
        stream.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(json.dumps(item, ensure_ascii=False), flush=True)


def watch(config, directory, poll=5, settle=15, max_duration=14400, stop_file=None, reader=read_snapshot):
    import fcntl
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stop_file = Path(stop_file) if stop_file else directory / "STOP"
    lock = (directory / "watcher.lock").open("a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        lock.close()
        raise GuardError("A watcher already owns this output directory.") from exc
    stopping = False

    def request_stop(signum, frame):
        nonlocal stopping
        stopping = True

    previous_handlers = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    started, candidate, changed_at, emitted, last_success, last_error = time.monotonic(), None, None, None, None, None
    sequence = max([int(path.stem.split("-")[1]) for path in directory.glob("settled-*.json")
                    if re.fullmatch(r"settled-[0-9]+", path.stem)] or [0])
    record_event(directory, "watcher_started", page_id=config["page_id"], poll_seconds=poll, settle_seconds=settle)
    try:
        while not stopping and not stop_file.exists() and time.monotonic() - started < max_duration:
            tick = time.monotonic()
            try:
                snapshot = reader(**config)
                last_success = snapshot["observed_at"]
                if last_error:
                    record_event(directory, "watcher_recovered", source=snapshot["source"])
                last_error = None
                fingerprint = snapshot["vote_fingerprint"]
                if fingerprint != candidate:
                    candidate, changed_at = fingerprint, time.monotonic()
                stable = time.monotonic() - changed_at >= settle
                snapshot["settled"] = stable
                snapshot["stale"] = False
                atomic_json(directory / "latest.json", snapshot)
                if stable and candidate != emitted:
                    sequence += 1
                    destination = directory / f"settled-{sequence:04d}.json"
                    atomic_json(destination, snapshot)
                    record_event(directory, "settled_votes", sequence=sequence, snapshot=str(destination),
                                 source=snapshot["source"], votes=snapshot["votes"],
                                 conflicts=snapshot["conflicts"], errors=snapshot["errors"])
                    emitted = candidate
                state = "error" if snapshot["errors"] else "conflict" if snapshot["conflicts"] else "healthy"
                heartbeat = {"time": timestamp(), "state": state, "last_success_at": last_success,
                             "stale": False, "source": snapshot["source"], "settled": stable,
                             "vote_fingerprint": candidate, "sequence": sequence,
                             "errors": snapshot["errors"], "conflicts": snapshot["conflicts"]}
            except Exception as exc:
                candidate, changed_at, emitted = None, None, None
                error = str(exc)
                if error != last_error:
                    record_event(directory, "watcher_error", error=error)
                last_error = error
                heartbeat = {"time": timestamp(), "state": "error", "stale": True,
                             "last_success_at": last_success, "settled": False,
                             "errors": [{"issue": None, "code": "read_failed", "message": error}], "sequence": sequence}
                atomic_json(directory / "latest.json", {**heartbeat, "page_id": config["page_id"], "votes": []})
            atomic_json(directory / "heartbeat.json", heartbeat)
            while not stopping and not stop_file.exists() and time.monotonic() - tick < poll and time.monotonic() - started < max_duration:
                time.sleep(min(0.25, poll))
    finally:
        stopped = {"time": timestamp(), "state": "stopped", "stale": True,
                   "last_success_at": last_success, "settled": False, "sequence": sequence}
        atomic_json(directory / "heartbeat.json", stopped)
        atomic_json(directory / "latest.json", {**stopped, "page_id": config["page_id"], "votes": []})
        record_event(directory, "watcher_stopped", sequence=sequence)
        for sig, previous in previous_handlers.items():
            signal.signal(sig, previous)
        lock.close()


def validate_note_action(action):
    if not isinstance(action, dict) or not ISSUE_RE.fullmatch(action.get("issue", "")):
        raise GuardError("A note action needs one exact Jira issue key.")
    if not isinstance(action.get("label"), str) or not normalized(action["label"]):
        raise GuardError("A note action needs a nonempty label.")
    if "expected_text" not in action:
        raise GuardError("Use expected_text=null for a new bullet, or the entire prior owned bullet text for a replacement.")
    if action["expected_text"] is not None:
        if not isinstance(action["expected_text"], str) or not normalized(action["expected_text"]):
            raise GuardError("A replacement requires the complete nonempty prior bullet text.")
        if action.get("assistant_owned") is not True:
            raise GuardError("Only replace a prior assistant-owned bullet; assert ownership from the session evidence.")
        if not isinstance(action.get("expected_html"), str) or not action["expected_html"].strip():
            raise GuardError("A replacement also requires the complete prior bullet HTML, including its link targets and formatting.")
        if COUNT_RE.search(action["expected_text"]):
            raise GuardError("A formal vote-bearing bullet cannot be replaced by the notes helper.")
    if not isinstance(action.get("html"), str) or not action["html"].strip():
        raise GuardError("A note action needs nonempty inline HTML.")
    soup = BeautifulSoup(action["html"], "html.parser")
    permitted = {"strong", "b", "em", "i", "code", "a", "br", "span"}
    for tag in soup.find_all(True):
        if tag.name not in permitted or set(tag.attrs) - ({"href", "title"} if tag.name == "a" else set()):
            raise GuardError("Note HTML permits inline text/formatting and HTTP(S) links only; no macros or nested lists.")
        if tag.name == "a":
            parsed = urlparse(tag.get("href", ""))
            if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
                raise GuardError("Note links must be absolute HTTP(S) URLs without credentials.")
    meaningful = [node for node in soup.contents if normalized(node.get_text() if isinstance(node, Tag) else node)]
    if not meaningful or not isinstance(meaningful[0], Tag) or meaningful[0].name not in ("strong", "b") or normalized(meaningful[0].get_text()) != normalized(action["label"]):
        raise GuardError("The first content in note HTML must be the exact bold label.")
    if COUNT_RE.search(soup.get_text(" ", strip=True)):
        raise GuardError("The discussion-note helper cannot insert a formal vote line.")
    return {**action, "label": normalized(action["label"]), "signature": note_signature(action["html"])}


def mutate_note(config, action):
    from cdp import CDP
    expression = r"""(() => {
      const cfg = CONFIG, action = ACTION;
      IDENTITY
      const e = window.tinymce?.get('wysiwygTextarea');
      if (!e?.getBody()) throw new Error('The assigned page is not in the live TinyMCE editor');
      const body = e.getBody(), norm = text => text.replace(/[\uFEFF\u200B]/g, '').replace(/\s+/g, ' ').trim();
      const keyOf = el => {
        if (el.getAttribute('data-macro-name') === 'jira') return (el.getAttribute('data-macro-parameters') || '').split('|').find(p => p.startsWith('key='))?.slice(4);
        if (el.tagName === 'A') { try { const u = new URL(el.getAttribute('href')); if (u.hostname === 'jira.hl7.org' && ['http:', 'https:'].includes(u.protocol)) return u.pathname.match(/^\/browse\/([A-Z][A-Z0-9_]*-[0-9]+)\/?$/)?.[1]; } catch {} }
        return null;
      };
      const candidates = [...body.querySelectorAll('li')].map(li => {
        const own = li.cloneNode(true); own.querySelectorAll('ul,ol,table').forEach(n => n.remove());
        const keys = [];
        own.querySelectorAll('[data-macro-name="jira"],a[href]').forEach(el => { const key = keyOf(el); if (key) { keys.push(key); el.replaceWith(document.createTextNode(key)); } });
        const key = keys[0];
        return key && new RegExp('^\\[?'+key+'(?:\\b|\\])').test(norm(own.textContent)) ? {li, key, unique: new Set(keys).size === 1} : null;
      }).filter(Boolean);
      const issues = candidates.filter(candidate => {
        for (let parent = candidate.li.parentElement; parent && parent !== body; parent = parent.parentElement) {
          if (candidates.some(other => other.li === parent)) return false;
        }
        return candidate.unique && candidate.key === action.issue;
      }).map(candidate => candidate.li);
      if (issues.length !== 1) throw new Error('Expected exactly one Jira-key-led agenda item for ' + action.issue);
      const issue = issues[0], lists = [...issue.children].filter(n => ['UL','OL'].includes(n.tagName));
      if (lists.length > 1) throw new Error('Multiple discussion lists require review');
      let list = lists[0] || null;
      const matches = list ? [...list.children].filter(n => n.tagName === 'LI' && norm(n.querySelector('strong,b')?.textContent || '') === action.label) : [];
      if (matches.length > 1) throw new Error('More than one bullet has this label');
      const note = matches[0] || null;
      if (action.expected_text === null && note) throw new Error('A bullet already has this label; do not append again');
      if (action.expected_text !== null && (!note || norm(note.textContent) !== norm(action.expected_text))) throw new Error('The complete prior bullet changed since review');
      if (note) {
        const expected = document.createElement('li'); expected.innerHTML = action.expected_html;
        const structure = node => node.nodeType === 1 ? [node.tagName, [...node.attributes].map(a => [a.name, a.value]).sort(), [...node.childNodes].map(structure)] : [node.nodeType, node.nodeValue];
        const contents = node => JSON.stringify([...node.childNodes].map(structure));
        if (contents(note) !== contents(expected)) throw new Error('The prior bullet markup or link targets changed since review');
      }
      if (note && /\b\d+\s*[-\u2013]\s*\d+\s*[-\u2013]\s*\d+\b/.test(norm(note.textContent))) throw new Error('Refusing to replace a vote-bearing bullet');
      const path = node => { const steps = []; while (node !== body) { steps.unshift([...node.parentNode.childNodes].indexOf(node)); node = node.parentNode; } return steps; };
      const without = node => { const copy = body.cloneNode(true); if (node) { let target = copy; for (const step of path(node)) target = target.childNodes[step]; target.remove(); } return copy.innerHTML; };
      const before = body.innerHTML, protectedBefore = without(note);
      let addedList = false, changed = note;
      e.undoManager.transact(() => {
        if (!list) { list = e.dom.add(issue, 'ul'); addedList = true; }
        if (note) e.dom.setHTML(note, action.html); else changed = e.dom.add(list, 'li', {}, action.html);
      });
      e.nodeChanged(); e.setDirty(true); e.dispatch('change');
      const protectedAfter = without(addedList ? list : changed);
      if (protectedBefore !== protectedAfter) throw new Error('Content outside the requested note changed; inspect before another action');
      return {before_html: before, after_html: body.innerHTML, note_html: changed.innerHTML,
        note_text: norm(changed.textContent), other_content_unchanged: true,
        visibility: document.visibilityState, focused: document.hasFocus()};
    })()""".replace("IDENTITY", IDENTITY_JS).replace("CONFIG", json.dumps(config)).replace("ACTION", json.dumps(action))
    client = CDP(config["tab"], host=config["host"], timeout=15)
    try:
        return client.eval(expression)
    finally:
        client.close()


def persisted_note(snapshot, action):
    sources = snapshot.get("sources", {})
    selected = "draft" if "draft" in sources else "published"
    if selected not in sources:
        return {"verified": False, "reason": "No persisted source is available."}
    source = sources[selected]
    matches = [note for note in source["notes"] if note["issue"] == action["issue"] and note["label"] == action["label"]]
    relevant_conflicts = [problem for problem in source["conflicts"] if problem.get("issue") in (None, action["issue"])]
    ok = len(matches) == 1 and matches[0]["signature"] == action["signature"] and not relevant_conflicts
    return {"verified": ok, "source": selected, "version": source.get("version"),
            "observed_at": snapshot["observed_at"], "matching_labels": len(matches), "conflicts": relevant_conflicts}


def update_note(config, action, directory, verify_seconds=90, reader=read_snapshot, mutator=mutate_note):
    import fcntl
    action = validate_note_action(action)
    action_id = digest({"config": config, "action": action})
    audit = Path(directory) / "note-actions" / action_id
    audit.mkdir(parents=True, exist_ok=True)
    state_path = audit / "state.json"
    lock = (audit / "action.lock").open("a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        lock.close()
        raise GuardError("This note action is already running.") from exc
    try:
        attempted = state_path.exists()
        request_error = None
        if not attempted:
            before = reader(**config)
            atomic_json(audit / "before.json", before)
            atomic_json(audit / "action.json", {"config": config, "action": action})
            # Once this exists, the same action can only read back its result.
            # A lost CDP response must never cause a second editor mutation.
            atomic_json(state_path, {"state": "pending", "action_id": action_id, "time": timestamp()})
            try:
                result = mutator(config, action)
                atomic_json(audit / "editor-result.json", result)
            except Exception as exc:
                request_error = str(exc)
                atomic_json(audit / "editor-result.json", {"uncertain_error": request_error})
        started, verification = time.monotonic(), {"verified": False}
        while True:
            try:
                after = reader(**config)
                verification = persisted_note(after, action)
                atomic_json(audit / "readback.json", after)
            except Exception as exc:
                verification = {"verified": False, "error": str(exc)}
            if verification["verified"] or time.monotonic() - started >= verify_seconds:
                break
            time.sleep(min(3, max(0.01, verify_seconds - (time.monotonic() - started))))
        result = {"ok": verification["verified"], "state": "verified" if verification["verified"] else "pending",
                  "action_id": action_id, "audit": str(audit), "mutation_attempted_this_run": not attempted,
                  "verification": verification, "time": timestamp()}
        if request_error:
            result["uncertain_editor_error"] = request_error
        if not verification["verified"]:
            result["message"] = "Autosave is not verified. Re-run this exact action only for readback; no mutation will be repeated. Inspect the editor and audit before changing the action."
        atomic_json(state_path, result)
        return result
    finally:
        lock.close()


def add_config(parser):
    parser.add_argument("--host", default="localhost:9334", help="CDP host:port (dedicated HL7 browser)")
    parser.add_argument("--tab", required=True, help="Assigned Confluence tab ID; no fallback or navigation")
    parser.add_argument("--page-id", required=True)
    parser.add_argument("--draft-id", help="Required when the assigned tab uses a draftId URL")
    parser.add_argument("--origin", default=DEFAULT_ORIGIN)
    parser.add_argument("--output-dir", required=True, help="Per-meeting runtime directory, outside the skill")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("snapshot", help="Read the assigned page and current/draft storage; no remote writes")
    add_config(snapshot)
    watcher = commands.add_parser("watch", help="Read-only watcher; five-second polls, fifteen-second vote settling")
    add_config(watcher)
    watcher.add_argument("--poll-seconds", type=float, default=5)
    watcher.add_argument("--settle-seconds", type=float, default=15)
    watcher.add_argument("--max-duration", type=float, default=14400, help="Bounded runtime in seconds")
    watcher.add_argument("--stop-file")
    update = commands.add_parser("update-note", help="Change one authorized assistant-owned discussion bullet, then verify autosave")
    add_config(update)
    update.add_argument("--action", required=True, help="JSON action file; see references/confluence.md")
    update.add_argument("--verify-seconds", type=float, default=90)
    args = parser.parse_args(argv)
    try:
        config = validate_config(args.host, args.tab, args.page_id, args.draft_id, args.origin)
        directory = Path(args.output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        if args.command == "snapshot":
            result = read_snapshot(**config)
            atomic_json(directory / "snapshot.json", result)
            print(json.dumps({"snapshot": str(directory / "snapshot.json"), **{key: value for key, value in result.items() if key not in ("sources", "text", "notes")}}, indent=2, ensure_ascii=False))
            return 2 if result["errors"] or result["conflicts"] else 0
        if args.command == "watch":
            if args.poll_seconds <= 0 or args.settle_seconds < 0 or args.max_duration <= 0:
                raise GuardError("Polling and maximum duration must be positive; settling cannot be negative.")
            watch(config, directory, args.poll_seconds, args.settle_seconds, args.max_duration, args.stop_file)
            return 0
        if not 0 <= args.verify_seconds <= 90:
            raise GuardError("Autosave verification must be between zero and 90 seconds.")
        result = update_note(config, json.loads(Path(args.action).read_text()), directory, args.verify_seconds)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["ok"] else 3
    except (GuardError, ValueError, OSError, KeyError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "type": type(exc).__name__}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
