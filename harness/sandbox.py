"""The only Docker boundary. Public files enter via stdin. No host paths are mounted."""

import base64
from dataclasses import dataclass
import hashlib
import json
import math
import os
import select
import subprocess
import time

from .verifier import EndState, Fixture

IMAGE = "rl-base:verifiers-0.4.1"
MIB = 1024 * 1024


def validate_argv(argv):
    if (
        not argv
        or isinstance(argv, str)
        or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
    ):
        raise ValueError("argv must be a nonempty sequence of arguments")


@dataclass(frozen=True)
class Limits:
    wall_seconds: float = 10
    cpus: float = 1
    memory_mib: int = 384
    disk_mib: int = 16
    output_bytes: int = 65536
    pids: int = 64

    def __post_init__(self):
        for value in (self.wall_seconds, self.cpus):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("CPU and wall limits must be positive and finite")
        for value in (self.memory_mib, self.disk_mib, self.pids):
            if type(value) is not int or value < 1:
                raise ValueError(
                    "memory, disk and PID limits must be positive integers"
                )
        if type(self.output_bytes) is not int or self.output_bytes < 0:
            raise ValueError("output_bytes must be a nonnegative integer")


def container_command(name, image, limits, *, session=False):
    work = f"/work:rw,nosuid,nodev,size={limits.disk_mib}m,nr_inodes=4096,uid=65534,gid=65534,mode=0700"
    checkpoint = f"/checkpoint:rw,noexec,nosuid,nodev,size={limits.disk_mib}m,nr_inodes=4100,mode=0700"
    return [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--ipc=none",
        "--read-only",
        "--tmpfs",
        work,
        *(["--tmpfs", checkpoint] if session else []),
        "--log-driver=none",
        "--restart=no",
        "--cap-drop=ALL",
        "--cap-add=SETUID",
        "--cap-add=SETGID",
        "--cap-add=CHOWN",
        "--cap-add=DAC_OVERRIDE",
        "--cap-add=KILL",
        "--cap-add=SYS_PTRACE",
        *(["--cap-add=FOWNER"] if session else []),
        "--security-opt=no-new-privileges",
        "--user=0:0",
        "--pids-limit",
        str(limits.pids),
        "--cpus",
        str(limits.cpus),
        "--memory",
        f"{limits.memory_mib}m",
        "--memory-swap",
        f"{limits.memory_mib}m",
        "--ulimit",
        "core=0",
        "--env",
        "HOME=/work",
        "--env",
        "TMPDIR=/work",
        "--entrypoint",
        "/usr/local/bin/python",
        image,
        "-I",
        "-B",
        "-S",
        "/opt/rl/session_runner.py" if session else "/opt/rl/agent_runner.py",
    ]


def run_container(name: str, fixture: Fixture, argv, limits: Limits, image: str):
    request = json.dumps(
        {
            "files": {
                name: base64.b64encode(data).decode()
                for name, data in fixture.files.items()
            },
            "argv": list(argv),
            "wall_seconds": limits.wall_seconds,
            "disk_bytes": limits.disk_mib * MIB,
            "output_bytes": limits.output_bytes,
        }
    ).encode()
    command = container_command(name, image, limits)
    started = time.monotonic()
    try:
        with subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            try:
                if not select.select([proc.stdout], [], [], 60)[0]:
                    raise TimeoutError("Docker startup exceeded 60 seconds")
                if os.read(proc.stdout.fileno(), 1) != b"R":
                    _, err = proc.communicate(timeout=5)
                    raise RuntimeError(
                        f"sandbox failed to start: {err.decode(errors='replace')[-2000:]}"
                    )
                cold_start = time.monotonic() - started
                out, err = proc.communicate(request, timeout=limits.wall_seconds + 30)
                if proc.returncode:
                    raise RuntimeError(
                        f"sandbox exited {proc.returncode}: {err.decode(errors='replace')[-2000:]}"
                    )
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
    finally:
        remove_container(name)
    report = json.loads(out)
    entries = report.pop("entries", None)
    if entries is not None:
        canonical = json.dumps(entries, separators=(",", ":"), sort_keys=True).encode()
        report["state_sha256"] = hashlib.sha256(canonical).hexdigest()
    report["cold_start_seconds"] = cold_start
    return decode_state(entries or {}), report


def remove_container(name):
    removed = subprocess.run(
        ["docker", "rm", "-f", name], capture_output=True, timeout=20
    )
    if removed.returncode and b"No such container" not in removed.stderr:
        raise RuntimeError(
            f"sandbox cleanup failed for {name}: {removed.stderr.decode(errors='replace')[-1000:]}"
        )


def decode_state(entries):
    state = EndState()
    for path, entry in entries.items():
        state.modes[path] = entry["mode"]
        if "data" in entry:
            state.files[path] = base64.b64decode(entry["data"], validate=True)
        if "target" in entry:
            state.links[path] = entry["target"]
    return state
