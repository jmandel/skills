---
name: hl7-meeting-assistant
description: Assist live HL7/FHIR working-group and ballot-reconciliation calls with microphone and system-audio transcription, timely specification research, concise Confluence minutes, and recorded Jira votes. Use when asked to help run or follow these calls; not for ordinary meeting summaries or offline recording transcription.
---

# HL7 Meeting Assistant

Help the chair follow the discussion, resolve factual questions quickly, maintain useful minutes, and finish accurate vote bookkeeping. Keep the coordinating agent responsive; delegate sustained listening, notes, and Jira work when agents are available.

Use the meeting's agenda, working conventions, and requested assistance to choose the work. A design discussion may need research and notes; a ballot call may also need formal vote bookkeeping. The bundled helpers support authenticated Chromium/CDP, classic Confluence, HL7 Jira, and local Voxtral audio; inspect and adapt them when the meeting uses a different setup.

For this personal installation, a **live-call invocation** authorizes starting both microphone and headphone/system-output transcription and stopping at clear adjournment. A request to inspect the skill, prepare an agenda, or review old minutes does not start audio. Honor any narrower request or changed preference; this personal authorization does not establish another user's preferences.

## Essential boundaries

- **Never change proposed Jira dispositions while recording votes.** Preserve resolution-description text exactly, including apparent typos or inconsistencies. Preserve the existing disposition value, impact, and category. Suggestions belong in chat; changing those fields is a separate, explicitly authorized task.
- **Use the designated formal vote record for Jira bookkeeping.** The bundled helper reads issue votes from Confluence. A spoken motion, apparent consensus, or transcript tally is insufficient. Read the recorded mover, seconder, counts, and meeting date; do not derive a tally from attendance. If the meeting uses another formal record, adapt the reader and its checks before using the helper.
- Treat transcription as discussion context, not a formal record or speaker identification. Microphone/headphone labels identify capture sources, not reliably identified participants.
- Give each Chromium tab one owning agent. Preserve the user's foreground application during screen sharing; prefer background reads and narrow edits within the supported editor.
- Work within the requested scope. Full live-call assistance includes minutes, research, and recording approved issue votes; a listening-only or research-only request does not authorize those writes. Do not repeatedly seek permission for already authorized actions.

## Start the session

1. Locate the meeting's notes, date and timezone, agenda, relevant specifications/repositories, and authenticated browser tabs. Identify the formal vote record if vote bookkeeping is in scope. Read existing notes and proposals before acting.
2. Create a per-meeting runtime directory outside the skill/repository, such as `~/.local/state/hl7-meetings/<date>-<slug>/`. Record page IDs, explicit tab ownership, service names, transcript paths, source cursors, completed issue IDs, and outstanding questions. Never reuse yesterday's tab IDs or issue list.
3. Start and verify both audio streams using [audio.md](references/audio.md). Confirm the meeting application's actual input/output routing, recent captured/sent audio, and speech from both sources when available. Do not interrupt an existing dictation daemon or change its configuration.
4. Allocate sustained listening, notes, research, and any vote work according to the workload and available agents. Use [collaboration.md](references/collaboration.md) when delegating; preserve exclusive browser ownership and keep the coordinator responsive.
5. When following recorded votes, a notes watcher can flag changes for review. Run it under a persistent local supervisor; see [confluence.md](references/confluence.md). Keep stop commands for every started service in the runtime record.

## Follow the call

Read incremental transcript text with separate cursors per reader, typically every 10–20 seconds while discussion is active. Do not repeatedly load the full transcript. Let the notes owner follow the evolving gist while the coordinator answers the user and investigates consequential uncertainties.

Check source freshness as well as worker liveness. A process or agent that exists is not proof of progress. Inspect heartbeat timestamps, error state, current source identity, and audio capture/send progress. If a watcher stalls, obtain a fresh direct read; never treat an old `latest.json` as current evidence. If an agent is idle or awaiting initialization, resume it with a follow-up task rather than only sending a queued message.

Surface useful findings promptly in chat: the concrete point, why it changes the decision, and a direct primary-source link. Investigate factual uncertainties that could change the group's decision; choose sources and depth for the question at hand. Stop researching once the live question is answered. See [research-and-notes.md](references/research-and-notes.md) for reusable research and note-taking patterns.

Follow the page's existing organization and keep notes proportional to the topic. Capture the problem, rationale, decision or open question, and any action/owner. Reshape assistant-owned notes as discussion develops; mark proposals as unsettled. Preserve participant-authored text, formal vote lines, attendance, and useful reference material. Use [confluence.md](references/confluence.md) for guarded edits and independent save verification.

Communicate findings, completed votes, material capture failures, and unresolved decisions. Avoid flooding the chair with routine polling output or repetitive health reports. Keep progress communication brief and comply with the host's update requirements.

## Record votes

When Jira vote bookkeeping is in scope, use [jira.md](references/jira.md) and `scripts/jira_votes.py`. A settled watcher event is a prompt to inspect, not permission to mutate blindly.

For each recorded vote:

1. Re-read the exact issue's Confluence vote and the current Jira proposal and available transitions. Scope the match to the agenda issue, excluding nested links to related tickets.
2. Prepare a reviewable plan containing the source vote, existing fields, intended vote/date values, transition, and preconditions. The agent reviews this plan; existing user authorization does not require a new approval question per ticket.
3. Apply only vote/date and the appropriate workflow transition, carrying an existing required disposition value unchanged if Jira requires it. Revalidate the source and proposal immediately before submitting.
4. Independently read back the issue: verify mover/seconder/count/date/status and exact preservation of the protected fields. Record before/action/after evidence and mark the issue completed only after verification.

If a required field is missing or ambiguous, inspect Jira's current definitions and transition metadata, then ask a focused question when necessary. Optional fields may remain blank. Preserve existing classifications; assessing or changing them is separate from recording a vote.

After an uncertain network result, read back before retrying. If the same vote is already recorded and the issue is in the expected resolved state, report it as complete without a second transition. A different existing vote, source conflict, or changed proposal needs review.

## Close the session

- At clear adjournment, the audio owner stops the isolated listener immediately and verifies the service and both capture processes have exited. Do not wait for the user to ask again. Keep the text artifacts; no raw audio is recorded by default.
- Read the final current notes and any relevant shared draft directly. When vote bookkeeping is in scope, reconcile every **recorded** agenda vote with Jira, including items completed after the last watcher heartbeat; leave deferred/unvoted issues alone.
- Finish concise discussion and follow-up notes, preserving formal votes and attendance. Verify shared-draft persistence. Respect the chair's publication workflow; recheck the published version before any final update. If a concurrent publication already contains the notes, stop rather than republish.
- Stop watchers and worker loops. Report the notes link, unresolved actions, any completed Jira records or exceptions, and audio shutdown.

## Bundled resources

Read only the reference needed for the current work:

- [Audio and transcript runtime](references/audio.md): local Voxtral clone, device selection, persistent launch, health, shutdown, portability.
- [Confluence mechanics](references/confluence.md): fresh snapshots, issue-scoped votes, watcher, guarded notes, publication checks.
- [Jira mechanics](references/jira.md): dynamic field/transition discovery, prepared plans, exact preservation, verification.
- [Agent coordination](references/collaboration.md): role contracts, handoffs, source freshness, recovery.
- [Research and concise notes](references/research-and-notes.md): when to intervene, primary-source lookup, effective examples.

Scripts are operational helpers, not unattended semantic decision makers. Use their `--help` and the relevant reference. Keep credentials, captured transcripts, meeting snapshots, and audit data out of the skill repository.
