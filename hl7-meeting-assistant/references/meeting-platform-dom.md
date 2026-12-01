# Meeting-platform DOM speaker spans and chat

Use `scripts/meeting_dom_monitor.py` when a call runs in a browser tab and you want remote-speaker attribution, raised-hand state, or posted meeting chat alongside the audio transcript. Everything is strictly read-only on the assigned meeting tab via `scripts/cdp.py`.

## Why event-driven spans beat coarse polling

Audio transcription distinguishes local microphone input from headphone/system output, not individual remote voices. Polling the meeting DOM every few seconds misses short interjections ("second", "agree", quick clarifications), blurs turn boundaries, and generates noisy CDP traffic.

Instead, install an idempotent in-page recorder (`window.__meetingDomTracker`) that combines framework event callbacks with a `MutationObserver` on committed DOM class/attribute transitions:

- Records exact millisecond `start_ms` / `end_ms` / `duration_ms` spans in a bounded in-page ring buffer (`--max-events`, default `2000`, counting any overflow in `dropped_events`).
- Exposes `.drain()` so periodic read-only CDP calls harvest accumulated spans, current active speakers, raised hands, roster count, and posted chat into JSONL files outside the skill repository.
- Exposes `.stop()` to unsubscribe listeners, disconnect the `MutationObserver`, flush any still-open spans, and remove the tracker at adjournment.

## Cross-platform discovery methodology

When adapting this pattern to Teams Web, Zoom Web, Google Meet, or Webex, follow the same five-step discovery check on a live test tab:

1. **Find committed DOM cues.** Inspect active speaker rings/outlines, tile display names, raised-hand badges, and the posted-chat message container. Explicitly exclude compose and draft editors (`[contenteditable="true"]`, `[role="textbox"]`, `textarea`, `input`, rich-text editor wrappers) so unsent typing is never captured. Prefer `textContent` over `innerText` when reading posted-chat containers so messages and anchor labels are still captured when the chat sidebar is collapsed or hidden.
2. **Inspect framework component state for call-wide APIs.** Walk React Fiber (`memoizedProps` / `memoizedState`), Vue component instances, or Angular debug contexts to locate a stable call service exposing dominant-speaker events, current dominant-speaker queries, and the full participant roster. A call-wide API captures speakers, roster changes, and raised hands even when the participant panel is closed or tiles are paginated off-screen. Also check whether the platform streams live captions into DOM/JS state (for example, Teams Web's `isTranscribing()` can be `true` server-side without exposing caption text in the DOM unless the Live Captions UI is enabled).
3. **Avoid the React double-buffering gotcha.** Never read fast-changing booleans (such as `isSpeaking`) directly from `el.__reactFiber$`. React alternates between current and work-in-progress fibers across renders, so reading a cached fiber property frequently returns stale values. Use the fiber only once to grab a stable service object reference, then rely on framework event callbacks and committed DOM (`classList` or computed styles).
4. **Distinguish speech from video state.** Verify both audio-only and camera-on participants when testing selectors. Never treat a camera-active, video-stream, or hover class as a speaking indicator.
5. **Respect safety and authority boundaries.** Inspection must stay strictly read-only: no clicks, focus changes, mic/camera toggles, navigation, or visible DOM mutations. Keep speaker spans and chat snapshots outside the skill repository. Treat speaker spans as **discussion-attribution context only** — never as an authoritative vote tally, attendance record, or mover/seconder source (use the meeting's designated written record for formal votes).

## Verified Teams Web implementation (`teams.microsoft.com/light-meetings/...`)

`scripts/meeting_dom_monitor.py --platform teams` implements two complementary speaking signals plus posted-chat and roster reads:

- **Call-wide dominant speaker and roster (`activeCallApi`):** Located once from `[data-tid="stage-layouts-renderer"]` via its React Fiber (`memoizedProps` / `memoizedState`). Subscribes to `activeCallApi.onDominantSpeakerInfoChanged(...)`, reconciles with `activeCallApi.dominantSpeakerInfo()`, and resolves participant IDs, full roster count, and raised hands via `activeCallApi.participants()` without opening the participant pane. Emits `dominant_start` and `dominant_span` events.
- **Per-tile speaking outlines (committed DOM):** A `MutationObserver` watches class/subtree changes affecting `[data-tid="voice-level-stream-outline"]`. Presence of the committed `vdi-frame-occlusion` class on that outline element marks active speech (valid for both audio-only and video-on tiles). Tile metadata and display names are resolved via `el.closest('[data-stream-type]')`. Emits `tile_start` and `tile_span` events.
- **Posted chat (`[data-tid="message-pane-list-runway"]`):** Reads posted chat items inside the message runway only (using `textContent` so messages remain readable even when the chat sidebar is collapsed), inherits the author across grouped consecutive messages, extracts absolute `http://`/`https://` links (`links: [{"text", "href"}]`), and skips any compose/draft editor node. New messages are deduplicated in `<output-dir>/state.json` and appended to `<output-dir>/chat.jsonl`.

## Usage

Choose a per-meeting runtime directory outside the skill repository (for example, the same session directory used for live audio) and pass the meeting tab's CDP target ID:

```bash
HL7_SKILL_DIR="$HOME/.agents/skills/hl7-meeting-assistant"
HL7_DOM_DIR="$HOME/.local/state/hl7-meeting-assistant/$HL7_SESSION_ID/dom"

# Single-shot install, drain, and current-state snapshot:
python3 "$HL7_SKILL_DIR/scripts/meeting_dom_monitor.py" snapshot \
  --tab "$HL7_MEETING_TAB" --output-dir "$HL7_DOM_DIR"

# Poll immediately (equivalent single-shot drain, --max-wait 0):
python3 "$HL7_SKILL_DIR/scripts/meeting_dom_monitor.py" poll \
  --tab "$HL7_MEETING_TAB" --output-dir "$HL7_DOM_DIR" --max-wait 0

# Block up to 30s until a speaker span, posted chat message, or raised-hand change arrives:
python3 "$HL7_SKILL_DIR/scripts/meeting_dom_monitor.py" wait \
  --tab "$HL7_MEETING_TAB" --output-dir "$HL7_DOM_DIR" --max-wait 30 --interval 2
```

Use `--host` if the meeting browser is not on `localhost:9334`, and `--origin` to override the default `https://teams.microsoft.com` origin check (must be an exact `https://host[:port]` origin without path or credentials).

Output files in `$HL7_DOM_DIR`:

- `speakers.jsonl`: appended `dominant_start`, `dominant_span`, `tile_start`, and `tile_span` records with millisecond and ISO-8601 UTC timestamps (`start_iso`, `end_iso`, `captured_at`) for correlation with `transcript.txt`.
- `chat.jsonl`: deduplicated posted chat messages (`id`, `author`, `timestamp`, `text`, `links`, `observed_at`), where `links` contains extracted absolute `http://`/`https://` `{"text", "href"}` objects.
- `hands.jsonl`: raised-hand transitions (`hand_raised` / `hand_lowered` with ISO `timestamp` and `participant`).
- `roster_events.jsonl`: initial baseline `present` snapshot plus subsequent participant `joined` / `left` transitions with ISO `timestamp` and `participant`.
- `roster.json`: cumulative sorted attendee list (`attendees`), currently present participants (`current_attendees`, `current_count`), and first/last-seen timestamps.
- `state.json`: deduplication keys and last observed raised-hand / roster state.

## Closeout sequence and compiled call record

At clear adjournment, run closeout in order **before closing the meeting tab** so late chat messages, final roster state, and open speaker spans are flushed cleanly:

1. Take a final DOM `snapshot` while the meeting tab is still open.
2. Stop the isolated live-audio listener (`systemctl --user stop "$HL7_AUDIO_UNIT"` and verify exit).
3. Run `meeting_dom_monitor.py stop` to flush still-open spans and detach listeners/observers.
4. Compile the unified Markdown call record outside the skill repository:

```bash
python3 "$HL7_SKILL_DIR/scripts/meeting_dom_monitor.py" snapshot \
  --tab "$HL7_MEETING_TAB" --output-dir "$HL7_DOM_DIR"

systemctl --user stop "$HL7_AUDIO_UNIT"

python3 "$HL7_SKILL_DIR/scripts/meeting_dom_monitor.py" stop \
  --tab "$HL7_MEETING_TAB" --output-dir "$HL7_DOM_DIR"

python3 "$HL7_SKILL_DIR/scripts/meeting_dom_monitor.py" compile \
  --transcript "$HL7_AUDIO_DIR/transcript.txt" \
  --dom-dir "$HL7_DOM_DIR" \
  --output "$HL7_AUDIO_DIR/call-record.md" \
  --title "HL7 Call Record" \
  --local-speaker "Josh Mandel" \
  --lag-seconds 2.5
```

Passing `--output-dir` to `stop` flushes any still-open speaker spans closed during teardown into `speakers.jsonl`. Re-running `stop` is safe and idempotent. `compile` works gracefully when any optional DOM file (`speakers.jsonl`, `chat.jsonl`, `hands.jsonl`, `roster_events.jsonl`, `roster.json`) is missing or empty.

### Target interwoven Markdown format

`compile` correlates `[headphones]` transcript lines against `speakers.jsonl` (`dominant_span` first, then `tile_span`, shifted by `--lag-seconds` to account for receipt-time lag), maps `[microphone]` to `--local-speaker` (default `Local microphone`), labels unmatched remote lines `[Remote / unattributed]` without fabricating names, and coalesces consecutive fragments from the same attributed speaker into paragraphs:

```markdown
# <Title>

- **Date:** YYYY-MM-DD
- **Timezone:** UTC-05:00
- **Duration:** 42m 15s
- **Attendees observed:** N (Alphabetical, Roster, Names)
- **Sources:** `transcript.txt`, `speakers.jsonl`, `chat.jsonl`, `hands.jsonl`, `roster_events.jsonl`, `roster.json`

## Interwoven Call Timeline

**[HH:MM:SS] Speaker Name:** Coalesced speech paragraph... *(overlap: Other Speaker)*

> **[HH:MM:SS] Chat — Author:** Posted chat text — [Link Label](https://example.org/spec)

*[HH:MM:SS] Hand raised: Participant Name*

*[HH:MM:SS] Hand lowered: Participant Name*

*[HH:MM:SS] Joined: Participant Name*

*[HH:MM:SS] Left: Participant Name*

## Chat & Shared Links

| Time | Author | Message | Links |
| --- | --- | --- | --- |
| HH:MM:SS | Author | Posted chat text | [Link Label](https://example.org/spec) |

### Shared Links

- [Link Label](https://example.org/spec) — shared by Author at HH:MM:SS

## Attendance & Activity Summary

### Cumulative Roster
### Join / Leave Log
### Hand-Raise Log

---

*Note: Automated transcription and browser DOM attribution cues are working discussion context only — not an authoritative formal vote record, official attendance roster, or exact word-aligned transcript.*
```
