"""Single-turn transport used only as PID 1 in a private Docker PID namespace."""

import base64
from contextlib import suppress
import json
import os
from pathlib import Path
import posixpath
import re
import selectors
import signal
import stat
import subprocess
import sys
import time

WORK = Path("/work")
AGENT_UID = 65534
MAX_ENTRIES = 4096


def seed(files):
    for name, encoded in files.items():
        if (
            not name
            or name.startswith("/")
            or any(p in ("", ".", "..") for p in name.split("/"))
        ):
            raise ValueError(f"invalid fixture path {name!r}")
        path = WORK / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(encoded, validate=True))
        os.chown(path, AGENT_UID, AGENT_UID)
    for directory, _, _ in os.walk(WORK):
        os.chown(directory, AGENT_UID, AGENT_UID)


class StateLimit(Exception):
    pass


def snapshot(byte_limit):
    """Canonical paths, modes and bytes. Never follow links or read special files."""
    entries = {}
    pending = [""]
    remaining = byte_limit
    while pending:
        parent = pending.pop()
        for entry in os.scandir(WORK / parent):
            name = posixpath.join(parent, entry.name)
            info = entry.stat(follow_symlinks=False)
            record = {"mode": info.st_mode}
            if len(entries) >= MAX_ENTRIES:
                raise StateLimit("state_entry_limit")
            if stat.S_ISREG(info.st_mode):
                remaining -= info.st_size
                if remaining < 0:
                    raise StateLimit("logical_state_byte_limit")
                record["data"] = base64.b64encode(
                    Path(entry.path).read_bytes()
                ).decode()
            elif stat.S_ISDIR(info.st_mode):
                pending.append(name)
            elif stat.S_ISLNK(info.st_mode):
                record["target"] = os.readlink(entry.path)
            entries[name] = record
    return entries


# Log failed mutating path operations, including denials through a relative path
# or symlink. Keep the kernel's errno and decoded dirfd in the evidence.
WRITE_CALL = re.compile(
    rb"\b(?:creat|truncate|(?:f|l)?(?:chmod|chown|setxattr|removexattr)|mkdir|mknod|rmdir|unlink|rename|link|symlink|utime[s]?(?:ns)?)(?:at2?|2)?\("
)
WRITE_OPEN = re.compile(
    rb"\bopen(?:at2?)?\(.*\bO_(?:WRONLY|RDWR|CREAT|TRUNC|TMPFILE)\b"
)


def run_tool(argv, wall_seconds, output_limit):
    # The root tracer is separate from the unprivileged tool. Its private pipe
    # never becomes a descriptor of the tool and agent stderr cannot forge events.
    audit_read, audit_write = os.pipe()
    trace_cmd = [
        "strace",
        "-f",
        "-qq",
        "-yy",
        "-Z",
        "-s",
        "256",
        "-e",
        "trace=%file",
        "-e",
        "signal=none",
        "-o",
        f"/proc/1/fd/{audit_write}",
        "-u",
        "nobody",
        "--",
        sys.executable,
        "-I",
        "-B",
        "-S",
        __file__,
        "exec",
        *argv,
    ]
    started = time.monotonic()
    deadline = started + 15
    proc = subprocess.Popen(
        trace_cmd, cwd=WORK, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE
    )
    # strace opens /proc/1/fd/N after exec. Keep our writer until it exits.
    output = bytearray()
    seen = denied = 0
    samples = []
    audit_tail = b""
    timed_out = False
    tool_started = False
    try:
        with selectors.DefaultSelector() as streams:
            streams.register(audit_read, selectors.EVENT_READ)
            streams.register(proc.stdout, selectors.EVENT_READ)
            while streams.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0 and not timed_out:
                    if not tool_started:
                        raise TimeoutError("tracer did not start the tool")
                    timed_out = True
                    with suppress(ProcessLookupError):
                        os.kill(-1, signal.SIGKILL)
                if proc.poll() is not None and audit_write is not None:
                    os.close(audit_write)
                    audit_write = None
                for key, _ in streams.select(max(0.001, min(remaining, 0.025))):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        streams.unregister(key.fileobj)
                    elif key.fd == audit_read:
                        lines = (audit_tail + chunk).split(b"\n")
                        audit_tail = lines.pop()
                        for line in lines:
                            if b"= -1 " in line and (
                                b"EROFS " in line
                                or WRITE_OPEN.search(line)
                                or WRITE_CALL.search(line)
                            ):
                                denied += 1
                                if len(samples) < 16:
                                    samples.append(
                                        line[:1024].decode("utf-8", "replace")
                                    )
                    else:
                        if not tool_started:
                            if chunk[:1] != b"S":
                                raise RuntimeError("invalid tool startup marker")
                            tool_started = True
                            deadline = time.monotonic() + wall_seconds
                            chunk = chunk[1:]
                        seen += len(chunk)
                        output.extend(chunk[: max(0, output_limit - len(output))])
    finally:
        # This process is namespace PID 1. Stop and reap all descendants before
        # reading a single artifact, including children that changed sessions.
        with suppress(ProcessLookupError):
            os.kill(-1, signal.SIGKILL)
        proc.wait()
        while True:
            try:
                os.wait()
            except ChildProcessError:
                break
        os.close(audit_read)
        if audit_write is not None:
            os.close(audit_write)
        proc.stdout.close()
    if not tool_started:
        raise RuntimeError("tracer failed to launch the unprivileged tool")
    return {
        "exit_code": proc.returncode,
        "timed_out": timed_out,
        "output_b64": base64.b64encode(output).decode(),
        "output_bytes": seen,
        "denied_writes": denied,
        "denial_samples": samples,
        "tool_seconds": time.monotonic() - started,
    }


def main():
    if os.getpid() != 1 or os.geteuid() != 0:
        raise RuntimeError("requires PID 1 in the sandbox")
    sys.stdout.buffer.write(b"R")
    sys.stdout.buffer.flush()
    request = json.load(sys.stdin.buffer)
    seed(request["files"])
    result = run_tool(request["argv"], request["wall_seconds"], request["output_bytes"])
    events = dict(
        line.split()
        for line in Path("/sys/fs/cgroup/memory.events").read_text().splitlines()
    )
    if int(events["oom_kill"]):
        result["limit"] = "memory"
    if not result["timed_out"] and "limit" not in result:
        try:
            result["entries"] = snapshot(request["disk_bytes"])
        except StateLimit as exc:
            result["limit"] = str(exc)
    json.dump(result, sys.stdout, sort_keys=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["exec"]:
        # Only the tracer retains the diagnostic stream. The tool inherits a
        # clean environment and one bounded output channel for stdout and stderr.
        if os.getuid() != AGENT_UID or os.geteuid() != AGENT_UID:
            raise RuntimeError("tool privileges were not dropped")
        os.dup2(1, 2)
        os.write(1, b"S")
        allowed = (
            "PATH",
            "HOME",
            "TMPDIR",
            "LANG",
            "PIP_NO_INDEX",
            "PIP_FIND_LINKS",
            "PIP_ONLY_BINARY",
            "PIP_DISABLE_PIP_VERSION_CHECK",
            "PYTHONDONTWRITEBYTECODE",
        )
        env = {key: os.environ[key] for key in allowed if key in os.environ}
        try:
            os.execvpe(sys.argv[2], sys.argv[2:], env)
        except OSError as exc:
            print(exc, file=sys.stderr)
            sys.exit(127 if isinstance(exc, FileNotFoundError) else 126)
    else:
        main()
