# Coordination during a live call

Keep the coordinator available to the user while sustained research and note-taking proceed in the background. Delegate independent work with a concrete output and explicit ownership. Use as many roles as the workload warrants; the audio service does not necessarily need a dedicated agent.

| Responsibility | Scope | Returns to the coordinator |
| --- | --- | --- |
| Coordinator | User conversation, current topic, synthesis, task allocation | Timely findings and completed user requests |
| Research | Follow discussion; investigate related issues, specifications, contradictions, and missing considerations | Short finding, source link, decision relevance, uncertainty |
| Minutes | Follow discussion and maintain the assigned Confluence page | Saved-note status, decisions/open questions, conflicts needing attention |
| Additional task | A bounded user request, such as Jira vote bookkeeping | Verified result and any unresolved blocker |

Combine roles when capacity is limited. Separate a lengthy investigation from minutes work when it would otherwise delay updates. Avoid giving multiple workers the same polling or writing assignment.

## Delegate with enough context

Pass the current meeting/topic, relevant source paths or links, exact assigned tabs, requested outcome, write scope, and stop condition. Include constraints specific to the task, such as preserving proposed dispositions during vote recording. Give research workers discretion to notice relevant issues; do not make them wait for a separate instruction for every lookup.

For Jira work, specify whether the worker may suggest text, save chair-directed proposals, record formal votes, or perform another named workflow. If voice commands are delegated, pass the established speaker/source mapping and the exact instruction with its target issue. Keep proposed-field editing and vote-only preservation rules distinct.

For a bounded investigation, identify the uncertainty, applicable specification/release, and decision it affects. Request a concise answer with primary evidence and practical implications. Keep useful findings moving back to the coordinator while they can still influence the discussion.

Each browser tab has one owner. A handoff requires the previous owner to stop acting before reassignment. Other workers consume saved snapshots or coordinate bounded read-only access. The Confluence owner coordinates any watcher and note edits; a Jira writer owns its own Jira tab. Independent tabs and tasks can proceed in parallel.

## Keep working context small

- Give each transcript reader its own cursor and read only new text. Keep full transcripts and detailed evidence in the private runtime directory.
- Load the relevant source section or issue fields, not entire documents and tool histories by default. Follow a pointer when more detail is needed.
- Return compact findings: what was found, why it matters now, a source/artifact pointer, and any uncertainty. Do not send every search result or full transcript back to the coordinator.
- Maintain a concise checkpoint with the current topic, adopted decisions, open questions, active user tasks, artifact paths, ownership, and service stop commands. Keep completed work summarized so an agent can resume without replaying the meeting.
- Before replacing or resuming a worker, record its unfinished work and cursor position. Transfer the checkpoint and source pointers; fetch fresh evidence before an external write.

Store this state outside the skill repository. Checkpoint information is working memory, not a substitute for current Confluence or Jira state.

## Sustain and verify background work

Supervise continuous capture and watchers with a persistent process, bounded duration, and explicit stop command. Inspect recent output, heartbeat timestamps, and error state. A live process does not establish fresh data, and a capture process does not cause an idle model worker to read or act on it.

Keep the coordinating turn active while the call is running. If a worker becomes idle or stalls, inspect its status and use the available follow-up/resume mechanism; a queued message alone may not restart it. Catch up from the saved cursor and refresh source state before resuming writes. A watcher failure should expose an error state rather than leave an apparently healthy stale snapshot.

## Incorporate user steering

Answer new questions promptly and execute additional requests while preserving the ongoing background jobs. Adjust priorities or delegate the new work when needed. Relay scope changes and corrections to affected workers, including any changed write boundaries. Stop or replace the original assignment only when the user asks or the new request is incompatible with continuing it.

Convey useful findings, completed requests, and material problems. Keep routine healthy status in the runtime files. At adjournment, explicitly assign audio shutdown, final minutes verification, and completion or handoff of outstanding tasks; do not leave ownership implicit.
