---
name: hl7-meeting-assistant
description: Assist live HL7/FHIR working-group and ballot-reconciliation calls with microphone and system-audio transcription, timely specification research, concise Confluence minutes, and recorded Jira votes. Use when asked to help run or follow these calls; not for ordinary meeting summaries or offline recording transcription.
---

# HL7 Meeting Assistant

Help the chair follow the discussion, resolve factual questions quickly, maintain useful minutes, and finish accurate vote bookkeeping. Keep the coordinating agent responsive; delegate sustained listening, notes, and Jira work when agents are available.

This is a personal workflow for Josh's HL7 calls. It works with the authenticated Chromium/CDP session and local Voxtral setup, with configurable paths and identifiers. For a **live-call invocation**, Josh has authorized starting both microphone and headphone/system-output transcription and stopping at clear adjournment. A request to inspect the skill, prepare an agenda, or review old minutes does not start audio. Honor any narrower request or changed preference.

## Essential boundaries

- **Never change proposed Jira dispositions while recording votes.** Preserve resolution-description text exactly, including apparent typos or inconsistencies. Preserve the existing disposition value, impact, and category. Suggestions belong in chat; changing those fields is a separate, explicitly authorized task.
- **Only a vote actually recorded under the issue in Confluence authorizes vote bookkeeping.** A spoken motion, second, apparent consensus, transcript count, or prior issue's count is insufficient. Read the recorded mover, seconder, counts, and meeting date; do not derive a tally from attendance.
- Treat transcription as discussion context, not a formal record or speaker identification. Microphone/headphone labels identify capture sources, not reliably identified participants.
- Give each Chromium tab one owning agent. Never steal foreground focus or navigate another agent's tab. Background CDP reads, in-page authenticated requests, and narrow TinyMCE edits worked during screen sharing.
- Work within the requested scope. Full live-call assistance includes minutes, research, and recording approved issue votes; a listening-only or research-only request does not authorize those writes. Do not repeatedly seek permission for already authorized actions.

## Start the session

1. Locate the meeting's actual Confluence page/draft, meeting date and timezone, agenda issues, relevant IG/repository, and authenticated browser tabs. Read existing minutes and issue proposals. Ask only for missing information that prevents useful work; do independent preparation meanwhile.
2. Create a per-meeting runtime directory outside the skill/repository, such as `~/.local/state/hl7-meetings/<date>-<slug>/`. Record page IDs, explicit tab ownership, service names, transcript paths, source cursors, completed issue IDs, and outstanding questions. Never reuse yesterday's tab IDs or issue list.
3. Start and verify both audio streams using [audio.md](references/audio.md). Confirm the meeting application's actual input/output routing, recent captured/sent audio, and speech from both sources when available. Do not interrupt an existing dictation daemon or change its configuration.
4. Assign responsibilities using [collaboration.md](references/collaboration.md). A useful allocation is coordinator, audio caretaker, notes/research worker, and Jira writer. Combine roles when there are fewer slots; preserve exclusive browser ownership.
5. Start the notes watcher under a persistent local supervisor, not merely a tool cell whose lifetime may end. See [confluence.md](references/confluence.md). Keep audio and watcher stop commands in the runtime record.

## Follow the call

Read incremental transcript text with separate cursors per reader, typically every 10–20 seconds while discussion is active. Do not repeatedly load the full transcript. Let the notes owner follow the evolving gist while the coordinator answers the user and investigates consequential uncertainties.

Check source freshness as well as worker liveness. A process or agent that exists is not proof of progress. Inspect heartbeat timestamps, error state, current source identity, and audio capture/send progress. If a watcher stalls, obtain a fresh direct read; never treat an old `latest.json` as current evidence. If an agent is idle or awaiting initialization, resume it with a follow-up task rather than only sending a queued message.

Surface useful findings promptly in chat: the concrete point, why it changes the decision, and a direct primary-source link. Prioritize uncertainty about normative requirements, interoperability, version differences, and previously resolved related issues. Stop researching once the live question is answered. See [research-and-notes.md](references/research-and-notes.md) for the HTTP 405 example and research patterns.

Keep minutes short and organized under the relevant issue. Usually one to three substantive bullets suffice. Reshape the same assistant-owned bullets as discussion develops: problem, consequential distinction, rationale, and settled direction. Mark proposals as unsettled. Preserve participant-authored text, formal vote lines, attendance, and useful inventories. Do not turn minutes into a play-by-play or paste the transcript. Use [confluence.md](references/confluence.md) for guarded edits and independent save verification.

Communicate findings, completed votes, material capture failures, and unresolved decisions. Avoid flooding the chair with routine polling output or repetitive health reports. Keep progress communication brief and comply with the host's update requirements.

## Record votes

Use [jira.md](references/jira.md) and `scripts/jira_votes.py` for the mechanics. A settled watcher event is a prompt to inspect, not permission to mutate blindly.

For each recorded vote:

1. Re-read the exact issue's Confluence vote and the current Jira proposal and available transitions. Scope the match to the agenda issue, excluding nested links to related tickets.
2. Prepare a reviewable plan containing the source vote, existing fields, intended vote/date values, transition, and preconditions. The agent reviews this plan; existing user authorization does not require a new approval question per ticket.
3. Apply only vote/date and the appropriate workflow transition, carrying an existing required disposition value unchanged if Jira requires it. Revalidate the source and proposal immediately before submitting.
4. Independently read back the issue: verify mover/seconder/count/date/status and exact preservation of the protected fields. Record before/action/after evidence and mark the issue completed only after verification.

If a genuinely required field is missing or ambiguous, inspect Jira's inline definitions and current transition metadata. Ask a focused question before inventing an answer. Raise bookkeeping questions when an actual recorded vote needs the field, rather than interrupting an unresolved motion with hypothetical transition questions. Optional blank impact/category fields may remain blank. Conformance changes can be substantive even when they remove or relax a SHOULD; this is a question to raise, not authorization to change an existing classification. Never silently repair a proposal during a vote transition.

After an uncertain network result, read back before retrying. If the same vote is already recorded and the issue is in the expected resolved state, report it as complete without a second transition. A different existing vote, source conflict, or changed proposal needs review.

## Close the session

- At clear adjournment, the audio owner stops the isolated listener immediately and verifies the service and both capture processes have exited. Do not wait for the user to ask again. Keep the text artifacts; no raw audio is recorded by default.
- Read the final current Confluence page and any relevant shared draft directly. The editor may have become a published page. Reconcile every **recorded** agenda vote with Jira, including items completed after the last watcher heartbeat; leave deferred/unvoted issues alone.
- Finish concise discussion and follow-up notes. Preserve vote lines and historical attendance; later vote totals may be lower. Verify shared-draft persistence. Respect the chair's publication workflow; recheck the published version before any final update. If a concurrent publication already contains the notes, stop rather than republish.
- Stop watchers and worker loops. Report the completed Jira records, any exception, minutes link, and audio shutdown. Be candid about a corrected mistake; do not claim a field was never touched when it was restored.

## Bundled resources

Read only the reference needed for the current work:

- [Audio and transcript runtime](references/audio.md): local Voxtral clone, device selection, persistent launch, health, shutdown, portability.
- [Confluence mechanics](references/confluence.md): fresh snapshots, issue-scoped votes, watcher, guarded notes, publication checks.
- [Jira mechanics](references/jira.md): dynamic field/transition discovery, prepared plans, exact preservation, verification.
- [Agent coordination](references/collaboration.md): role contracts, handoffs, source freshness, recovery.
- [Research and concise notes](references/research-and-notes.md): when to intervene, primary-source lookup, effective examples.

Scripts are operational helpers, not unattended semantic decision makers. Use their `--help` and the relevant reference. Keep credentials, captured transcripts, meeting snapshots, and audit data out of the skill repository.
