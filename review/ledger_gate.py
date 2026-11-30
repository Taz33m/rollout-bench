"""Run the multi-turn ledger gate on the local Docker engine and save its evidence."""

import argparse
import asyncio
from datetime import datetime, timezone
import json
from math import ceil
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import zipfile

from harness.sandbox import IMAGE
from harness.session import SESSION_IMAGE, sandbox_session
from ledger_workspace.task import MANIFEST, digest, fixtures

ROOT = Path(__file__).resolve().parents[1]


def command(*args):
    return subprocess.check_output(args, text=True, cwd=ROOT).strip()


def image_record(tag):
    (record,) = json.loads(command("docker", "image", "inspect", tag))
    return {
        "tag": tag,
        "id": record["Id"],
        "platform": record["Os"] + "/" + record["Architecture"],
    }


async def measure_starts(folder, n=10):
    case = fixtures(digest(MANIFEST.read_bytes()))[0]
    samples = []
    for _ in range(n):
        start = time.monotonic()
        async with sandbox_session(case, trace_dir=folder) as session:
            ready = time.monotonic() - start
            current = await session.state()
            if current.files != case.files:
                raise RuntimeError("seeded workspace differs from the frozen fixture")
            samples.append(
                {
                    "container": session.name,
                    "startup_seconds": session.cold_start_seconds,
                    "fixture_ready_seconds": ready,
                }
            )
    return samples


def timings(values):
    return {
        "median": median(values),
        "p95_nearest_rank": sorted(values)[ceil(0.95 * len(values)) - 1],
        "max": max(values),
    }


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="ledger-gate-") as folder:
        work = Path(folder)
        build_args = [
            "docker",
            "build",
            "--progress=plain",
            "--target",
            "session",
            "-t",
            SESSION_IMAGE,
            "image",
        ]
        with (out / "build.log").open("w") as log:
            start = time.monotonic()
            subprocess.run(
                build_args, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT, check=True
            )
            build_time = time.monotonic() - start
        samples = asyncio.run(measure_starts(work / "starts"))
        pytest_args = [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:randomly",
            "-q",
            "-rA",
            "tests/test_session.py",
            "tests/test_ledger_workspace.py",
            "--basetemp",
            str(work / "tests"),
        ]
        with (out / "checks.log").open("w") as log:
            subprocess.run(
                pytest_args, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True
            )
        (episode_file,) = work.rglob("episode-result.json")
        episode = json.loads(episode_file.read_text())
        trace_files = sorted(work.rglob("rl-*.jsonl"))
        names = {p.stem for p in trace_files}
        if (
            len(names) != len(trace_files)
            or not {s["container"] for s in samples} <= names
        ):
            raise RuntimeError("duplicate or missing container trace")
        events = {}
        with zipfile.ZipFile(out / "traces.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            for path in trace_files:
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                if rows[-1]["event"] not in ("rollout_finished", "sandbox_closed"):
                    raise RuntimeError(f"no terminal event in {path.name}")
                events[path.stem] = {
                    "fixture": rows[0]["fixture"],
                    "terminal": rows[-1]["event"],
                    "scenario": path.parent.name,
                }
                archive.write(path, path.relative_to(work))
        present = names.intersection(
            command("docker", "ps", "-a", "--format", "{{.Names}}").splitlines()
        )
        startup = timings([s["startup_seconds"] for s in samples])
        ready = timings([s["fixture_ready_seconds"] for s in samples])
        passed = not present and 0 < startup["max"] < 90 and 0 < ready["max"] < 90
        report = {
            "passed": passed,
            "completed_utc": datetime.now(timezone.utc).isoformat(),
            "manifest_sha256": digest(MANIFEST.read_bytes()),
            "docker_server": command(
                "docker", "version", "--format", "{{.Server.Version}}"
            ),
            "images": [image_record(t) for t in (SESSION_IMAGE, IMAGE)],
            "image_build": {
                "elapsed_seconds": build_time,
                "cache_allowed": True,
                "command": build_args,
            },
            "cold_start": {
                "definition": "new docker run through supervisor ready marker, image already local",
                "unit": "seconds",
                "limit": 90,
                "samples": samples,
                "startup": startup,
                "fixture_ready": ready,
            },
            "episode": episode,
            "cleanup": {
                "containers_checked": len(names),
                "remaining": sorted(present),
                "containers": events,
            },
            "inference": {
                "provider_calls": 0,
                "billed_usd": 0,
                "source": "scripted loopback completions",
            },
        }
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        if not passed:
            raise RuntimeError(f"ledger gate failed; see {out / 'report.json'}")
        print(
            f"{len(names)} containers checked; median start {startup['median']:.3f}s; "
            f"maximum {startup['max']:.3f}s; report {out / 'report.json'}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        required=True,
        type=Path,
        help="new directory for the report, logs and traces",
    )
    run(parser.parse_args().out.resolve())
