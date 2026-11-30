"""Prime episodes driven by scripted chat completions on loopback."""

import json
from pathlib import Path
import subprocess

import pytest
from review.scripted_episode import scripted_episode
from review_reports import REVIEW, load, submission


POSITIVE = Path(__file__).parent / "cli-log-triage/review/positive.sh"


@pytest.mark.parametrize("name", ["cli-log-triage", *REVIEW])
def test_prime_episode_with_scripted_completion(tmp_path, name):
    reply = (
        POSITIVE.read_text()
        if name == "cli-log-triage"
        else submission(name, load(name, 17), "positive")
    )
    episode, trace, _ = scripted_episode(tmp_path, name, reply)
    assert episode.ok and trace.reward == 1 and not trace.is_dropped
    if name == "cli-log-triage":
        assert [v["reward"] for v in trace.info["fixture_attempts"]] == [1, 1, 1]
    else:
        assert trace.info["case_correct"] == {"A": True, "B": True, "C": True}


def workspace_rows(tmp_path, trace):
    attempt = trace.state.workspace_attempt
    rows = [
        json.loads(line)
        for line in (tmp_path / f"{attempt}.jsonl").read_text().splitlines()
    ]
    assert rows[-1]["event"] == "sandbox_closed"
    assert not subprocess.check_output(
        ["docker", "ps", "-aq", "--filter", f"name=^/{attempt}$"]
    ).strip()
    return rows


@pytest.mark.parametrize(
    "scratch_only", [False, True], ids=["valid-submission", "scratch-only"]
)
def test_prime_five_tool_episode(tmp_path, scratch_only):
    program = POSITIVE.read_text()
    calls = [
        ("read_events", {"stage": "lint"}),
        ("list_packages", {"prefix": "verifiers"}),
        ("write_file", {"path": "solution.sh", "text": program}),
        ("shell", {"command": "sh solution.sh && cat report.json"}),
        ("emit_event", {"message": "inspection complete"}),
    ]
    reply = ":" if scratch_only else program
    episode, trace, requests = scripted_episode(
        tmp_path, "cli-log-triage", reply, calls=calls, interactive=True
    )
    assert episode.ok, (episode.errors, trace.errors)
    expected = 0 if scratch_only else 1
    assert not trace.is_dropped and trace.reward == expected
    assert [v["reward"] for v in trace.info["fixture_attempts"]] == [expected] * 3
    assert {t["function"]["name"] for t in requests[0]["tools"]} == {
        name for name, _ in calls
    }
    observations = [m for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in observations] == [
        f"call_{i}" for i in range(len(calls))
    ]
    observed = [json.loads(m["content"]) for m in observations]
    assert all(r["exit_code"] == 0 and not r["failure"] for r in observed)
    assert {
        json.loads(line)["stage"] for line in observed[0]["output"].splitlines()
    } == {"lint"}
    assert "verifiers-0.4.1-" in observed[1]["output"]
    assert json.loads(observed[3]["output"])["failed"]
    rows = workspace_rows(tmp_path, trace)
    assert [r["tool"] for r in rows if r["event"] == "tool_result"] == [
        name for name, _ in calls
    ]
    assert [r["message"] for r in rows if r["event"] == "policy_event"] == [
        "inspection complete"
    ]


def test_prime_workspace_outage_is_unscored(tmp_path):
    def interrupt_test_workspace(index):
        if index == 0:
            # The fresh test directory contains exactly this episode's workspace.
            (path,) = tmp_path.glob("rl-*.jsonl")
            events = [
                json.loads(line)["event"] for line in path.read_text().splitlines()
            ]
            assert events == ["rollout_started", "sandbox_ready"]
            assert (
                subprocess.check_output(
                    ["docker", "rm", "-f", path.stem], text=True
                ).strip()
                == path.stem
            )

    episode, trace, _ = scripted_episode(
        tmp_path,
        "cli-log-triage",
        POSITIVE.read_text(),
        calls=[("read_events", {})],
        interactive=True,
        before_reply=interrupt_test_workspace,
    )
    assert trace.is_dropped and trace.dropped == "infra_error"
    assert trace.state.workspace_failure == "infra_error"
    assert trace.rewards.get("triage_report") is None and not trace.info.get(
        "fixture_attempts"
    )
    rows = workspace_rows(tmp_path, trace)
    assert any(
        r["event"] == "tool_result" and r.get("failure") == "infra_error" for r in rows
    )


@pytest.mark.parametrize(
    "resource_limit", [False, True], ids=["input-error", "resource-limit"]
)
def test_prime_workspace_classifies_policy_errors(tmp_path, resource_limit):
    call = (
        ("shell", {"command": "truncate -s 17M oversized"})
        if resource_limit
        else ("write_file", {"path": "note", "text": "bad\x00text"})
    )
    episode, trace, requests = scripted_episode(
        tmp_path,
        "cli-log-triage",
        POSITIVE.read_text(),
        calls=[call],
        interactive=True,
    )
    assert episode.ok and not trace.is_dropped
    (observation,) = [
        json.loads(m["content"])
        for m in requests[-1]["messages"]
        if m["role"] == "tool"
    ]
    if resource_limit:
        assert observation["failure"] == "agent_failed"
        assert trace.reward == 0 and not trace.info.get("fixture_attempts")
    else:
        assert observation["exit_code"] == 2 and observation["failure"] is None
        assert trace.reward == 1 and len(trace.info["fixture_attempts"]) == 3
    workspace_rows(tmp_path, trace)
