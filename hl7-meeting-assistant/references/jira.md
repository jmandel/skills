# Recording Jira votes

Use this workflow when authorized to log a working-group or ballot resolution vote. A vote recorded under the issue in the designated Confluence meeting notes is the authority. Audio, discussion summaries, proposed wording, attendance counts, and another issue's vote do not authorize a Jira update. Exclude approval of the previous meeting's minutes.

The Jira `resolution` field may already contain the **proposed disposition while status is Triaged**. Preserve it. Logging a vote does not authorize revising the resolution description, disposition, impact, category, or other proposed fields. Wording concerns do not block logging an otherwise complete vote. Do not repair, normalize, or supplement proposed text, even when a discrepancy seems obvious.

## Prepare, apply, audit

The helper uses the assigned authenticated browser tabs and in-page Jira REST requests. It does not extract credentials, navigate tabs, or bring a tab to the foreground. Its Confluence reads are bounded and release the source connection before Jira work. Coordinate tab ownership with the notes worker; do not select the first matching browser tab.

`prepare` reads Confluence directly, then reads the current Jira issue and transition metadata. Do not supply a cached watcher file as the source. Supply the actual meeting date explicitly; the helper cross-checks a reliable date from the notes title/metadata. A date absent from the title is not permission to substitute today's date.

From the skill directory, with the session's tab/page identifiers and a private run directory already set:

```bash
python scripts/jira_votes.py prepare \
  --host "$HL7_CDP_HOST" \
  --jira-tab "$HL7_JIRA_TAB" \
  --confluence-tab "$HL7_NOTES_TAB" \
  --page-id "$HL7_PAGE_ID" \
  --meeting-date "$HL7_MEETING_DATE" \
  --issue "$HL7_ISSUE" \
  --out "$HL7_RUN_DIR/issue-plan.json"
```

Add `--draft-id` only when the assigned draft ID is known. The default Jira origin is `https://jira.hl7.org`; `--jira-origin` can identify another explicitly assigned HTTPS origin.

Inspect the saved plan and printed payload. It contains the recorded vote, current fields, proposed-field snapshot, hashes, workflow destination, and proposed request. Review means checking the requested vote and permitted changes, not editing the proposed disposition. The payload may contain only the vote/date and unchanged existing values required by that workflow screen. If authorization to log votes already exists, this plan review does not require another user confirmation.

Pass the exact `plan_sha256` returned by prepare after reviewing that plan:

```bash
python scripts/jira_votes.py apply "$HL7_RUN_DIR/issue-plan.json" \
  --reviewed-sha256 "$HL7_PLAN_SHA256"
```

Apply reads the source again, checks the issue and current workflow metadata, and rechecks the source immediately before the write. It guards Jira's `updated`, status, and all protected fields in a final GET before POST. A concurrent edit causes a stop and fresh preparation. This optimistic check reduces the race window; it is not a server-side atomic compare-and-swap.

Audit at the end of the meeting against a fresh authoritative source:

```bash
python scripts/jira_votes.py audit \
  --host "$HL7_CDP_HOST" \
  --jira-tab "$HL7_JIRA_TAB" \
  --confluence-tab "$HL7_NOTES_TAB" \
  --page-id "$HL7_PAGE_ID" \
  --meeting-date "$HL7_MEETING_DATE" \
  --out "$HL7_RUN_DIR/final-jira-audit.json"
```

Audit checks every recorded issue vote by default; `--issues` limits it to specified keys. It performs no Jira writes. A fresh audit can catch votes missed when a watcher stopped or a conversation was interrupted. Audit establishes current vote/status/date agreement; use each apply's before/after evidence to establish preservation of the original proposal.

## Field and workflow discovery

Read `/rest/api/2/issue/{key}?expand=names` and `/rest/api/2/issue/{key}/transitions?expand=transitions.fields`. The helper discovers custom fields by their display names and inspects each transition's fields, required flags, allowed values, and destination. These identifiers are HL7 Jira configuration hints, not constants to force into a request:

| Display name | Observed HL7 Jira identifier | Handling |
|---|---|---|
| Resolution Vote | `customfield_10510` | `Mover / Seconder : For-Against-Abstain` |
| Vote Date | `customfield_10525` | Meeting date, `YYYY-MM-DD` |
| Resolution | `resolution` | Existing disposition; carry its current ID only when required |
| Resolution Description | `customfield_10618` | Preserve the complete string, including line endings |
| Change Impact | `customfield_10511` | Preserve existing value, including null |
| Change Category | `customfield_10512` | Preserve existing value, including null |
| Specification | `customfield_11302` | Carry the existing array only if required |
| Work Group | `customfield_11400` | Preserve; do not infer another work group |

Observed workflows provide useful names to recognize, but always use the freshly returned transition ID:

- `Will Update Spec` led to `Resolved - change required` for Persuasive, Persuasive with Modification, and Not Persuasive with Modification. It required the existing `resolution` value. An observed ID was `3`.
- `Reject Request` led to `Resolved - No Change` for Not Persuasive. It exposed vote/date without requiring another resolution submission. An observed ID was `5`.
- `Admin Resolved` can expose metadata on an already resolved issue and require existing reporter, summary, specification, and resolution. An observed ID was `306`. It is **not** the normal vote-logging path; a separate explicit correction request is needed before using it.

If more than one eligible transition remains, inspect the live metadata and select a reviewed choice with `prepare --transition-id`. A missing required existing field must be surfaced as a focused question. Do not invent a disposition or silently fill an optional field. Impact and category can legitimately remain blank; the observed no-change workflow accepted both as null.

## Preservation, duplicates, and uncertain outcomes

- An already resolved issue with the same recorded vote/date is reported as already recorded, without another write. Matching partial vote/date on an unresolved issue may complete its reviewed transition.
- A nonblank different vote/date requires reconciliation. The helper does not overwrite an earlier tally as a side effect of logging another vote.
- Apply rebuilds its payload from current metadata. It cannot add a description or impact change by editing the plan payload. Populated required fields are serialized unchanged; absent required values stop the operation.
- All fields except vote/date and workflow/read-system fields (`status`, `updated`, `resolutiondate`, `lastViewed`) are protected. Exact before/after comparison includes disposition, complete description, impact, and category. No comments are added.
- The audit directory holds before, action, response, after, and verification records. Keep plans, transcripts, and audit records outside the public skill repository.
- If POST times out or its response is uncertain, read Jira back first. A matching destination, vote/date, and preserved fields establishes success without a retry. Otherwise stop; the attempt state blocks a blind second POST. Do not evade it by making another plan until Jira/current history resolves the uncertainty.
- A plan lock prevents concurrent applies of that plan. Inspect its process and Jira before removing an abandoned lock. Multiple workers still need explicit issue ownership; separate plan files are not a server-side idempotency mechanism.
- Surface an accidental change and restore the exact prestate when the authorized scope supports it and an exact guard proves the current value is still the agent's edit. An existing instruction to preserve the original ordinarily authorizes correcting the agent's own deviation without another approval. Ask only when the original value, authority, or current ownership is uncertain. Never overwrite an intervening user edit or automatically roll back an unknown concurrent change.

## Impact and category reference

These definitions come from HL7 Jira's inline help for **Change Impact** and **Change Category**, with option identifiers available in transition metadata. They support a separately requested classification discussion; they do not authorize changing metadata while logging a vote.

| Field option | Meaning from Jira help | Observed option ID |
|---|---|---|
| Non-substantive | Code changes should not be needed, although clarified interpretation can lead to them | `10305` |
| Compatible, substantive | Existing data stays valid; supporting new data may require code changes | `10314` |
| Non-compatible | Existing data may become invalid; code changes and conversion may be required | `10325` |
| Clarification | Improves understanding without a functional change | `10420` |
| Correction | Fixes a deficiency that prevents the specification working as designed | `10326` |
| Enhancement | Adds capability | `10306` |

Changing or removing an explicit conformance requirement, including a SHOULD, can be substantive. A reference-only edit is not automatically non-substantive if it removes a local requirement. Preserve the author's classification in vote-only work; do not infer a replacement from this guidance.
