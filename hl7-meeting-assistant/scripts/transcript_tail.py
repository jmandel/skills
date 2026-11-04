#!/usr/bin/env python3
"""Read complete transcript lines using a separate durable cursor for each reader."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def bounded_integer(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def anchor(stream, offset):
    stream.seek(max(0, offset - 64))
    return hashlib.sha256(stream.read(min(64, offset))).hexdigest()


def read_new(path, cursor_path, max_lines, max_bytes, reset=False, from_end=False):
    path = path.expanduser().resolve()
    cursor_path = cursor_path.expanduser().resolve()
    if path == cursor_path:
        raise ValueError("Cursor and transcript paths must be different")
    os.umask(0o077)
    cursor_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with Path(str(cursor_path) + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = {}
        if cursor_path.exists() and not reset:
            previous = json.loads(cursor_path.read_text())
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            identity = {"path": str(path), "device": stat.st_dev, "inode": stat.st_ino}
            same = all(previous.get(k) == v for k, v in identity.items())
            offset = previous.get("offset", 0) if same else 0
            if not isinstance(offset, int) or offset < 0:
                raise ValueError("Invalid cursor offset; use --reset")
            if offset > stat.st_size or (same and previous.get("anchor") != anchor(stream, offset)):
                offset = 0
            if from_end and (not previous or previous.get("path") != str(path)) and not reset:
                # Start after the last complete line; keep an unfinished line for the next read.
                offset = stat.st_size
                while offset:
                    start = max(0, offset - 4096)
                    stream.seek(start)
                    block = stream.read(offset - start)
                    newline = block.rfind(b"\n")
                    if newline >= 0:
                        offset = start + newline + 1
                        break
                    offset = start
            stream.seek(offset)
            chunks, size, end = [], 0, offset
            for _ in range(max_lines):
                remaining = max_bytes - size
                line = stream.readline(remaining + 1)
                if not line:
                    break
                if len(line) > remaining:
                    if not chunks:
                        raise ValueError("Next line exceeds --max-bytes; raise the limit (cursor unchanged)")
                    break
                if not line.endswith(b"\n"):
                    break
                chunks.append(line)
                size += len(line)
                end += len(line)
                if size == max_bytes:
                    break
            data = b"".join(chunks)
            data.decode("utf-8")  # Reject malformed input without advancing the cursor.
            # Commit only after successful output; a broken pipe must not lose unread text.
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
            updated = {"version": 1, **identity, "offset": end, "anchor": anchor(stream, end)}
            temp = cursor_path.with_name(cursor_path.name + ".tmp")
            temp.write_text(json.dumps(updated) + "\n")
            temp.replace(cursor_path)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("transcript", type=Path)
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--reader", default=None, help="Unique reader name (default: main)")
    group.add_argument("--cursor", type=Path, help="Explicit cursor file")
    cli.add_argument("--max-lines", type=bounded_integer, default=80)
    cli.add_argument("--max-bytes", type=bounded_integer, default=32768)
    cli.add_argument("--reset", action="store_true", help="Restart this reader at the beginning")
    cli.add_argument("--from-end", action="store_true", help="New cursor starts after existing complete lines")
    args = cli.parse_args()
    if args.max_lines > 10000 or args.max_bytes > 4 * 1024 * 1024:
        cli.error("limits: --max-lines <= 10000, --max-bytes <= 4194304")
    reader = args.reader or "main"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", reader):
        cli.error("--reader must be 1..64 letters, digits, underscores, or hyphens")
    cursor = args.cursor or args.transcript.expanduser().parent / ".readers" / (args.transcript.name + "." + reader + ".json")
    try:
        read_new(args.transcript, cursor, args.max_lines, args.max_bytes, args.reset, args.from_end)
        return 0
    except BrokenPipeError:
        return 141
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"transcript_tail: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
