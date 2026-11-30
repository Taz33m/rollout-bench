"""Persistent turn-boundary snapshots in the private sandbox PID namespace."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys

# Isolated Python omits the script directory. This path contains only the
# supervisor code baked into the read-only image.
sys.path.insert(0, "/opt/rl")
from agent_runner import StateLimit, WORK, run_tool, seed, snapshot


def tool_result(argv, limits):
    result = run_tool(argv, limits["wall_seconds"], limits["output_bytes"])
    events = dict(
        line.split()
        for line in Path("/sys/fs/cgroup/memory.events").read_text().splitlines()
    )
    if int(events["oom_kill"]):
        result["limit"] = "memory"
    if not result["timed_out"] and "limit" not in result:
        try:
            result["entries"] = snapshot(limits["disk_bytes"])
        except StateLimit as exc:
            result["limit"] = str(exc)
    return result


def state_digest(entries):
    canonical = json.dumps(entries, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(canonical).hexdigest()


def copy_workspace(source, destination):
    # Both paths are fixed by PID 1. Tools have exited and cannot access the
    # root-owned checkpoint mount. GNU cp preserves hard links and symlinks.
    subprocess.run(["cp", "-a", "--", str(source) + "/.", str(destination)], check=True)


class LifetimeExpired(Exception):
    pass


def session():
    stream = sys.stdin.buffer
    limits = json.loads(stream.readline())
    seed(limits["files"])
    del limits["files"]
    saved = Path("/checkpoint/saved")
    generation = 0

    def expire(signum, frame):
        raise LifetimeExpired

    signal.signal(signal.SIGALRM, expire)
    signal.alarm(limits["lifetime_seconds"])
    print('{"ready":true}', flush=True)
    for line in stream:
        request = json.loads(line)
        op = request["op"]
        if op == "step":
            response = tool_result(request["argv"], limits)
            if "entries" in response:
                response["state_sha256"] = state_digest(response.pop("entries"))
        elif op == "state":
            response = {"entries": snapshot(limits["disk_bytes"])}
        elif op == "snapshot":
            digest = state_digest(snapshot(limits["disk_bytes"]))
            if saved.exists():
                shutil.rmtree(saved)
            copy_workspace(WORK, saved)
            generation += 1
            response = {"generation": generation, "state_sha256": digest}
        elif op == "restore":
            if not saved.exists() or request["generation"] != generation:
                raise ValueError("checkpoint is unavailable")
            for child in WORK.iterdir():
                if stat.S_ISDIR(child.lstat().st_mode):
                    shutil.rmtree(child)
                else:
                    child.unlink()
            copy_workspace(saved, WORK)
            response = {"state_sha256": state_digest(snapshot(limits["disk_bytes"]))}
        else:
            raise ValueError("unknown session operation")
        print(json.dumps(response, sort_keys=True), flush=True)
        if response.get("timed_out") or response.get("limit"):
            return


if __name__ == "__main__":
    if os.getpid() != 1 or os.geteuid() != 0:
        raise RuntimeError("requires PID 1 in the sandbox")
    sys.stdout.buffer.write(b"R")
    sys.stdout.buffer.flush()
    try:
        session()
    except LifetimeExpired:
        print('{"session_expired":true}', flush=True)
