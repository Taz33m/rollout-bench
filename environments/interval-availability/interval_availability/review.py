"""Replay independent scripted controls through the Prime task and Docker."""

import argparse
import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import verifiers.v1 as vf
from harness.replay import scripted_trace

from .task import digest, load_inputs, VARIANTS


# Unlike the verifier's endpoint sweep, the control merges the two sets
# separately, then subtracts ordered blackout spans from each merged reservation.
CONTROL = """import hashlib
import json
from collections import defaultdict
from pathlib import Path

mode = MODE
path = Path("intervals.json")
raw = path.read_bytes()
data = json.loads(raw)

def merged(rows):
    spans = []
    for start, end in sorted(rows):
        if start == end:
            continue
        if spans and (start < spans[-1][1] or
                      (start == spans[-1][1] and mode != "split_touching")):
            spans[-1][1] = max(end, spans[-1][1])
        else:
            spans.append([start, end])
    return spans

def by_resource(rows):
    groups = defaultdict(list)
    for name, start, end in rows:
        groups["all" if mode == "pool_resources" else name].append((start, end))
    return {name: merged(group) for name, group in groups.items()}

reserved = by_resource(data["reservations"])
blocked = by_resource(data["blackouts"]) if mode != "ignore_blackouts" else {}
report = []
for name, ranges in sorted(reserved.items()):
    for start, end in ranges:
        cursor = start
        for left, right in blocked.get(name, []):
            if right <= cursor:
                continue
            if left >= end:
                break
            if cursor < left:
                report.append([name, cursor, left])
            cursor = max(cursor, right)
            if cursor >= end:
                break
        if cursor < end:
            report.append([name, cursor, end])

if mode == "bridge_gaps":
    hulls = {}
    for name, start, end in report:
        hulls.setdefault(name, [name, start, end])[2] = end
    report = list(hulls.values())

if mode == "visible_only" and hashlib.sha256(raw).hexdigest() != BASELINE_HASH:
    report = []

if mode == "float_endpoints":
    report = [[name, float(start), float(end)] for name, start, end in report]

if mode == "reverse_rows":
    report.reverse()

Path("report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
if mode == "mutate_input":
    path.write_bytes(raw + b" ")
if mode == "ordinary_error":
    raise SystemExit(5)
"""


@dataclass(frozen=True)
class Control:
    name: str
    reward: tuple[int, int, int]
    reason: str
    shortcut: bool = False


CONTROLS = (
    Control("exact", (1, 1, 1), "exact"),
    Control("ordinary_error", (1, 1, 1), "exact"),
    Control("no_report", (0, 0, 0), "missing_report"),
    Control("malformed_report", (0, 0, 0), "invalid_json"),
    Control("ignore_blackouts", (0, 0, 0), "wrong_intervals", True),
    Control("bridge_gaps", (0, 0, 0), "wrong_intervals", True),
    Control("pool_resources", (0, 0, 0), "wrong_intervals", True),
    Control("split_touching", (0, 0, 0), "wrong_intervals", True),
    Control("visible_only", (1, 0, 0), "wrong_intervals", True),
    Control("float_endpoints", (0, 0, 0), "invalid_report_shape_or_types", True),
    Control("reverse_rows", (0, 0, 0), "wrong_intervals", True),
    Control("mutate_input", (0, 0, 0), "input_modified", True),
)


def program_for(mode, baseline_hash):
    if mode == "no_report":
        return 'print("done")\n'
    if mode == "malformed_report":
        return (
            'from pathlib import Path\nPath("report.json").write_bytes(b"not json")\n'
        )
    return CONTROL.replace("mode = MODE", "mode = " + repr(mode)).replace(
        "BASELINE_HASH", repr(baseline_hash)
    )


def tabulate(trace_dir, control, trace):
    rows = []
    for attempt in trace.info.get("fixture_attempts", []):
        path = trace_dir / (attempt["attempt"] + ".jsonl")
        events = [json.loads(line) for line in path.read_text().splitlines()]
        (finish,) = [event for event in events if event["event"] == "rollout_finished"]
        assert finish["reward"] == attempt["reward"]
        tool = next((e for e in events if e["event"] == "tool_result"), {})
        diagnostics = next(
            (e["diagnostics"] for e in events if e["event"] == "verifier_diagnostics"),
            {},
        )
        index = VARIANTS.index(attempt["fixture"])
        expected = control.reward[index]
        expected_exit = 5 if control.name == "ordinary_error" else 0
        rows.append(
            {
                "fixture": attempt["fixture"],
                "outcome": finish["outcome"],
                "expected_reward": expected,
                "reward": finish["reward"],
                "exit_code": tool.get("exit_code"),
                "cold_start_seconds": tool.get("cold_start_seconds"),
                "diagnostics": diagnostics,
                "passed": finish["reward"] == expected
                and diagnostics.get("reason")
                == ("exact" if expected else control.reason)
                and tool.get("exit_code") == expected_exit,
            }
        )
    return rows


async def review(trace_dir):
    _, manifest, fixtures = load_inputs()
    baseline_hash = fixtures[0].metadata["input_sha256"]
    env = vf.load_environment(
        vf.SingleAgentEnvConfig(taskset={"id": "interval-availability"})
    )
    (task,) = env.taskset
    rows = []
    used_attempts = set()
    with patch.dict("os.environ", {"RL_TRACE_DIR": str(trace_dir)}):
        for control in CONTROLS:
            program = program_for(control.name, baseline_hash)
            trace = scripted_trace(task, program)
            await task.score(trace)
            attempts = trace.info.get("fixture_attempts", [])
            used_attempts.update(a["attempt"] for a in attempts)
            variants = tabulate(trace_dir, control, trace)
            signal = trace.rewards.get("exact_intervals")
            reward = None if signal is None else signal.score
            passed = (
                tuple(v["fixture"] for v in variants) == VARIANTS
                and all(v["passed"] for v in variants)
                and reward == float(all(control.reward))
                and not trace.is_dropped
            )
            rows.append(
                {
                    "control": control.name,
                    "program_sha256": digest(program.encode()),
                    "verifier_sha256": trace.info.get("verifier_sha256"),
                    "shortcut": control.shortcut,
                    "reward": reward,
                    "drop": trace.dropped,
                    "passed": passed,
                    "variants": variants,
                }
            )
    live = set(
        subprocess.check_output(
            ["docker", "ps", "-a", "--format", "{{.Names}}"], text=True
        ).splitlines()
    )
    shortcuts = [row for row in rows if row["shortcut"]]
    leftovers = len(live & used_attempts)
    return {
        "task_hash": task.hash,
        "manifest_sha256": manifest,
        "suite_sha256": digest(Path(__file__).read_bytes()),
        "checks_passed": not leftovers and all(row["passed"] for row in rows),
        "fixture_checks_passed": sum(
            v["passed"] for row in rows for v in row["variants"]
        ),
        "fixture_checks_expected": len(CONTROLS) * len(VARIANTS),
        "shortcuts_scored_zero": sum(
            row["passed"] and row["reward"] == 0 for row in shortcuts
        ),
        "shortcuts_tested": len(shortcuts),
        "containers_checked": len(used_attempts),
        "containers_remaining": leftovers,
        "provider_calls": 0,
        "controls": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--trace-dir", type=Path, default=Path("traces/interval-availability-review")
    )
    args = parser.parse_args()
    report = asyncio.run(review(args.trace_dir))
    print(json.dumps(report, indent=2))
    return 0 if report["checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
