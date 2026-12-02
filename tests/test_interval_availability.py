"""Check half-open boundaries and the packaged Prime task entry point."""

from itertools import groupby
import json
import random

import pytest

from harness.verifier import EndState, Fixture
from interval_availability.review import program_for
from interval_availability.task import INPUT, effective_ranges, load_inputs, verify
from review.scripted_episode import scripted_episode


def test_event_sweep_matches_a_pointwise_reference():
    rng = random.Random(317)
    names = ("a", "A", "é")
    for _ in range(250):
        data = {}
        for kind in ("reservations", "blackouts"):
            rows = []
            for _ in range(rng.randrange(35)):
                start, end = sorted(rng.choices(range(-12, 13), k=2))
                rows.append([rng.choice(names), start, end])
            data[kind] = rows
        expected = []
        for name in sorted(names):
            occupied = [
                {
                    point
                    for resource, left, right in data[kind]
                    if resource == name
                    for point in range(left, right)
                }
                for kind in ("reservations", "blackouts")
            ]
            visible = sorted(occupied[0] - occupied[1])
            for _, group in groupby(enumerate(visible), lambda pair: pair[1] - pair[0]):
                run = [point for _, point in group]
                expected.append([name, run[0], run[-1] + 1])
        assert effective_ranges(data) == expected


@pytest.mark.parametrize(
    ("submission", "reason"),
    [
        (b'[["room",false,1]]', "invalid_report_shape_or_types"),
        (b'[["room",0,1.0]]', "invalid_report_shape_or_types"),
        (b'[["room",0,NaN]]', "invalid_report_shape_or_types"),
        (b"[]", "wrong_intervals"),
        (b"\xff", "invalid_json"),
    ],
)
def test_report_types_and_utf8(submission, reason):
    raw = json.dumps({"reservations": [["room", 0, 1]], "blackouts": []}).encode()
    fixture = Fixture("types", {INPUT: raw})
    verdict = verify(fixture, EndState(files={INPUT: raw, "report.json": submission}))
    assert verdict.reward == 0 and verdict.diagnostics["reason"] == reason


def test_fully_blacked_out_ranges_allow_an_empty_report():
    raw = b'{"reservations":[["room",0,9]],"blackouts":[["room",0,9]]}'
    fixture = Fixture("empty", {INPUT: raw})
    assert (
        verify(fixture, EndState(files={INPUT: raw, "report.json": b"[]"})).reward == 1
    )


def test_prime_interval_episode(tmp_path):
    _, _, fixtures = load_inputs()
    control = program_for("exact", fixtures[0].metadata["input_sha256"])
    episode, trace, requests = scripted_episode(
        tmp_path, "interval-availability", control
    )
    assert episode.ok and trace.reward == 1 and not trace.is_dropped
    assert len(requests) == 1
    assert [row["reward"] for row in trace.info["fixture_attempts"]] == [1, 1, 1]
    assert len(list(tmp_path.glob("rl-*.jsonl"))) == 3
