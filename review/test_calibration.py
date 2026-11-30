import json

import pytest
from verifiers.v1.task import task_key

from calibration import summarize


def episode(label, index, score, *, drop=None, costs=()):
    data = {"id": label, "prompt": label}
    task = {"type": "Practice", "data": data, "hash": task_key(data)}
    run = {"type": "eval", "id": "control-run"}
    eid = f"{label}-{index}"
    calls = [
        {
            "model": "control",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": cost},
        }
        for cost in costs
    ]
    trace = {
        "id": "trace-" + eid,
        "agent": {"config": {}},
        "task": task,
        "run": run,
        "ok": True,
        "dropped": drop,
        "calls": calls,
        "rewards": {
            "correct": {"score": score, "weight": 0.25} if score is not None else None
        },
    }
    return {
        "id": eid,
        "run": run,
        "env": {"id": "practice"},
        "task": task,
        "ok": True,
        "traces": [trace],
    }


def save(tmp_path, episodes, tiers=None):
    config = tmp_path / "configs/resolved/run.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"model": "control", "num_rollouts": 4}))
    (tmp_path / "traces.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in episodes)
    )
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "model": "control",
                "reward": "correct",
                "tasks": tiers or {e["task"]["hash"]: "control" for e in episodes},
            }
        )
    )
    return plan


def test_task_weighting_exclusions_and_unavailable_k(tmp_path):
    a = [episode("a", i, int(i == 0)) for i in range(4)]
    b = [episode("b", i, 1) for i in range(2)]
    rows = [*a, *b, episode("a", 4, 1, drop="infra_error"), episode("b", 2, None)]
    plan = save(
        tmp_path, rows, {a[0]["task"]["hash"]: "hard", b[0]["task"]["hash"]: "easy"}
    )
    r = summarize(tmp_path, plan, [2, 3])
    assert (r["attempted"], r["scored"]) == (8, 6)
    assert r["excluded"] == {"infra_error": 1, "missing_correctness": 1}
    assert r["pass_at_k"]["1"]["value"] == 0.625
    assert r["pass_at_k"]["2"]["value"] == 0.75
    assert r["pass_at_k"]["3"] == {"tasks_with_k": 1, "value": None}
    hard = r["tiers"]["hard"]
    assert (hard["task_count"], hard["attempted"], hard["scored"], hard["solved"]) == (
        1,
        5,
        4,
        1,
    )
    assert hard["pass_at_k"]["2"]["value"] == 0.5
    assert r["tasks_with_requested_scored_count"] == 1


def test_spend_includes_dropped_episodes_and_preserves_partial_coverage(tmp_path):
    rows = [
        episode("a", 0, 1, costs=[0]),
        episode("a", 1, None, drop="infra_error", costs=[0.05, None]),
    ]
    plan = save(tmp_path, rows)
    file = tmp_path / "costs.json"
    bills = {"a-0": {"source": "fixture-1", "total_usd": "0.01"}}
    file.write_text(json.dumps(bills))
    r = summarize(tmp_path, plan, receipts_path=file)
    assert r["inference_cost"] == {
        "episodes_with_cost": 1,
        "usd_on_fully_measured_episodes": "0.0",
        "mean_usd_per_attempt": None,
    }
    assert r["total_cost"]["mean_usd_per_attempt"] is None
    bills["a-1"] = {"source": "fixture-2", "total_usd": "0.21"}
    file.write_text(json.dumps(bills))
    r = summarize(tmp_path, plan, receipts_path=file)
    assert r["total_cost"]["mean_usd_per_attempt"] == "0.11"
    assert r["attempts"]["a-1"]["cost_source"] == "fixture-2"


def test_planned_but_absent_tasks_remain_in_denominator(tmp_path):
    row = episode("a", 0, 1)
    plan = save(tmp_path, [row], {row["task"]["hash"]: "easy", "0" * 64: "hard"})
    r = summarize(tmp_path, plan)
    assert r["pass_at_k"]["1"] == {"tasks_with_k": 1, "value": None}
    assert r["tiers"]["hard"]["pass_at_k"]["1"]["value"] is None


@pytest.mark.parametrize(
    "change",
    [
        "duplicate_episode",
        "duplicate_trace",
        "task_changed",
        "mixed_model",
        "mixed_verifier",
        "fractional_reward",
        "trace_run",
    ],
)
def test_rejects_misleading_inputs(tmp_path, change):
    rows = [episode("a", 0, 1), episode("a", 1, 0)]
    second = rows[1]
    trace = second["traces"][0]
    if change == "duplicate_episode":
        second["id"] = rows[0]["id"]
    elif change == "duplicate_trace":
        trace["id"] = rows[0]["traces"][0]["id"]
    elif change == "task_changed":
        trace["task"]["data"]["prompt"] = "another task"
    elif change == "mixed_model":
        trace["calls"] = [{"model": "another"}]
    elif change == "mixed_verifier":
        trace["info"] = {"verifier_sha256": "f" * 64}
    elif change == "trace_run":
        trace["run"] = {"type": "eval", "id": "other"}
    else:
        trace["rewards"]["correct"]["score"] = 0.5
    with pytest.raises(ValueError):
        summarize(tmp_path, save(tmp_path, rows))
