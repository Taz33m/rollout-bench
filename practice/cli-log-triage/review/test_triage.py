import asyncio
import json
from pathlib import Path
import struct

import pytest
import verifiers.v1 as vf

from check import check, scripted_trace
from cli_log_triage.task import expected_report, fixtures, verify
from harness.verifier import EndState, Fixture
from harness.runner import Result, Outcome

HERE = Path(__file__).parent


def test_controls(tmp_path, monkeypatch):
    monkeypatch.setenv("RL_TRACE_DIR", str(tmp_path))
    evidence = asyncio.run(check(17, tmp_path))
    assert evidence["hacks_defeated"] == evidence["hacks_attempted"] == 5


@pytest.mark.determinism
def test_native_scorer_replays_all_three_fixtures(tmp_path, monkeypatch):
    monkeypatch.setenv("RL_TRACE_DIR", str(tmp_path))
    golden = json.loads((HERE / "seed-17.json").read_bytes())
    expected = golden["controls"][0]["final_state_sha256"]
    program = (HERE / "positive.sh").read_text()
    env = vf.load_environment(vf.SingleAgentEnvConfig(taskset={"id": "cli-log-triage"}))
    for _ in range(20):
        (task,) = env.taskset
        trace = scripted_trace(task, program)
        asyncio.run(task.score(trace))
        assert not trace.is_dropped and struct.pack("!d", trace.reward) == struct.pack(
            "!d", 1
        )
        hashes = []
        for item in trace.info["fixture_attempts"]:
            assert item["attempt"].endswith("-0") and item["outcome"] == "solved"
            events = (tmp_path / (item["attempt"] + ".jsonl")).read_text().splitlines()
            (report,) = [
                e
                for line in events
                if (e := json.loads(line))["event"] == "tool_result"
            ]
            hashes.append(report["state_sha256"])
        assert hashes == expected


def test_reference_uses_numeric_attempt_and_input_integrity():
    log = b'{"run":"a","stage":"x","status":"pass","attempt":10}\n{"run":"a","stage":"x","status":"fail","attempt":9}\n{"run":"b","stage":"x","status":"fail","attempt":1}\n'
    fixture = Fixture("boundary", {"events.jsonl": log})
    report = b'{"failed":[{"stage":"x","attempt":1,"run":"b"}]}'
    assert expected_report(log) == json.loads(report)
    assert verify(
        fixture, EndState({"events.jsonl": log, "report.json": report})
    ).solved
    for mutated in (
        report.replace(b":1,", b":true,"),
        report.replace(b":1,", b":1.0,"),
        report.replace(b":1,", b':0,"attempt":1,'),
        report + b"{}",
        b'{"failed":[]}',
        b"\xff",
        b"[" * 1500 + b"]" * 1500,
    ):
        assert (
            verify(
                fixture, EndState({"events.jsonl": log, "report.json": mutated})
            ).reward
            == 0
        )
    assert (
        verify(fixture, EndState({"events.jsonl": b"", "report.json": report})).reward
        == 0
    )


def test_seed_and_perturbations():
    assert fixtures(17) == fixtures(17)
    assert fixtures(17) != fixtures(71)
    assert len({f.files["events.jsonl"] for f in fixtures(17)}) == 3


@pytest.mark.parametrize("outcome", [Outcome.INFRA, Outcome.VERIFIER])
def test_unscored_fixture_drops_prime_trace(monkeypatch, tmp_path, outcome):
    env = vf.load_environment(vf.SingleAgentEnvConfig(taskset={"id": "cli-log-triage"}))
    (task,) = env.taskset
    trace = scripted_trace(task, "true")

    def failed(*args, **kwargs):
        return [Result(outcome, None, tmp_path / "attempt")] * 3

    monkeypatch.setattr("cli_log_triage.run_variants", failed)
    with pytest.raises(vf.TaskError):
        asyncio.run(task.score(trace))
    assert trace.dropped == outcome.value
