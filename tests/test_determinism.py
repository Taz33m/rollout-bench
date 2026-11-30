"""Transport control only. Each practice env needs its own replay assertions."""

import random
import struct

import pytest

from harness.runner import Fixture, Outcome, Verdict, run_rollout


@pytest.mark.determinism
def test_fixed_seed_replays_identical_state_and_reward(tmp_path):
    payload = random.Random(17).randbytes(71)
    fixture = Fixture("transport-control-17", {"input": payload})
    observed = []

    def inspect_on_host(_, state):
        observed.append(state)
        ok = state.files == {"input": payload, "copy": payload}
        return Verdict(ok, float(ok))

    for _ in range(20):
        result = run_rollout(
            fixture,
            ["cp", "input", "copy"],
            verifier=inspect_on_host,
            trace_dir=tmp_path,
            infra_retries=0,
        )
        assert result.outcome == Outcome.SOLVED, result.trace.read_text()
        assert struct.pack("!d", result.reward) == struct.pack("!d", 1.0)
    assert len(observed) == 20
    assert all(s == observed[0] for s in observed)
    assert observed[0].modes == {"input": 0o100644, "copy": 0o100644}
    assert observed[0].links == {}
