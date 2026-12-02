"""Read frozen inputs and check final workspace state on the host."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path

from harness.verifier import Fixture, Verdict


ROOT = Path(__file__).parent
INPUT = "intervals.json"
PROGRAM = "solution.py"
KINDS = ("reservations", "blackouts")
VARIANTS = ("baseline", "wide", "dense")


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def is_row(row):
    return (
        isinstance(row, list)
        and len(row) == 3
        and isinstance(row[0], str)
        and type(row[1]) is int
        and type(row[2]) is int
    )


def load_inputs(expected_manifest=None, program=None):
    raw = (ROOT / "manifest.json").read_bytes()
    manifest_hash = digest(raw)
    if expected_manifest is not None and manifest_hash != expected_manifest:
        raise ValueError("interval manifest changed after task selection")
    manifest = json.loads(raw)
    if (manifest["id"], manifest["version"]) != ("interval-availability", 1) or tuple(
        v["id"] for v in manifest["variants"]
    ) != VARIANTS:
        raise ValueError("unsupported interval manifest")

    directions = (ROOT / "TASK.md").read_bytes()
    if digest(directions) != manifest["prompt_sha256"]:
        raise ValueError("interval prompt hash mismatch")

    fixtures = []
    for variant in manifest["variants"]:
        name = variant["id"]
        payload = (ROOT / "fixtures" / f"{name}.json").read_bytes()
        if digest(payload) != variant["sha256"]:
            raise ValueError(f"{name}: interval fixture hash mismatch")
        data = json.loads(payload)
        if set(data) != set(KINDS):
            raise ValueError(f"{name}: unsupported interval fields")
        for kind in KINDS:
            rows = data[kind]
            if len(rows) != variant[kind] or any(
                not is_row(row) or not (-(2**63) <= row[1] <= row[2] < 2**63)
                for row in rows
            ):
                raise ValueError(f"{name}: invalid {kind} rows")
        files = {INPUT: payload}
        metadata = {"input_sha256": variant["sha256"], "manifest_sha256": manifest_hash}
        if program is not None:
            files[PROGRAM] = program
            metadata["program_sha256"] = digest(program)
        fixtures.append(Fixture(name, files, metadata))
    if len({f.metadata["input_sha256"] for f in fixtures}) != len(fixtures):
        raise ValueError("interval variants must have different input bytes")
    return directions.decode("utf-8"), manifest_hash, fixtures


def effective_ranges(data):
    events = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for index, kind in enumerate(KINDS):
        for resource, start, end in data[kind]:
            if start < end:
                events[resource][start][index] += 1
                events[resource][end][index] -= 1

    report = []
    for resource, endpoints in sorted(events.items()):
        reservations = blackouts = 0
        opened = None
        for endpoint, (reserve_delta, blackout_delta) in sorted(endpoints.items()):
            # Apply all deltas at an endpoint before testing the half-open segment.
            reservations += reserve_delta
            blackouts += blackout_delta
            available = reservations > 0 and blackouts == 0
            if available and opened is None:
                opened = endpoint
            elif not available and opened is not None:
                report.append([resource, opened, endpoint])
                opened = None
    return report


def verify(fixture, state):
    original = fixture.files[INPUT]
    if state.files.get(INPUT) != original:
        return Verdict(False, 0.0, {"reason": "input_modified"})
    raw = state.files.get("report.json")
    if raw is None:
        return Verdict(False, 0.0, {"reason": "missing_report"})
    try:
        submitted = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return Verdict(False, 0.0, {"reason": "invalid_json"})
    if not isinstance(submitted, list) or any(not is_row(row) for row in submitted):
        return Verdict(False, 0.0, {"reason": "invalid_report_shape_or_types"})

    expected = effective_ranges(json.loads(original))
    solved = submitted == expected
    return Verdict(
        solved,
        float(solved),
        {
            "reason": "exact" if solved else "wrong_intervals",
            "expected_rows": len(expected),
            "observed_rows": len(submitted),
        },
    )
