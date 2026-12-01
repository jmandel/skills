# Confluence minutes and vote evidence

Use `scripts/confluence.py` for the existing HL7 Confluence minutes page in an assigned, authenticated browser tab. It reads the editor and REST storage without navigating, focusing, or publishing. Set the canonical numeric page ID and, when the tab uses `draftId=...`, that exact draft ID. A resumed draft's ID is not the canonical page ID.

## Dedicated HL7 browser

This personal workstation uses `/home/jmandel/work/hl7/chromium-profile` as Chromium's persistent **user data directory**, with CDP bound to `127.0.0.1:9334`. The neutral HL7 directory is shared across meeting projects. Keep profile data and browser logs outside the reusable skill and source repositories.

Launch the browser with the current agenda URL:

```bash
/home/jmandel/work/hl7/open-browser.sh "$HL7_AGENDA_URL"
```

The launcher runs `/usr/bin/chromium --user-data-dir=/home/jmandel/work/hl7/chromium-profile --remote-debugging-address=127.0.0.1 --remote-debugging-port=9334 --no-first-run --no-default-browser-check`, followed by its arguments. When launching from an agent, detach the process and redirect its output to a runtime log so the browser remains open after the tool call. Reuse this profile across calls; the user signs into Confluence and Jira there once, with normal session expiry thereafter.

Use `HL7_CDP_HOST=localhost:9334` for the meeting helpers. Before reusing a listener, verify its profile identity through its process arguments or `chrome://version` (Profile Path should be `/home/jmandel/work/hl7/chromium-profile/Default`). A responding CDP port alone does not identify the profile. If another browser occupies the port, inspect the conflict rather than connecting to it or closing it automatically. Do not fall back to an unqualified `chromium` launch, the personal default profile, or a different historical CDP port.

## Write tables, macros, and other formatted content

On this classic Confluence installation, the established method is browser scripting through CDP, with two different representations. Clipboard paste is unnecessary; neither Markdown tables nor raw storage markup should be pasted into the visual editor expecting automatic conversion.

- **Creating or updating published pages:** use same-origin `fetch` in the authenticated Confluence tab to call the REST API. Send XHTML-style content in `body.storage.value` with `body.storage.representation: "storage"`. Create with `POST /rest/api/content` (including the title, space key, and parent in `ancestors`); update with `PUT /rest/api/content/{page_id}` using the current title and next version. These operations publish content, so use them within the user's authorized scope and follow the fresh-read/version checks below. The bundled helper does not provide these writes.
- **Editing a live shared draft:** change the intended nodes in `window.tinymce.get('wysiwygTextarea')` through an undo transaction, then call `nodeChanged()`, `setDirty(true)`, and `dispatch('change')`. Use editor HTML, preserving the surrounding body. The `update-note` helper below implements this for narrow discussion bullets; tables and other structures require inspecting the actual editor layout. Storage macros (`ac:*` and `ri:*`) are not interchangeable with TinyMCE's editor markup. Inspect a working editor example or the installation's conversion mechanism before inserting a macro into a draft.

Tables use ordinary table markup in storage; Confluence features use native macros and resource references. For example:

```xml
<table><tbody>
  <tr><th>Topic</th><th>Follow-up</th></tr>
  <tr><td>Accession search</td><td>Review implementation examples.</td></tr>
</tbody></table>
<ac:structured-macro ac:name="expand">
  <ac:parameter ac:name="title">Background</ac:parameter>
  <ac:rich-text-body><p>Supporting context.</p></ac:rich-text-body>
</ac:structured-macro>
<ac:image><ri:attachment ri:filename="diagram.png" /></ac:image>
<ac:link><ri:attachment ri:filename="diagram.svg" />
  <ac:plain-text-link-body><![CDATA[Download SVG]]></ac:plain-text-link-body>
</ac:link>
```

Escape text and attribute values when generating storage. For page links, use an `ac:link` containing `ri:page ri:content-title="..."`; inspect existing storage for the installation's anchor/link conventions.

An unqualified attachment reference resolves on the containing page. When moving a diagram to another page, copy/upload its attachments there before removing the old displayed content, or explicitly reference the source page. Upload files as multipart `FormData` to `/rest/api/content/{page_id}/child/attachment` with `X-Atlassian-Token: no-check`; let the browser set the multipart content type. A PNG preview plus an SVG download preserves both convenient display and the original vector file.

Verify saved storage and Confluence's rendered `body.view`: check table structure, macro rendering, page/anchor links, and attachment downloads. Inspect the rendered page visually when layout matters. For draft edits, verify persisted draft content as described below; changed editor DOM alone does not establish a saved change.

## Read a current snapshot

The examples use shell variables for values discovered for this meeting; do not copy a previous meeting's IDs. `HL7_SKILL_DIR` is this installed skill directory, `HL7_RUN_DIR` is a per-meeting runtime directory outside the skill, and `HL7_PYTHON` is the Python interpreter with `scripts/requirements.txt` installed.

```bash
"$HL7_PYTHON" "$HL7_SKILL_DIR/scripts/confluence.py" snapshot \
  --host localhost:9334 --tab "$HL7_NOTES_TAB" \
  --page-id "$HL7_PAGE_ID" --draft-id "$HL7_DRAFT_ID" \
  --output-dir "$HL7_RUN_DIR/confluence"
```

Omit `--draft-id` when no draft identity is known and the tab is not a draft URL. `--origin` defaults to `https://confluence.hl7.org`; a different installation requires explicit configuration and checking its editor/API behavior. The script requires exact origin, URL ID, and available page metadata agreement. It never falls back to another tab or silently substitutes a different page. It supports the classic Confluence TinyMCE editor and `/rest/api/content/{page_id}` storage API; do not assume this works unchanged on Confluence Cloud or another editor.

`snapshot.json` contains the source HTML, parsed discussion notes, all source records, and this shared interface used by the Jira helper:

```json
{
  "observed_at": "<UTC ISO timestamp>",
  "state": "fresh",
  "page_id": "<canonical page ID>",
  "source": "editor",
  "url": "<verified Confluence URL>",
  "title": "<current meeting page title>",
  "meeting_date": "<YYYY-MM-DD or null>",
  "votes": [
    {"issue": "FHIR-123", "mover": "Alice Example", "seconder": "Bob Example",
     "for": 12, "against": 0, "abstain": 1,
     "vote": "Alice Example / Bob Example : 12-0-1"}
  ],
  "conflicts": [],
  "errors": [],
  "diagnostics": []
}
```

The importable function is `read_snapshot(host, tab, page_id, draft_id=None, origin='https://confluence.hl7.org')`. Importing performs no I/O. Its observation time comes from a fresh browser/API read, never a cache. `meeting_date` is extracted only from one unambiguous ISO date in the page title; supply the actual meeting date to the Jira helper when the title does not establish it.

Source selection uses the active editor first, the matching resumed draft when no editor body is available, otherwise the current published storage. The script also reads published and draft storage for comparison. `source` is `editor`, `draft`, or `published`.

The vote parser understands editor Jira macros, storage `ac:structured-macro` Jira keys, and rendered `jira.hl7.org/browse/...` links. It associates a vote with a Jira-key-led agenda list item or table row. Related links in discussion text do not change that identity. A nested key-led reference and its descendants are excluded, including a quoted historical vote. Deliberately nested independent agenda issues need inspection and an explicit parser adaptation; do not treat them as current votes by guessing. Standalone minutes-approval motions are not issue votes.

Only complete `mover / seconder : for-against-abstain` lines become votes. Duplicate items, multiple votes, ambiguous labels, and incomplete active-source vote lines are flagged. Different complete votes in current published, draft, and editor records are conflicts; removing an already published vote from the active editor/draft is also a conflict. A new vote absent from older published minutes is normal draft progress. Incomplete lines in a non-authoritative older source remain in `diagnostics`; they do not invalidate a complete active vote. HTTP/read failures remain blocking errors because source comparison could not be completed.

Each conflict/error has `{issue, code, message}` plus available source evidence. `issue: null` applies to the whole snapshot. Resolve an affected conflict against the chair's intended record before logging that issue. Do not choose a source merely because it agrees with the transcript. A fresh observation can still contain conflicts: `state: fresh` establishes time, not correctness.

## Keep a read-only watcher alive

```bash
"$HL7_PYTHON" "$HL7_SKILL_DIR/scripts/confluence.py" watch \
  --host localhost:9334 --tab "$HL7_NOTES_TAB" \
  --page-id "$HL7_PAGE_ID" --draft-id "$HL7_DRAFT_ID" \
  --output-dir "$HL7_RUN_DIR/confluence-watch" \
  --poll-seconds 5 --settle-seconds 15 --max-duration 14400
```

For a persistent workstation process, launch that command through the user's service manager with the absolute interpreter/script/runtime paths:

```bash
systemd-run --user --unit "$HL7_WATCH_UNIT" --collect \
  --property=RuntimeMaxSec=5h \
  "$HL7_PYTHON" "$HL7_SKILL_DIR/scripts/confluence.py" watch \
  --host localhost:9334 --tab "$HL7_NOTES_TAB" \
  --page-id "$HL7_PAGE_ID" --draft-id "$HL7_DRAFT_ID" \
  --output-dir "$HL7_RUN_DIR/confluence-watch" --max-duration 14400
```

Choose a unique unit and runtime directory for each meeting. Ensure those variables expand to actual values before launch; the helper does not discover or launch Chrome. On platforms without user systemd, use the available process supervisor with the same maximum duration and an explicit stop path.

The watcher writes files atomically: `latest.json`, `heartbeat.json`, and a new `settled-*.json` whenever the vote fingerprint has remained unchanged for 15 seconds. Ordinary discussion prose does not reset that vote timer. `events.jsonl` records changes and errors. Settled means unchanged for the interval; it does not override a conflict or prove the chair has finished recording the vote.

Watch both `heartbeat.time` and `last_success_at`; an old healthy file is stale evidence. With five-second polling, investigate an age over roughly 30 seconds, an error/conflict state, or a switch from editor to published source. Exceptions replace the latest snapshot with an error state and no usable votes. Shutdown marks it stopped and stale. Historical settled files remain as evidence, not authority for a new Jira write. The Jira writer always calls `read_snapshot` immediately before its action.

Stop by creating `STOP` in the watcher output directory, by passing a custom `--stop-file`, or by stopping the known unit:

```bash
touch "$HL7_RUN_DIR/confluence-watch/STOP"
systemctl --user stop "$HL7_WATCH_UNIT"
```

Either stop mechanism suffices. A pre-existing stop file prevents a restart; inspect it instead of silently deleting it. Confirm the final heartbeat says `stopped` and the unit exited. The watcher never changes Confluence or Jira.

## Add or refine an assistant-owned discussion bullet

Use this only within authorized note-taking scope. Keep a short gist and useful links beneath the correct issue; preserve formal vote lines, participant prose, and attendance. The helper performs one narrow TinyMCE transaction without taking focus. It supports a single direct discussion list under one uniquely identified agenda item; unfamiliar layouts require inspection.

For a new bullet, write an action JSON file outside the skill:

```json
{
  "issue": "FHIR-123",
  "label": "Follow-up:",
  "expected_text": null,
  "html": "<strong>Follow-up:</strong> Review the <a href=\"https://example.test/spec/examples\">proposed examples</a> before the next discussion."
}
```

The null expectation requires that no bullet already has this label. HTML is limited to inline text, emphasis, code, and absolute HTTP(S) links. The helper cannot insert formal vote lines, macros, tables, or nested lists.

For a replacement, freshly read the complete prior bullet from `sources.editor.notes`, retain its `text` as `expected_text` and its full `html` as `expected_html`, and set `assistant_owned: true` only when session evidence establishes that the assistant wrote that bullet. This field is an ownership assertion, not a claim that Confluence provides author metadata for individual bullets. Do not claim ownership from a familiar label. If a participant has since changed the bullet, inspect their change and preserve it; do not refresh the expected values just to defeat the guard.

Both whole text and complete HTML structure must match. The structural comparison includes link destinations and attributes while allowing equivalent entity encoding and attribute ordering. A participant's link-only correction therefore blocks a stale replacement even if the displayed text is unchanged. The helper verifies that the rest of the editor body is byte-for-byte unchanged within the transaction.

```bash
"$HL7_PYTHON" "$HL7_SKILL_DIR/scripts/confluence.py" update-note \
  --host localhost:9334 --tab "$HL7_NOTES_TAB" \
  --page-id "$HL7_PAGE_ID" --draft-id "$HL7_DRAFT_ID" \
  --output-dir "$HL7_RUN_DIR/confluence" --action "$HL7_RUN_DIR/note-action.json"
```

Before the one mutation, the helper journals the action as pending. It then releases its CDP connection and polls persisted draft storage for up to 90 seconds, reacquiring the tab only for each read. This leaves other coordinated readers able to obtain fresh evidence. Verification checks the whole saved bullet text and its links under the correct issue. If no draft exists, it checks current published storage, but the helper itself never publishes.

If autosave is delayed or a response is lost, the result is `pending`, exit code 3. Do not repeat the editor mutation. Re-running the exact same action/config/output directory performs readback only because its action journal already exists. Do not change the action or output directory to bypass that pending journal. Inspect the editor and saved audit first; report “editor changed, autosave pending” only when the editor evidence supports it. A `verified` result identifies whether the persisted source was draft or published; verified draft does not mean published minutes.

The action audit retains the pre-read, action, editor result, persisted readback, and state under `note-actions/<action-hash>/`. Keep these runtime files out of the reusable skill/repository.

## Publication and final verification

There is deliberately no publish command. If publication is authorized, first read the latest current page version, the shared draft, and the editor again. Check that participant edits, all formal votes, attendance, and intended notes survived. When using the REST update API, build the update from that freshly read content and require the next version to be exactly current version + 1; treat any version conflict as a reason to reread and reconcile. Never upload a stale full-page snapshot to overcome a conflict.

After an authorized editor Publish action, read current published storage and compare it with the intended final content. Confluence may return a draft even after publication, so publication success must come from current storage and its new version. If the chair has already published, inspect that version before any further editing or publishing. Finish the Jira audit against a fresh formal record and shut down the watcher at adjournment.
