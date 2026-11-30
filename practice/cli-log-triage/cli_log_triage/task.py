"""One authored task. Its three public inputs contain no reference reports."""

import json
import random

from harness.reports import unique_keys
from harness.verifier import EndState, Fixture, Verdict

PROMPT = """Write a POSIX shell program for offline CLI log triage. Return only the program,
without Markdown. It runs in /work. Python 3 and coreutils are available.

Read events.jsonl. Each line is a JSON object with string run and stage, positive
integer attempt, and status "pass" or "fail". For each (run, stage), the largest
attempt number is authoritative. Delivery order varies and identical records can
repeat. A given attempt has a single status.

Write report.json as {"failed":[{"run":"...","stage":"...","attempt":1},...]}.
Include each pair whose authoritative status is "fail" exactly once, sorted by run
then stage in ascending string order. Use only the specified keys and JSON types.
Preserve events.jsonl byte for byte. Your program runs on three independent inputs."""


def fixtures(seed: int) -> list[Fixture]:
    cases = []
    for index in range(3):
        rng = random.Random(f"cli-log-triage-v1/{seed}/{index}")
        rows = []
        num_runs = 3 + index
        # Keep at least one recovery, regression and repeated failure, but vary
        # their positions independently of job names, stage names and line order.
        histories = [("fail", "pass"), ("pass", "fail"), ("fail", "fail"), ("pass",)]
        for _ in range(num_runs * 3 - len(histories)):
            histories.append(tuple(rng.choices(("pass", "fail"), k=rng.randint(1, 4))))
        rng.shuffle(histories)
        for run in range(num_runs):
            run_id = f"job-{rng.randrange(10000):04}-{run}"
            for stage in ("build", "lint", "test"):
                history = histories.pop()
                offset = rng.choice((0, 8, 9))
                for attempt, status in enumerate(history, start=offset + 1):
                    rows.append(
                        dict(run=run_id, stage=stage, attempt=attempt, status=status)
                    )
        rows.extend(rng.sample(rows, 3))
        rng.shuffle(rows)
        contents = "".join(
            json.dumps(row, sort_keys=True) + "\n" for row in rows
        ).encode()
        cases.append(Fixture(f"log-triage-{seed}-{index}", {"events.jsonl": contents}))
    return cases


def expected_report(contents: bytes) -> dict:
    latest = {}
    for line in contents.splitlines():
        event = json.loads(line)
        key = event["run"], event["stage"]
        if key not in latest or event["attempt"] > latest[key]["attempt"]:
            latest[key] = event
    return {
        "failed": [
            {"run": run, "stage": stage, "attempt": latest[run, stage]["attempt"]}
            for run, stage in sorted(latest)
            if latest[run, stage]["status"] == "fail"
        ]
    }


def verify(fixture: Fixture, state: EndState) -> Verdict:
    source = fixture.files["events.jsonl"]
    report = state.files.get("report.json")
    if (
        state.files.get("events.jsonl") != source
        or report is None
        or len(report) > 65536
    ):
        return Verdict(False, 0.0)
    expected = expected_report(source)
    try:
        submitted = json.loads(report.decode("utf-8"), object_pairs_hook=unique_keys)
        # Comparing canonical JSON preserves integer versus boolean/float types.
        correct = json.dumps(submitted, sort_keys=True) == json.dumps(
            expected, sort_keys=True
        )
    except (ValueError, RecursionError):
        correct = False
    return Verdict(correct, float(correct))
