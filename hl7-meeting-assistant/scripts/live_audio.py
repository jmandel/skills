#!/usr/bin/env python3
"""File-only Voxtral transcription of a PulseAudio microphone and output monitor.

`devices`, `check`, and `status` never capture audio or contact Mistral.
Only `run` opens capture devices and transcription connections.
"""
from __future__ import annotations

import argparse
from array import array
import asyncio
import base64
import contextlib
from datetime import datetime
import fcntl
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from urllib.parse import urlencode

RATE = 16000
BYTES_PER_SECOND = RATE * 2
CHUNK_BYTES = 15360  # 480 ms, signed little-endian PCM, mono.
DEFAULT_MODEL = "voxtral-mini-transcribe-realtime-2602"


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def pulse(*args):
    result = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise RuntimeError("pactl: " + result.stderr.strip())
    return result.stdout.strip()


def devices():
    """Discover real browser/application routing, not just system defaults."""
    sources = json.loads(pulse("-f", "json", "list", "sources"))
    sinks = json.loads(pulse("-f", "json", "list", "sinks"))
    streams = {}
    for kind, route in (("source-outputs", "source"), ("sink-inputs", "sink")):
        streams[kind] = []
        for item in json.loads(pulse("-f", "json", "list", kind)):
            props = item.get("properties", {})
            streams[kind].append({"index": item["index"], route: item[route],
                "application": props.get("application.name"),
                "process_id": props.get("application.process.id"),
                "corked": item.get("corked"), "mute": item.get("mute")})
    keep = ("index", "name", "description", "state", "mute", "monitor_source")
    return {"default_source": pulse("get-default-source"),
            "default_sink": pulse("get-default-sink"),
            "sources": [{k: s[k] for k in keep if k in s} for s in sources],
            "sinks": [{k: s[k] for k in keep if k in s} for s in sinks], **streams}


def resolve_sources(args, inventory):
    def source_name(value):
        for item in inventory["sources"]:
            if value in (item["name"], str(item["index"])):
                return item["name"]
        raise ValueError(f"PulseAudio source does not exist: {value}")

    mic = source_name(args.mic_source or inventory["default_source"])
    monitor = args.headphone_source
    if not monitor:
        sink = next((s for s in inventory["sinks"]
                     if s["name"] == inventory["default_sink"]), None)
        if not sink or "monitor_source" not in sink:
            raise ValueError("Default output has no discoverable monitor; set --headphone-source")
        monitor = str(sink["monitor_source"])
    headphones = source_name(monitor)
    if mic == headphones:
        raise ValueError("Microphone and headphone sources must be different")
    return {"microphone": mic, "headphones": headphones}


def settings(args):
    path = Path(args.config).expanduser()
    cfg = tomllib.loads(path.read_text()) if path.is_file() else {}
    backend = cfg.get("backend", {})
    realtime = backend.get("mistral-realtime", {})
    key = (os.environ.get("MISTRAL_API_KEY") or realtime.get("api_key")
           or backend.get("mistral", {}).get("api_key"))
    model = args.model or realtime.get("model") or DEFAULT_MODEL
    if key is not None and not isinstance(key, str):
        raise ValueError("Mistral api_key must be a string")
    if not isinstance(model, str):
        raise ValueError("Voxtral model must be a string")
    if args.context_bias and model.endswith("2602"):
        raise ValueError("The 2602 realtime model does not support context_bias; "
                         "select a supported model explicitly")
    session = {"audio_format": {"encoding": "pcm_s16le", "sample_rate": RATE}}
    if args.context_bias:
        session["context_bias"] = args.context_bias
    if args.language:
        session["language"] = args.language
    if args.streaming_delay_ms is not None:
        session["target_streaming_delay_ms"] = args.streaming_delay_ms
    return path, key, model, session


def connect_websocket(url, key):
    import websockets
    return websockets.connect(url, additional_headers={"Authorization": "Bearer " + key},
                              open_timeout=10, close_timeout=2, ping_interval=20,
                              ping_timeout=20, max_size=10 * 1024 * 1024)


def capture_command(device):
    return ["parec", "--raw", "--format=s16le", "--rate=16000", "--channels=1",
            "--latency-msec=80", "--device=" + device]


class Listener:
    def __init__(self, args, sources, key, model, session):
        self.args, self.sources, self.key, self.model, self.session = args, sources, key, model, session
        self.root = Path(args.output_dir).expanduser().resolve()
        self.url = "wss://api.mistral.ai/v1/audio/transcriptions/realtime?" + urlencode({"model": model})
        self.stop = asyncio.Event()
        self.started = time.monotonic()
        self.phase, self.stop_reason, self.failure = "starting", None, None
        self.procs, self.pending, self.states, self.queues, self.capture_done = {}, {}, {}, {}, {}
        self.lock = None
        for source, device in sources.items():
            self.pending[source] = ""
            self.states[source] = {"device": device, "capture": "starting", "connection": "starting",
                "captured_bytes": 0, "sent_bytes": 0, "unconfirmed_bytes": 0,
                "reconnections": 0, "text_chars": 0, "finalized": False}
            self.queues[source] = asyncio.Queue(maxsize=max(1, math.ceil(args.buffer_seconds / 0.48)))
            self.capture_done[source] = asyncio.Event()

    def clean_error(self, error):
        return str(error).replace(self.key, "[redacted]")[:1000]

    def event(self, source, kind, **fields):
        with (self.root / "events.jsonl").open("a") as out:
            out.write(json.dumps({"at": timestamp(), "source": source, "type": kind, **fields},
                                 ensure_ascii=False) + "\n")

    def flush(self):
        with (self.root / "transcript.txt").open("a") as out:
            for source, text in self.pending.items():
                if text.strip():
                    out.write(f"[{timestamp()}] [{source}] {text.strip()}\n")
                self.pending[source] = ""

    def write_status(self):
        now = time.monotonic()
        sources = {}
        for name, original in self.states.items():
            stat = {k: v for k, v in original.items() if not k.startswith("_")}
            for kind in ("captured", "sent", "unconfirmed"):
                stat[kind + "_seconds"] = round(stat.pop(kind + "_bytes") / BYTES_PER_SECOND, 3)
            stat["backlog_seconds"] = round(max(0, stat["captured_seconds"] - stat["sent_seconds"]
                                                  - stat["unconfirmed_seconds"]), 3)
            stat["last_audio_age_seconds"] = round(now - original.get("_last_audio", self.started), 2)
            stat["health"] = ("stopped" if self.phase in ("stopped", "failed") else
                "stale_audio" if stat["capture"] == "running" and stat["last_audio_age_seconds"] > 3 else
                "backlogged" if stat["backlog_seconds"] > 3 else
                "streaming" if stat["connection"] == "streaming" and stat["capture"] == "running" else
                stat["connection"])
            sources[name] = stat
        data = {"updated_at": timestamp(), "pid": os.getpid(), "state": self.phase,
                "uptime_seconds": round(now - self.started, 2), "model": self.model,
                "stop_reason": self.stop_reason, "error": self.failure, "sources": sources}
        temp = self.root / "status.json.tmp"
        temp.write_text(json.dumps(data, indent=2) + "\n")
        temp.replace(self.root / "status.json")

    def prepare(self):
        os.umask(0o077)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = (self.root / ".listener.lock").open("a")
        wrote_pid = False
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if any((self.root / name).exists() for name in ("transcript.txt", "events.jsonl", "status.json")):
                raise ValueError("Output directory already contains a session; choose a new --output-dir")
            self.root.chmod(0o700)
            (self.root / "listener.pid").write_text(str(os.getpid()) + "\n")
            wrote_pid = True
            (self.root / "transcript.txt").write_text(
                f"Voxtral live transcript started {timestamp()}\n"
                "Sources: microphone = local input; headphones = selected output monitor. "
                "Timestamps are receipt times, not word-aligned times. Automated text; "
                "source labels do not identify individual speakers.\n\n")
            self.event("listener", "started", model=self.model, pid=os.getpid(), sources=self.sources,
                       max_duration_seconds=self.args.max_duration)
            self.write_status()
        except BaseException:
            if wrote_pid:
                (self.root / "listener.pid").unlink(missing_ok=True)
            self.lock.close()
            raise

    def request_stop(self, reason):
        if not self.stop.is_set():
            self.stop_reason, self.phase = reason, "stopping"
            self.stop.set()
            try:
                self.event("listener", "stopping", reason=reason)
            except OSError as exc:
                self.failure = self.failure or self.clean_error(exc)
        # Stop acquiring audio immediately, before draining already captured data.
        for proc in self.procs.values():
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()

    async def capture(self, source):
        stat, queue = self.states[source], self.queues[source]
        proc = None
        stderr_task = None
        stderr_tail = bytearray()

        async def drain_stderr():
            while data := await proc.stderr.read(4096):
                stderr_tail.extend(data)
                del stderr_tail[:-4096]

        def accept(chunk):
            if len(chunk) % 2:
                raise RuntimeError("Capture produced an incomplete PCM sample")
            if not chunk:
                return
            samples = array("h", chunk)
            if sys.byteorder != "little":
                samples.byteswap()
            stat.update(rms=round(math.sqrt(sum(x * x for x in samples) / len(samples)), 2),
                        peak=max(abs(x) for x in samples), last_audio_at=timestamp(),
                        _last_audio=time.monotonic())
            stat["captured_bytes"] += len(chunk)
            try:
                queue.put_nowait(chunk)
            except asyncio.QueueFull:
                stat["unconfirmed_bytes"] += len(chunk)
                raise RuntimeError("Audio queue is full; stopping instead of silently discarding audio")

        try:
            proc = await asyncio.create_subprocess_exec(*capture_command(self.sources[source]),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            self.procs[source] = proc
            stat.update(capture="running", capture_pid=proc.pid)
            stderr_task = asyncio.create_task(drain_stderr())
            if self.stop.is_set():
                proc.terminate()
            while True:
                try:
                    chunk = await asyncio.wait_for(proc.stdout.readexactly(CHUNK_BYTES), timeout=5)
                except asyncio.TimeoutError as exc:
                    raise RuntimeError("No PCM audio received for 5 seconds") from exc
                except asyncio.IncompleteReadError as exc:
                    accept(exc.partial)
                    await proc.wait()
                    await stderr_task
                    if not self.stop.is_set():
                        detail = stderr_tail.decode(errors="replace").strip()
                        raise RuntimeError(f"Capture exited ({proc.returncode}): {detail}")
                    break
                accept(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            stat["last_error"] = self.clean_error(exc)
            self.event(source, "capture_error", message=stat["last_error"])
            raise
        finally:
            if proc and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
            if stderr_task:
                stderr_task.cancel()
                await asyncio.gather(stderr_task, return_exceptions=True)
            stat["capture"] = "stopped"
            stat["capture_stopped_at"] = timestamp()
            self.capture_done[source].set()

    async def send_audio(self, ws, source):
        stat, queue = self.states[source], self.queues[source]
        while not (self.capture_done[source].is_set() and queue.empty()):
            try:
                chunk = await asyncio.wait_for(queue.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            try:
                await asyncio.wait_for(ws.send(json.dumps({"type": "input_audio.append",
                    "audio": base64.b64encode(chunk).decode()})), timeout=10)
            except BaseException:
                stat["unconfirmed_bytes"] += len(chunk)
                self.event(source, "audio_gap_possible", seconds=len(chunk) / BYTES_PER_SECOND,
                           reason="send interrupted; server receipt is unknown")
                raise
            stat["sent_bytes"] += len(chunk)
            stat["last_sent_at"] = timestamp()
        await ws.send(json.dumps({"type": "input_audio.end"}))

    async def receive_text(self, ws, source):
        session_text = []
        async for raw in ws:
            event = json.loads(raw)
            kind = event.get("type")
            if kind == "error":
                raise RuntimeError(json.dumps(event))
            if kind == "transcription.text.delta" and event.get("text"):
                text = event["text"]
                session_text.append(text)
                self.pending[source] += text
                self.states[source]["text_chars"] += len(text)
                self.states[source]["last_text_at"] = timestamp()
                self.event(source, "text", text=text)
            elif kind == "transcription.done":
                self.event(source, "transcription_done", text=event.get("text", ""),
                           usage=event.get("usage"),
                           matches_deltas=event.get("text", "") == "".join(session_text))
                if not self.capture_done[source].is_set():
                    raise RuntimeError("Server ended the session while capture was still active")
                self.states[source]["finalized"] = True
                return
        raise RuntimeError("WebSocket closed before transcription.done")

    async def transcribe(self, source):
        stat = self.states[source]
        failures = 0
        try:
            while True:
                sender = receiver = None
                try:
                    stat["connection"] = "connecting"
                    async with connect_websocket(self.url, self.key) as ws:
                        initial = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                        if initial.get("type") != "session.created":
                            raise RuntimeError("Expected session.created: " + json.dumps(initial))
                        await ws.send(json.dumps({"type": "session.update", "session": self.session}))
                        updated = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                        if updated.get("type") != "session.updated":
                            raise RuntimeError("Session settings rejected: " + json.dumps(updated))
                        stat.update(connection="streaming", connected_at=timestamp())
                        self.event(source, "connected", model=initial.get("session", {}).get("model", self.model))
                        self.event(source, "session_updated", session=updated.get("session", {}))
                        sender = asyncio.create_task(self.send_audio(ws, source))
                        receiver = asyncio.create_task(self.receive_text(ws, source))
                        done, _ = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
                        for task in done:
                            task.result()
                        if receiver not in done:
                            await asyncio.wait_for(receiver, timeout=self.args.shutdown_timeout)
                        return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    failures += 1
                    stat["last_error"] = self.clean_error(exc)
                    self.event(source, "stream_error", message=stat["last_error"])
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    fatal = status in (400, 401, 403, 404, 422) or "Session settings rejected:" in str(exc)
                    if self.stop.is_set() or fatal or failures > self.args.retry_limit:
                        raise
                    stat["reconnections"] += 1
                    stat["connection"] = "reconnecting"
                    self.event(source, "audio_gap_possible", reason="connection lost; in-flight text/audio may be incomplete")
                finally:
                    for task in (sender, receiver):
                        if task and not task.done():
                            task.cancel()
                    await asyncio.gather(*(t for t in (sender, receiver) if t), return_exceptions=True)
                await asyncio.sleep(min(failures, 3))
        finally:
            stat["connection"] = "stopped"

    async def heartbeat(self):
        while True:
            self.flush()
            self.write_status()
            await asyncio.sleep(self.args.flush_seconds)

    async def run(self):
        self.prepare()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self.request_stop, sig.name)
        workers = []
        reporter = timer = stopper = None
        try:
            self.phase = "running"
            for source in self.sources:
                workers.extend((asyncio.create_task(self.capture(source)),
                                asyncio.create_task(self.transcribe(source))))
            reporter = asyncio.create_task(self.heartbeat())
            timer = asyncio.create_task(asyncio.sleep(self.args.max_duration))
            stopper = asyncio.create_task(self.stop.wait())
            done, _ = await asyncio.wait([*workers, reporter, timer, stopper],
                                         return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task in workers or task is reporter:
                    try:
                        task.result()
                    except Exception as exc:
                        self.failure = self.clean_error(exc)
                    if not self.stop.is_set() and not self.failure:
                        self.failure = "A worker stopped unexpectedly"
            self.request_stop("worker_error" if self.failure else
                              "max_duration" if timer in done else self.stop_reason or "requested")
            _, pending = await asyncio.wait(workers, timeout=self.args.shutdown_timeout)
            if pending:
                self.failure = self.failure or "Shutdown timed out before every stream finalized"
                for task in pending:
                    task.cancel()
            results = await asyncio.gather(*workers, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    self.failure = self.failure or self.clean_error(result)
        finally:
            self.request_stop(self.stop_reason or "cleanup")
            for task in [*workers, reporter, timer, stopper]:
                if task and not task.done():
                    task.cancel()
            await asyncio.gather(*(t for t in [*workers, reporter, timer, stopper] if t), return_exceptions=True)
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.remove_signal_handler(sig)
            try:
                self.flush()
                self.phase = "failed" if self.failure else "stopped"
                self.event("listener", self.phase, reason=self.stop_reason, error=self.failure)
                self.write_status()
            finally:
                (self.root / "listener.pid").unlink(missing_ok=True)
                if self.lock:
                    self.lock.close()
        print(json.dumps({"state": self.phase, "output_dir": str(self.root), "error": self.failure}), flush=True)
        return 1 if self.failure else 0


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return number


def observed_status(path, stale_after):
    data = json.loads(path.read_text())
    recorded_state = data.get("state", "unknown")
    try:
        updated = datetime.fromisoformat(data["updated_at"])
        age = max(0, (datetime.now().astimezone() - updated).total_seconds())
    except (KeyError, TypeError, ValueError):
        age = None
    stale = recorded_state not in ("stopped", "failed") and (age is None or age > stale_after)
    data.update(observed_at=timestamp(), recorded_state=recorded_state,
                heartbeat_age_seconds=round(age, 2) if age is not None else None,
                heartbeat_stale=stale)
    if stale:
        data["state"] = "stale"
        for source in data.get("sources", {}).values():
            source["health"] = "stale_heartbeat"
    return data


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("devices", help="List audio devices and application routing; no capture")
    status = commands.add_parser("status", help="Read a session's status.json; no capture")
    status.add_argument("output_dir")
    status.add_argument("--stale-after", type=positive, default=10,
                        help="Flag active heartbeat older than this many seconds (default: 10)")
    for name in ("check", "run"):
        p = commands.add_parser(name, help="Validate local setup without capture/API calls" if name == "check" else "Start both live audio streams")
        p.add_argument("--config", default=os.environ.get("DICTATE_CONFIG", str(Path.home() / ".config/dictate/config.toml")))
        p.add_argument("--mic-source", help="PulseAudio source name or index; defaults to system input")
        p.add_argument("--headphone-source", help="Output monitor source name or index; defaults to system output monitor")
        p.add_argument("--model", help="Override the configured Voxtral realtime model")
        p.add_argument("--context-bias", action="append", default=[], help="Repeat for vocabulary hints on supported models")
        p.add_argument("--language", help="Optional ISO language code on supported models")
        p.add_argument("--streaming-delay-ms", type=int, help="Optional model delay: 80..1200 or 2400")
        if name == "run":
            p.add_argument("--output-dir", default=str(Path.home() / ".local/state/hl7-meeting-assistant" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")))
            p.add_argument("--max-duration", type=positive, default=7200, help="Maximum capture seconds (default: 7200)")
            p.add_argument("--flush-seconds", type=positive, default=2, help="Transcript/status update period")
            p.add_argument("--buffer-seconds", type=positive, default=15, help="Bounded audio backlog before failing")
            p.add_argument("--retry-limit", type=int, default=2, help="Network retries per source before stopping")
            p.add_argument("--shutdown-timeout", type=positive, default=12, help="Seconds allowed to finalize captured audio")
    return cli


def main():
    cli = parser()
    args = cli.parse_args()
    try:
        if args.command == "status":
            data = observed_status(Path(args.output_dir).expanduser() / "status.json", args.stale_after)
            print(json.dumps(data, indent=2))
            return 1 if data["heartbeat_stale"] or data.get("state") == "failed" else 0
        inventory = devices()
        if args.command == "devices":
            print(json.dumps(inventory, indent=2))
            return 0
        if args.streaming_delay_ms is not None and not (80 <= args.streaming_delay_ms <= 1200 or args.streaming_delay_ms == 2400):
            raise ValueError("--streaming-delay-ms must be 80..1200 or 2400")
        path, key, model, session = settings(args)
        sources = resolve_sources(args, inventory)
        checks = {"config_path": str(path), "config_exists": path.is_file(),
                  "credential_configured": bool(key), "python": sys.version.split()[0],
                  "websockets_installed": importlib.util.find_spec("websockets") is not None,
                  "parec_installed": shutil.which("parec") is not None,
                  "model": model, "sources": sources, "routing": inventory}
        if args.command == "check":
            print(json.dumps(checks, indent=2))
            return 0 if key and checks["websockets_installed"] and checks["parec_installed"] else 1
        if args.retry_limit < 0:
            raise ValueError("--retry-limit must be nonnegative")
        if not key:
            raise ValueError("Set MISTRAL_API_KEY or a Mistral api_key in the dictate config")
        if not checks["websockets_installed"] or not checks["parec_installed"]:
            raise ValueError("run requires Python websockets and the parec executable")
        return asyncio.run(Listener(args, sources, key, model, session).run())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"live_audio: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
