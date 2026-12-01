---
name: hl7-meeting-assistant
description: Assist live HL7/FHIR working-group and ballot calls with proactive background research, evolving Confluence minutes, and responsive handling of additional user tasks. Use when asked to help follow or support these calls; not for ordinary meeting summaries or offline transcription.
---

# HL7 Meeting Assistant

Run a few steady background jobs throughout the call: follow the discussion, surface useful context, and keep the minutes current. Keep the coordinating agent's context small so it can respond quickly and take on additional user requests. Parallelize independent work when agents are available; choose roles for the workload rather than imposing a fixed team.

Honor the user's requested scope; listening-only or research-only instructions narrow these defaults.

## Core background work

**Surface relevant context proactively.** Follow the agenda and evolving discussion without waiting for a research question. Look for related issues and prior decisions, applicable technical specifications, contradictions, and consequential considerations the group may be missing. Investigate the points most likely to change the decision. Bring back a concise finding, its implication, and a direct source link; distinguish evidence from inference or an open question. Keep searches bounded to the live topic. See [research-and-notes.md](references/research-and-notes.md).

**Keep Confluence minutes current.** Write and refine concise notes as the discussion develops. Capture the problem, important rationale, settled direction or open question, and established actions/owners. Reshape assistant-owned notes instead of appending a transcript-like sequence. Follow the page's existing structure, preserve participant contributions and formal records, and verify that edits persist. See [confluence.md](references/confluence.md).

**Stay responsive to the user.** Answer questions and carry out additional tasks while the background work continues. Delegate a bounded task or adjust responsibilities when needed. A side request normally steers the active assignment; it does not silently end listening or note-taking. Relay corrections and changed scope to affected workers promptly.

## Start and sustain the session

For this personal installation, use the dedicated Chromium profile at `/home/jmandel/work/hl7/chromium-profile`, with CDP at `localhost:9334`. See [browser setup](references/confluence.md#dedicated-hl7-browser) for the launcher and profile verification. Do not substitute the personal Chromium profile when reopening the meeting browser.

Locate the current agenda, notes page, meeting date/timezone, relevant specifications or repositories, and authenticated browser tabs. Read enough existing material to understand the live topic. Use current page/tab identities; do not reuse a prior meeting's state.

For this personal installation, invoking the skill for a **live call** authorizes microphone and headphone/system-output transcription, with shutdown at clear adjournment. Inspecting the skill or preparing an agenda does not start audio. Honor narrower requests or changed preferences; this authorization does not establish another user's preferences. Use [audio.md](references/audio.md) to verify actual routing, start the isolated listener, and check fresh capture/send progress without interrupting an existing dictation daemon. When a browser meeting tab is open and remote-speaker or meeting-chat context helps follow the call, use [meeting-platform-dom.md](references/meeting-platform-dom.md) and `scripts/meeting_dom_monitor.py` for read-only speaker-span and posted-chat attribution (discussion context only, never a formal vote record), and run `stop` at adjournment.

Keep runtime files outside the skill/repository. Record the notes location, current topic, transcript/cursor paths, service stop commands, worker/tab ownership, and unfinished tasks. Use a persistent supervisor for continuous capture or watchers, with a bounded lifetime and explicit shutdown. A vote watcher is useful when vote bookkeeping is requested; it is not required for every meeting.

Use [collaboration.md](references/collaboration.md) to assign independent research and note-taking work. Give each browser tab one owner and preserve foreground focus during screen sharing. The bundled browser helpers target classic Confluence and HL7 Jira; inspect and adapt them for a different editor or workflow.

## Protect context and responsiveness

Read incremental transcript batches with separate cursors for each reader. Keep full transcripts, source documents, and detailed tool output in files; load only relevant excerpts. Workers return short findings with source links, saved-note status, and blockers rather than their full working history. Keep a compact checkpoint of the current topic, decisions, open questions, active tasks, and artifact locations so work can resume without replaying the call.

Maintain the background loop until adjournment or an explicit stop. Check recent output and source freshness as well as process/agent status; a running capture service is not proof that anyone is reviewing the discussion. Recover a stalled reader from its cursor and a fresh source read. Resume idle workers through the available follow-up mechanism. Share useful findings and material problems promptly; keep routine polling logs out of the user's conversation.

## Zulip discussion and review

Search Zulip for prior discussion and implementer feedback when it can inform the meeting. Read [Zulip access](references/zulip.md) for the local git-ignored credentials location, bounded search/read commands, and requested posting or editing. Research alone does not authorize sending messages.

## Additional tasks and formal records

Carry out additional tasks within the user's requested scope. Consult only the mechanics needed for that task. Do not impose vote bookkeeping on a discussion-only call or require a new approval for an already authorized action.

For help choosing classifications, drafting dispositions, or populating Jira resolution screens, read [the HL7 resolution guide](references/jira-resolution-guide.md). It explains workflow states, disposition choices, category versus impact, and chair-directed voice commands. When authorized, save proposed fields through Propose Disposition and verify them; distinguish that draft from a formally adopted resolution. Establish the designated speaker from session context rather than assuming every microphone segment is a chair instruction.

For requested Jira vote recording, use [jira.md](references/jira.md) and `scripts/jira_votes.py`:

- Use a fresh vote from the designated formal record, scoped to the exact issue. Transcription supplies discussion context, not an authoritative tally or reliable speaker identification.
- Preserve the proposed disposition, complete resolution description, impact, category, and other protected fields. Recording a vote is not permission to revise the proposal.
- Review the prepared action, revalidate the source and current issue, then independently verify the result. After an uncertain response, read back before retrying.

The bundled vote reader uses Confluence; a different formal source requires adapting its reader and checks. Preserve participant-authored notes, attendance, and formal vote lines during all minutes work. Respect the chair's publication workflow and verify the current page/draft before a final update.

## Close the session

At clear adjournment, stop the isolated listener immediately and verify both capture processes have exited. When browser DOM monitoring was active, take a final snapshot before closing the meeting tab, run `scripts/meeting_dom_monitor.py stop`, and compile the unified Markdown call record outside the skill repository (see [meeting-platform-dom.md](references/meeting-platform-dom.md)). Finish and verify concise minutes and follow-ups. Reconcile any additional tasks, including a final recorded-vote audit when requested. Stop watchers and worker loops, then report the notes link, useful unresolved items, task outcomes, and audio shutdown.

Keep credentials, transcripts, meeting snapshots, and audit data outside the reusable skill repository. Scripts support reliable operations; agents still interpret the discussion and decide which findings merit attention.
