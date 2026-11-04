#!/usr/bin/env python3
"""Prepare, apply, and audit vote-only Jira transitions through an assigned CDP tab.

Importing this module performs no browser or filesystem operations. The apply
command is the only operation that can write to Jira.
"""
import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlparse

FIELD_NAMES = {
    "vote": "Resolution Vote", "date": "Vote Date",
    "description": "Resolution Description", "impact": "Change Impact",
    "category": "Change Category",
}
SYSTEM_CHANGES = {"status", "updated", "resolutiondate", "lastViewed"}
VOTE_RE = re.compile(r"^\s*(?:Motion:\s*)?([^/\r\n]+?)\s*/\s*([^:\r\n]+?)\s*:\s*([0-9]+)\s*-\s*([0-9]+)\s*-\s*([0-9]+)\s*$")


class GuardError(RuntimeError):
    pass


class NeedInput(GuardError):
    pass


class UncertainOutcome(GuardError):
    pass


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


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


def normalize_name(value):
    return " ".join(str(value).split()).casefold()


def canonical_vote(value):
    if not isinstance(value, str):
        raise GuardError("Vote must be a recorded text value.")
    match = VOTE_RE.fullmatch(value.strip().strip("\ufeff").strip())
    if not match:
        raise GuardError("Vote must contain mover / seconder : for-against-abstain.")
    mover, seconder, yes, no, abstain = match.groups()
    if not mover.strip() or not seconder.strip():
        raise NeedInput("The recorded mover and seconder must both be identified.")
    return f"{mover.strip()} / {seconder.strip()} : {int(yes)}-{int(no)}-{int(abstain)}"


def source_vote(snapshot, config, issue):
    if snapshot.get("state", "fresh") != "fresh" or snapshot.get("source") not in {"editor", "published", "draft"}:
        raise GuardError("Expected a fresh Confluence editor or storage snapshot, not a cached/errored source.")
    if str(snapshot.get("page_id")) != str(config["page_id"]):
        raise GuardError("Confluence returned a different meeting page.")
    try:
        observed = dt.datetime.fromisoformat(snapshot["observed_at"].replace("Z", "+00:00"))
        age = (utcnow() - observed).total_seconds()
    except (KeyError, TypeError, ValueError) as exc:
        raise GuardError("Confluence snapshot has no valid observation time.") from exc
    if not -5 <= age <= 60:
        raise GuardError("Confluence snapshot is stale; obtain a fresh read, not a watcher cache.")
    for kind in ("conflicts", "errors"):
        for problem in snapshot.get(kind, []) or []:
            if isinstance(problem, dict) and problem.get("issue") not in (None, "", issue):
                continue
            raise NeedInput(f"Resolve the Confluence {kind[:-1]} before logging {issue}: {problem}")
    date = config["meeting_date"]
    dt.date.fromisoformat(date)
    source_date = snapshot.get("meeting_date")
    if not source_date:
        dates = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", snapshot.get("title", "")))
        if len(dates) == 1:
            source_date = dates.pop()
    if source_date and source_date != date:
        raise NeedInput(f"Meeting date is {date}, but the current notes identify {source_date}. Which is correct?")
    matches = [vote for vote in snapshot.get("votes", []) if vote.get("issue") == issue]
    if len(matches) != 1:
        raise NeedInput(f"Expected one unambiguous recorded issue vote for {issue}; found {len(matches)}. Do not infer it from audio.")
    vote = matches[0]
    counts = []
    for name in ("for", "against", "abstain"):
        value = vote.get(name)
        if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
            raise NeedInput(f"The recorded {name} count for {issue} is missing or ambiguous.")
        counts.append(int(value))
    text = canonical_vote(f"{vote.get('mover', '')} / {vote.get('seconder', '')} : {counts[0]}-{counts[1]}-{counts[2]}")
    if vote.get("vote") and canonical_vote(vote["vote"]) != text:
        raise GuardError("Confluence vote text and parsed names/counts disagree.")
    return {"issue": issue, "vote": text, "date": date, "page_id": str(config["page_id"]),
            "observed_at": snapshot["observed_at"], "source": snapshot.get("source"),
            "url": snapshot.get("url"), "title": snapshot.get("title"),
            "date_basis": "notes" if source_date else "explicit meeting date", "snapshot_sha256": digest(snapshot)}


def discover_fields(issue, transitions=()):
    names = dict(issue.get("names", {}))
    for transition in transitions:
        for field, metadata in transition.get("fields", {}).items():
            names.setdefault(field, metadata.get("name", ""))
    mapping = {}
    for role, label in FIELD_NAMES.items():
        found = [field for field, name in names.items() if normalize_name(name) == normalize_name(label)]
        if len(found) > 1:
            raise NeedInput(f"More than one Jira field is named {label}; identify the correct field before proceeding.")
        if found:
            mapping[role] = found[0]
        elif role in ("vote", "date"):
            raise NeedInput(f"Jira metadata does not identify {label}; inspect this instance's field configuration.")
    return mapping


def protected_fields(fields, mapping):
    allowed = SYSTEM_CHANGES | {mapping["vote"], mapping["date"]}
    return {key: value for key, value in fields.items() if key not in allowed}


def is_done(status):
    return status.get("statusCategory", {}).get("key") == "done" or normalize_name(status.get("name", "")).startswith("resolved")


def expected_destination(fields):
    name = normalize_name((fields.get("resolution") or {}).get("name", ""))
    if name in {"persuasive", "persuasive with modification", "not persuasive with modification"}:
        return "Resolved - change required"
    if name == "not persuasive":
        return "Resolved - No Change"
    return None


def already_recorded(issue, mapping, evidence):
    fields = issue["fields"]
    try:
        matches = canonical_vote(fields.get(mapping["vote"])) == evidence["vote"]
    except GuardError:
        matches = False
    target = expected_destination(fields)
    return (matches and fields.get(mapping["date"]) == evidence["date"] and is_done(fields["status"])
            and (not target or normalize_name(fields["status"]["name"]) == normalize_name(target)))


def check_existing_vote(issue, mapping, evidence):
    fields = issue["fields"]
    existing_vote, existing_date = fields.get(mapping["vote"]), fields.get(mapping["date"])
    if existing_vote is not None and str(existing_vote).strip():
        try:
            matches = canonical_vote(existing_vote) == evidence["vote"]
        except GuardError:
            matches = False
        if not matches:
            raise NeedInput("Jira already contains a different or unparseable resolution vote. Is this a correction or a new vote? Reconcile the existing tally explicitly; this helper will not overwrite it.")
    if existing_date not in (None, "") and existing_date != evidence["date"]:
        raise NeedInput("Jira already contains a different vote date. Is this a correction or a new vote? Reconcile the existing date explicitly before proceeding.")


def choose_transition(issue, transitions, mapping, selected=None):
    fields = issue["fields"]
    resolution = fields.get("resolution") or {}
    target = expected_destination(fields)
    choices = []
    missing_resolution = False
    for transition in transitions:
        metadata = transition.get("fields", {})
        destination = transition.get("to", {})
        if not {mapping["vote"], mapping["date"]} <= set(metadata):
            continue
        if destination.get("id") == fields["status"].get("id") or not is_done(destination):
            continue
        if target and normalize_name(destination.get("name")) != normalize_name(target):
            continue
        allowed = metadata.get("resolution", {}).get("allowedValues", [])
        if metadata.get("resolution", {}).get("required") and not resolution:
            missing_resolution = True
            continue
        if allowed and resolution.get("id") not in {value.get("id") for value in allowed}:
            continue
        if selected is None or str(transition["id"]) == str(selected):
            choices.append(transition)
    if len(choices) != 1:
        if not choices and missing_resolution:
            raise NeedInput("Required Jira field 'Resolution' is blank. What disposition was adopted? Have that existing proposed field populated before logging the vote.")
        options = [{"id": t.get("id"), "name": t.get("name"), "to": t.get("to", {}).get("name")} for t in transitions]
        raise NeedInput(f"Which available transition records the existing disposition without changing it? Eligible count: {len(choices)}. Available: {json.dumps(options)}")
    return choices[0]


def existing_wire_value(value, schema):
    if value is None or (isinstance(value, str) and not value.strip()) or value == []:
        raise NeedInput("A required existing Jira field is blank; have it populated before recording the vote.")
    if isinstance(value, list):
        return [existing_wire_value(item, {"type": schema.get("items")}) for item in value]
    if isinstance(value, dict):
        if schema.get("type") == "user":
            for identifier in ("name", "accountId"):
                if value.get(identifier):
                    return {identifier: value[identifier]}
        if value.get("id") is not None:
            return {"id": str(value["id"])}
        raise NeedInput("A required complex Jira field needs a supported unchanged-value representation; inspect its schema.")
    return copy.deepcopy(value)


def build_payload(issue, transition, mapping, evidence):
    values = {mapping["vote"]: evidence["vote"], mapping["date"]: evidence["date"]}
    for field, metadata in transition.get("fields", {}).items():
        if metadata.get("required") and field not in values:
            try:
                values[field] = existing_wire_value(issue["fields"].get(field), metadata.get("schema", {}))
            except NeedInput as exc:
                raise NeedInput(f"Required Jira field '{metadata.get('name', field)}': {exc}") from exc
    if not set(values) <= set(transition.get("fields", {})):
        raise GuardError("The selected transition does not expose both vote fields.")
    return {"transition": {"id": str(transition["id"])}, "fields": values}


def build_plan(config, key, issue, transitions, snapshot, selected=None):
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*-[0-9]+", key):
        raise GuardError("Invalid Jira issue key.")
    if issue.get("key") != key:
        raise GuardError("Jira returned another issue.")
    evidence = source_vote(snapshot, config, key)
    mapping = discover_fields(issue, transitions)
    check_existing_vote(issue, mapping, evidence)
    complete = already_recorded(issue, mapping, evidence)
    if not complete and not issue["fields"].get("resolution"):
        raise NeedInput("Existing proposed Resolution is blank. What disposition was adopted? Have it populated before selecting a vote-recording workflow; do not infer it from the tally.")
    transition = None if complete else choose_transition(issue, transitions, mapping, selected)
    fields = issue["fields"]
    protected = protected_fields(fields, mapping)
    return {"plan_version": 1, "prepared_at": utcnow().isoformat(), "config": config, "issue": key,
            "state": "already_recorded" if complete else "ready", "source": evidence, "field_map": mapping,
            "before_fields": fields, "protected_sha256": digest(protected),
            "proposed_fields": {field: fields.get(field) for field in ["resolution"] + [mapping[role] for role in ("description", "impact", "category") if role in mapping]},
            "transition": transition, "payload": None if complete else build_payload(issue, transition, mapping, evidence)}


class JiraClient:
    def __init__(self, config):
        self.config = config

    def evaluate(self, expression):
        from cdp import CDP
        client = CDP(self.config["jira_tab"], host=self.config["host"])
        try:
            if client.eval("location.origin") != self.config["jira_origin"]:
                raise GuardError("Assigned Jira tab has another origin; no tab fallback is permitted.")
            return client.eval(expression)
        finally:
            client.close()

    def get(self, path):
        result = self.evaluate("(async()=>{const r=await fetch(" + json.dumps(path) + ");const body=await r.text();let data=null;try{data=JSON.parse(body)}catch{}return {status:r.status,data}})()")
        if result.get("status") != 200 or not isinstance(result.get("data"), dict):
            raise GuardError(f"Jira read failed (HTTP {result.get('status')}); check the assigned authenticated tab.")
        return result["data"]

    def get_issue(self, key):
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*-[0-9]+", key):
            raise GuardError("Invalid Jira issue key.")
        result = self.get(f"/rest/api/2/issue/{key}?expand=names")
        if result.get("key") != key:
            raise GuardError("Jira returned another issue.")
        return result

    def get_transitions(self, key):
        return self.get(f"/rest/api/2/issue/{key}/transitions?expand=transitions.fields")["transitions"]

    def guarded_transition(self, plan, payload):
        mapping = plan["field_map"]
        arguments = {"key": plan["issue"], "updated": plan["before_fields"].get("updated"),
                     "status": plan["before_fields"]["status"].get("id"), "payload": payload,
                     "ignored": sorted(SYSTEM_CHANGES | {mapping["vote"], mapping["date"]}),
                     "protected": protected_fields(plan["before_fields"], mapping)}
        return self.evaluate("""(async()=>{
          const a=ARGS;
          const stable=x=>JSON.stringify((function order(v){if(Array.isArray(v))return v.map(order);if(v&&typeof v==='object')return Object.fromEntries(Object.keys(v).sort().map(k=>[k,order(v[k])]));return v})(x));
          const b=await fetch('/rest/api/2/issue/'+a.key+'?expand=names');
          if(b.status!==200)return {guard_failed:'Fresh Jira read failed',status:b.status};
          const before=await b.json();
          const protectedValues=Object.fromEntries(Object.entries(before.fields).filter(([k])=>!a.ignored.includes(k)));
          if(before.fields.updated!==a.updated||before.fields.status.id!==a.status||stable(protectedValues)!==stable(a.protected))return {guard_failed:'Jira changed since preparation',before};
          const r=await fetch('/rest/api/2/issue/'+a.key+'/transitions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(a.payload)});
          return {status:r.status,body:await r.text(),before};
        })()""".replace("ARGS", json.dumps(arguments)))


def read_source(config):
    from confluence import read_snapshot
    try:
        return read_snapshot(config["host"], config["confluence_tab"], config["page_id"], config.get("draft_id"))
    except RuntimeError as exc:
        raise GuardError(f"Fresh Confluence read failed: {exc}") from exc


def verify_protected(plan, current):
    actual = protected_fields(current["fields"], plan["field_map"])
    if digest(actual) != plan["protected_sha256"]:
        before = protected_fields(plan["before_fields"], plan["field_map"])
        changed = sorted(key for key in set(before) | set(actual) if before.get(key) != actual.get(key))
        raise GuardError(f"Proposed or other protected Jira fields changed: {changed}. Do not overwrite them; inspect and prepare again.")


def apply_plan(plan, reviewed_hash, plan_path, jira=None, snapshot_reader=read_source):
    if plan.get("plan_version") != 1 or digest(plan) != reviewed_hash:
        raise GuardError("The reviewed plan hash does not match this exact plan.")
    mapping = plan["field_map"]
    if digest(protected_fields(plan["before_fields"], mapping)) != plan["protected_sha256"]:
        raise GuardError("Plan's existing-field snapshot and hash disagree.")
    config, key = plan["config"], plan["issue"]
    jira = jira or JiraClient(config)
    plan_path = Path(plan_path)
    lock_path = plan_path.with_suffix(plan_path.suffix + ".lock")
    state_path = plan_path.with_suffix(plan_path.suffix + ".state.json")
    try:
        lock = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise GuardError("Another apply holds the plan lock. Inspect that process and Jira before removing a stale lock.") from exc
    os.write(lock, str(os.getpid()).encode())
    os.close(lock)
    try:
        evidence = source_vote(snapshot_reader(config), config, key)
        if (evidence["vote"], evidence["date"]) != (plan["source"]["vote"], plan["source"]["date"]):
            raise GuardError("Recorded Confluence vote or meeting date changed; prepare a new plan.")
        current = jira.get_issue(key)
        check_existing_vote(current, mapping, evidence)
        verify_protected(plan, current)
        if already_recorded(current, mapping, evidence):
            result = {"ok": True, "state": "already_recorded", "issue": key, "wrote": False,
                      "status": current["fields"]["status"]["name"], "vote": evidence["vote"], "date": evidence["date"],
                      "protected_fields_unchanged": True}
            if state_path.exists():
                previous = json.loads(state_path.read_text())
                if previous.get("audit"):
                    result["audit"] = previous["audit"]
                    atomic_json(Path(previous["audit"]) / "reconciliation.json", {"result": result, "after": current})
                atomic_json(state_path, result)
            return result
        if state_path.exists():
            previous = json.loads(state_path.read_text())
            raise UncertainOutcome(f"This plan already attempted a write ({previous.get('state')}). Fresh readback is not the requested final state. Reconcile Jira/history before another plan; do not retry blindly.")
        if plan["state"] != "ready":
            raise GuardError("An already-recorded plan cannot initiate a new transition; prepare again.")
        if current["fields"].get("updated") != plan["before_fields"].get("updated") or current["fields"]["status"] != plan["before_fields"]["status"]:
            raise GuardError("Jira changed since preparation; prepare a fresh plan.")
        transitions = jira.get_transitions(key)
        fresh_mapping = discover_fields(current, transitions)
        if fresh_mapping != mapping:
            raise GuardError("Jira field metadata changed; prepare again.")
        transition = choose_transition(current, transitions, mapping, plan["transition"]["id"])
        payload = build_payload(current, transition, mapping, evidence)
        if payload != plan["payload"] or transition["to"] != plan["transition"]["to"]:
            raise GuardError("The permitted workflow payload changed; prepare again.")
        # Metadata reads can take time. Revalidate the actual source again close to POST.
        evidence = source_vote(snapshot_reader(config), config, key)
        if (evidence["vote"], evidence["date"]) != (plan["source"]["vote"], plan["source"]["date"]):
            raise GuardError("Recorded Confluence vote or meeting date changed during review; prepare again.")
        audit = plan_path.parent / (plan_path.stem + ".audit") / (utcnow().strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8])
        atomic_json(audit / "before.json", current)
        atomic_json(audit / "action.json", {"reviewed_plan_sha256": reviewed_hash, "source": evidence, "payload": payload})
        atomic_json(state_path, {"state": "pending", "audit": str(audit), "issue": key})
        response, request_error = None, None
        try:
            response = jira.guarded_transition(plan, payload)
            atomic_json(audit / "response.json", response)
        except Exception as exc:
            request_error = str(exc)
            atomic_json(audit / "response.json", {"uncertain_error": request_error})
        try:
            after = jira.get_issue(key)
            atomic_json(audit / "after.json", after)
        except Exception as exc:
            atomic_json(state_path, {"state": "uncertain", "audit": str(audit), "error": str(exc)})
            raise UncertainOutcome(f"Write outcome cannot be verified. Audit: {audit}. Read Jira before any further action.") from exc
        try:
            verify_protected(plan, after)
        except GuardError:
            atomic_json(state_path, {"state": "conflict", "audit": str(audit)})
            raise
        expected_status = transition["to"]["id"]
        fields = after["fields"]
        if (fields["status"]["id"] == expected_status and fields.get(mapping["vote"]) == evidence["vote"]
                and fields.get(mapping["date"]) == evidence["date"]):
            result = {"ok": True, "state": "verified", "issue": key, "wrote": True,
                      "status": fields["status"]["name"], "vote": evidence["vote"], "date": evidence["date"],
                      "protected_fields_unchanged": True, "reconciled_after_uncertain_response": bool(request_error), "audit": str(audit)}
            atomic_json(audit / "verification.json", result)
            atomic_json(state_path, result)
            return result
        state = "uncertain" if request_error else "not_applied"
        atomic_json(state_path, {"state": state, "audit": str(audit), "response": response, "error": request_error})
        raise UncertainOutcome(f"The requested final state was not verified ({state}). No retry was attempted. Inspect {audit} and Jira before another action.")
    finally:
        lock_path.unlink(missing_ok=True)


def audit_votes(config, keys=None, jira=None, snapshot_reader=read_source):
    snapshot = snapshot_reader(config)
    jira = jira or JiraClient(config)
    keys = keys or sorted({vote["issue"] for vote in snapshot.get("votes", [])})
    results = []
    for key in keys:
        try:
            evidence = source_vote(snapshot, config, key)
            issue = jira.get_issue(key)
            mapping = discover_fields(issue)
            fields = issue["fields"]
            results.append({"issue": key, "ok": already_recorded(issue, mapping, evidence),
                            "status": fields["status"]["name"], "disposition": (fields.get("resolution") or {}).get("name"),
                            "recorded_vote": evidence["vote"], "jira_vote": fields.get(mapping["vote"]),
                            "meeting_date": evidence["date"], "jira_date": fields.get(mapping["date"]),
                            "protected_sha256": digest(protected_fields(fields, mapping))})
        except GuardError as exc:
            results.append({"issue": key, "ok": False, "error": str(exc)})
    return {"ok": bool(results) and all(item["ok"] for item in results), "read_at": utcnow().isoformat(), "issues": results}


def add_config(parser):
    parser.add_argument("--host", required=True, help="CDP host:port; only assigned tabs are used")
    parser.add_argument("--jira-tab", required=True)
    parser.add_argument("--confluence-tab", required=True)
    parser.add_argument("--page-id", required=True)
    parser.add_argument("--draft-id")
    parser.add_argument("--meeting-date", required=True, help="Date in the meeting minutes, YYYY-MM-DD")
    parser.add_argument("--jira-origin", default="https://jira.hl7.org")


def config_from(args):
    dt.date.fromisoformat(args.meeting_date)
    origin = urlparse(args.jira_origin)
    if origin.scheme != "https" or not origin.netloc or origin.path not in ("", "/") or origin.query or origin.fragment or origin.username:
        raise GuardError("Jira origin must be an HTTPS origin without a path or credentials.")
    return {name: getattr(args, name) for name in ("host", "jira_tab", "confluence_tab", "page_id", "draft_id", "meeting_date")} | {"jira_origin": args.jira_origin.rstrip("/")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="Read source/Jira and save a reviewable plan; no remote writes")
    add_config(prepare)
    prepare.add_argument("--issue", required=True)
    prepare.add_argument("--transition-id", help="Select only when fresh metadata presents an ambiguous workflow choice")
    prepare.add_argument("--out", required=True)
    apply = commands.add_parser("apply", help="Apply this exact reviewed vote-only plan")
    apply.add_argument("plan")
    apply.add_argument("--reviewed-sha256", required=True)
    audit = commands.add_parser("audit", help="Freshly compare recorded notes votes with Jira; no remote writes")
    add_config(audit)
    audit.add_argument("--issues", nargs="+")
    audit.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            config = config_from(args)
            snapshot = read_source(config)
            client = JiraClient(config)
            plan = build_plan(config, args.issue, client.get_issue(args.issue), client.get_transitions(args.issue), snapshot, args.transition_id)
            output = Path(args.out)
            if output.exists() or output.with_suffix(output.suffix + ".state.json").exists():
                raise GuardError("Plan path already exists. Use a new plan path; retain earlier audit evidence.")
            atomic_json(output, plan)
            result = {"ok": True, "plan": str(output), "plan_sha256": digest(plan), "state": plan["state"],
                      "issue": plan["issue"], "vote": plan["source"]["vote"], "date": plan["source"]["date"],
                      "transition": None if not plan["transition"] else {key: plan["transition"][key] for key in ("id", "name", "to")}, "payload": plan["payload"]}
        elif args.command == "apply":
            result = apply_plan(json.loads(Path(args.plan).read_text()), args.reviewed_sha256, args.plan)
        else:
            result = audit_votes(config_from(args), args.issues)
            if args.out:
                atomic_json(args.out, result)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result.get("ok") else 2
    except (GuardError, ValueError, OSError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "type": type(exc).__name__}), file=sys.stderr)
        return 3 if isinstance(exc, UncertainOutcome) else 2


if __name__ == "__main__":
    raise SystemExit(main())
