# Coordination during a live call

Keep the coordinator available for the chair. Delegate work with a concrete output and explicit ownership, not broad overlapping assignments.

| Role | Owns | Sends back |
| --- | --- | --- |
| Coordinator | User conversation, issue focus, synthesis, unresolved questions | Short findings and decisions; bounded research requests |
| Audio caretaker | Isolated listener and its service/processes; no browser tabs | Transcript/status paths, startup proof, material failures, shutdown confirmation |
| Notes/research worker | One Confluence tab; optionally a separate read-only Jira research tab | Saved concise notes, fresh formal vote snapshots, relevant precedent |
| Jira writer | One dedicated Jira tab; only authorized vote transitions | Per-issue mover/seconder/count/date/status and protected-field verification |

This is a useful shape, not a required number of agents. With fewer slots, combine research with the coordinator and supervise audio through its persistent process. Do not create a worker solely to repeat the same polling another worker already does.

## Delegation contract

Pass the meeting identity/date, exact source and output paths, assigned tab IDs, requested outcome, mutation boundaries, and stop condition. Keep instructions concise. Include the disposition-preservation rule in the Jira writer's contract even if it was stated earlier in the conversation.

For research, ask a question such as “Does HTTP require a header on a 405 response, and what changes if the operation path doesn't exist?” Request the answer, exact source section, and practical implication. Do not ask for an exhaustive report while a vote is imminent.

Maintain a small runtime ownership record, for example:

```json
{
  "meeting_date": "<YYYY-MM-DD>",
  "timezone": "America/Chicago",
  "confluence": {"page_id": "<actual-id>", "owner": "notes", "tab": "<actual-tab>"},
  "jira": {"owner": "votes", "tab": "<actual-tab>"},
  "audio": {"owner": "audio", "unit": "<actual-user-unit>"},
  "watcher": {"owner": "notes", "unit": "<actual-user-unit>"},
  "completed_issues": [],
  "pending_questions": []
}
```

Tab handoffs are explicit: the previous owner confirms it has stopped acting; then update the record and assign the new owner. The watcher belongs to the Confluence owner's responsibility. Other workers consume its files or ask for a fresh snapshot. When the Jira helper performs its immediate read-only Confluence revalidation, coordinate that bounded access with the notes owner; it must not navigate or edit the tab.

## Durable progress and freshness

Use a per-meeting directory under the user's local state directory. Long-running local services should survive a tool call or conversational turn, with a bounded maximum duration and explicit stop command. Supervision is still necessary: service liveness does not establish source freshness.

Each reader gets its own transcript cursor. Keep concise checkpoints with current issue, source locations, completed votes, unresolved questions, and agent/tab ownership. Do not copy the entire transcript into every agent or every update. Do not store these runtime files in the skill itself.

Inspect timestamps against the current clock. For the default five-second notes poll, a heartbeat older than roughly 30 seconds warrants investigation. Check whether the source changed from a live editor to a published page, whether the browser navigated, and whether the watcher or owning agent actually stopped. On failure, publish an error heartbeat instead of leaving an apparently healthy old state. Before each mutation and during final audit, directly fetch the authoritative source again.

Keep the coordinating turn active while the call is running; answering one side question is not the end of the monitoring assignment. A persistent audio/watcher process captures data, but does not by itself cause an idle language-model worker to review it or update Jira.

An agent may be idle or awaiting initialization after an interrupted turn. A queued message alone may not resume it. Inspect its status and use the available follow-up/resume mechanism. On resuming, catch up from the cursor and directly refresh formal sources before mutating them. Do not tell the chair monitoring is active unless a recent heartbeat or new source output supports that statement.

## Live response discipline

Answer a new user question promptly, then continue the authorized monitoring work. Corrections such as “never change my proposed dispositions” take effect immediately for all writers; relay them and verify any already-started mutation. Do not silently expand “record this vote” into editing the argument or resolution.

Convey results, not polling logs. Useful updates include a source-backed interoperability concern, one completed vote, or a real capture failure. Routine healthy status belongs in a file. At adjournment, explicitly assign shutdown and final audit; do not let all workers assume another worker owns them.
