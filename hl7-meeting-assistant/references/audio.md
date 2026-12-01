# Live audio for an HL7/FHIR call

Use `scripts/live_audio.py` for independent microphone and headphone/system-output
streams. It writes text to files and does not type into the foreground window.
Invoking this skill for a live call authorizes both sources for that call, through
adjournment. Assign one agent to own shutdown. Stop promptly on the user's stop
instruction or clear adjournment; an idle transcript is not proof that capture has
stopped. The duration limit is a fallback, not the normal meeting end trigger.

## Local setup and portability

The existing project is `~/hobby/voxtral-dictate`, with upstream
[jmandel/voxtral-dictate](https://github.com/jmandel/voxtral-dictate). Its usual
daemon injects text into the focused application; use this skill's file-output
helper for calls and leave that daemon and its configuration alone.

The current local clone has no Python virtual environment. `/usr/bin/python3`
works with the installed `websockets` package. The helper needs Python 3.11 or
newer, `websockets` (validated with 17.2), and `pactl`/`parec` connected to the
desktop user's PulseAudio server or PipeWire's PulseAudio compatibility server.
It uses the standard library for audio levels; NumPy is not needed. An active
user systemd manager provides a process that survives a tool turn. Network access
to `api.mistral.ai` is needed only for `run`.

On another machine, use its available Python interpreter. If necessary, create a
separate virtual environment and install `websockets==17.2`; use that environment's
absolute Python path in `systemd-run`. A remote container cannot capture this
desktop merely because it has the script: run where the meeting's audio server
and devices are accessible. No Go build or local GPU is required for this helper.

Credential lookup is `MISTRAL_API_KEY`, then
`[backend.mistral-realtime].api_key`, then `[backend.mistral].api_key` in the
dictate TOML configuration. The configuration defaults to `DICTATE_CONFIG`, or
`~/.config/dictate/config.toml`; override with `--config`. A missing config is
acceptable if the environment supplies the credential. The model comes from
`--model`, then `[backend.mistral-realtime].model`, then the known working
`voxtral-mini-transcribe-realtime-2602`. Never put a key in the command line,
copy it into this skill, or print the configuration. A user systemd service may
not inherit a shell-only environment variable; the existing config file works
without placing a secret in a unit definition.

## Discover and verify routing

```bash
HL7_SKILL_DIR="$HOME/.agents/skills/hl7-meeting-assistant"
python3 "$HL7_SKILL_DIR/scripts/live_audio.py" devices
python3 "$HL7_SKILL_DIR/scripts/live_audio.py" check
```

Both commands are local and read-only: they open no capture stream and make no
API request. `check` reports credential presence, selected sources, dependencies,
and application routing. It does not prove that a credential is accepted remotely.

The meeting application's `source-outputs[].source` must match the microphone's
source index. Its `sink-inputs[].sink` must match the output sink whose
`monitor_source` is selected for headphones. Application names and process IDs
help identify the browser or meeting application. Confirm this routing rather
than assuming the system defaults are the meeting devices. Devices may be
suspended while idle. An application's own mute and a hardware mute can differ
from PulseAudio's source mute.

When routing differs from the defaults, pass explicit names or indices to both
`check` and `run`:

```bash
python3 "$HL7_SKILL_DIR/scripts/live_audio.py" check \
  --mic-source "$HL7_MIC_SOURCE" --headphone-source "$HL7_HEADPHONE_SOURCE"
```

Set those two variables from the discovered devices. The helper resolves defaults
once at startup and records the chosen names; it does not silently follow device
changes mid-call. Recheck routing if audio moves to a different device.

## Start a bounded session

Choose a fresh directory and unit name for each call. The helper refuses to
overwrite a prior transcript and locks the directory against concurrent writers.
This example uses the verified defaults; add the two device flags above when
needed. Use a unique unit name and the actual interpreter path.

```bash
HL7_SESSION_ID="$(date +%Y%m%d-%H%M%S)"
HL7_AUDIO_DIR="$HOME/.local/state/hl7-meeting-assistant/$HL7_SESSION_ID"
HL7_AUDIO_UNIT="hl7-audio-$HL7_SESSION_ID"
systemd-run --user --unit="$HL7_AUDIO_UNIT" \
  --description="HL7/FHIR call transcription" \
  --property=RuntimeMaxSec=2h --property=TimeoutStopSec=20s \
  --property=KillMode=mixed \
  /usr/bin/python3 "$HL7_SKILL_DIR/scripts/live_audio.py" run \
  --output-dir "$HL7_AUDIO_DIR" --max-duration 7200
```

Record the exact unit and directory in the active task checkpoint so another
agent can stop the session immediately. Keep the audio owner independent of
browser tab ownership. Starting the service is only a first check: verify actual
audio energy and recognized speech for both sources when each naturally speaks.
Quiet local input is normal while the user is listening; do not interrupt a call
to force a microphone test when routing and live sample counters are healthy.

## Read and monitor

```bash
python3 "$HL7_SKILL_DIR/scripts/live_audio.py" status "$HL7_AUDIO_DIR"
python3 "$HL7_SKILL_DIR/scripts/transcript_tail.py" \
  "$HL7_AUDIO_DIR/transcript.txt" --reader meeting-assistant \
  --max-lines 80 --max-bytes 24000
```

Give each reader its own `--reader` name or `--cursor` file. Repeat the same
command for new complete lines; it advances only that reader's cursor after
successful output. `--reset` rereads from the beginning. `--from-end` starts a new
reader after existing complete lines. File replacement or truncation resets the
cursor. A line larger than the output bound produces an explicit error without
skipping it; increase the bound. Partial lines wait for a later read.

Artifacts in the private session directory:

- `transcript.txt`: source-labeled text, normally flushed every two seconds.
- `events.jsonl`: exact model deltas, final responses, connection events and errors.
- `status.json`: atomic heartbeat, levels, capture/send/backlog counters, latest
  audio/text times, retries, finalization and stop reason.
- `listener.pid`: present while running; removed during cleanup. Use the recorded
  systemd unit for shutdown, rather than trusting an old PID alone.

No raw audio file is saved. At 16 kHz, each 480 ms chunk is 15,360 bytes. Capture
and sent seconds should advance together; a small in-flight difference is normal.
`last_audio_age_seconds` should stay low even during silence. Rising backlog,
`stale_audio`, a stopped capture worker, or an API error needs attention. Check
recognized text as well as process liveness. The `status` command marks an active
session `stale` and exits nonzero when its heartbeat is older than ten seconds
(configurable with `--stale-after`); it preserves `recorded_state` for diagnosis.
A final stopped status does not need a continuing heartbeat. Text times are receipt times; the
two-second file update and an assistant's reading interval add delay beyond model
inference. No precise end-to-end latency or word timing is claimed.

Read discussion in useful batches, typically every 15–30 seconds, and shorten the
interval around explicit decisions and closing. Keep routine health updates in
the file; report missing coverage, errors or recovery to the coordinating agent.
Source labels distinguish local input from output audio, not individual remote
speakers. For optional browser-tab remote-speaker spans and posted meeting chat,
use [meeting-platform-dom.md](meeting-platform-dom.md) and
`scripts/meeting_dom_monitor.py` (read-only discussion context only; run `stop`
at adjournment). Keep raw transcription intact; misheard acronyms and normative words
are possible. Formal vote recording uses the meeting's designated written record.
Explicit voice commands can authorize other in-scope tasks, including proposed
disposition edits, using the speaker mapping and workflow in
[jira-resolution-guide.md](jira-resolution-guide.md).

Capture stalls/errors, fatal API/config errors, exhausted retries, or a full audio
buffer stop the session and clean up both capture processes. Transient connection
failures have bounded retries and record possible coverage gaps; they are not
described as lossless recovery. `unconfirmed_seconds` counts chunks that could
not be confirmed as sent; a failed WebSocket write can leave server receipt
unknown. Inspect `events.jsonl` and `journalctl --user -u
"$HL7_AUDIO_UNIT"` before starting a new session with a fresh directory.

## Stop at adjournment and verify

```bash
systemctl --user stop "$HL7_AUDIO_UNIT"
systemctl --user show "$HL7_AUDIO_UNIT" \
  --property=ActiveState --property=SubState --property=MainPID --property=Result
python3 "$HL7_SKILL_DIR/scripts/live_audio.py" status "$HL7_AUDIO_DIR"
pactl list short source-outputs
```

SIGTERM stops acquiring audio immediately, drains already captured chunks, sends
`input_audio.end`, and waits for final transcription responses within the shutdown
deadline. Normal capture EOF during shutdown is not logged as an error. Verify
the unit is inactive with MainPID 0, both source states are stopped, and the
listener's capture streams are gone. Other applications may still own capture
streams; do not stop those. Final status reports failure if cleanup/finalization
timed out. Retain the transcript path, actual capture stop time, and any coverage
gaps in the handoff. A transcript's final goodbye can precede actual capture stop,
so report those times accurately.

## Model and vocabulary choices

Use the configured model unless there is a reason to change it. Check
[Mistral's realtime documentation](https://docs.mistral.ai/studio/audio/speech-to-text/transcribe-in-realtime)
and the account's available models before enabling optional features. Model
capabilities and transcription quality must be assessed for the intended use.

For a model that supports them, `--language` sets the language and repeated
`--context-bias TERM` options supply vocabulary hints. Choose hints from the
current agenda, such as project names or specialized terminology. The helper
rejects context bias for its legacy 2602 default, sends settings before audio,
and requires `session.updated` before calling a connection ready. It emits source
labels without enabling remote-speaker diarization. Preserve the original
transcript rather than rewriting uncertain speech to match expected terminology.
