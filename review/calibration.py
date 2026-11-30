"""Summarize a single-agent Prime vf-run directory against a frozen tier assignment."""

import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
from math import comb
from pathlib import Path
import re
from statistics import mean

from verifiers.v1.episode import WireEpisode
from verifiers.v1.task import task_key

from harness.reports import unique_keys


def load_json(path):
    data = path.read_bytes()
    return json.loads(data, object_pairs_hook=unique_keys), hashlib.sha256(
        data
    ).hexdigest()


def dollars(value):
    if isinstance(value, bool):
        raise ValueError("expected a nonnegative dollar amount")
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError("expected a finite, nonnegative dollar amount")
    return amount


def inference_cost(trace):
    if trace is None:
        return None
    usage = [call.usage for call in trace.calls] + list(trace.extra_usage)
    if not usage or any(item is None or item.cost is None for item in usage):
        return None
    return sum((dollars(item.cost) for item in usage), Decimal(0))


def cost_summary(values):
    recorded = [v for v in values if v is not None]
    total = sum(recorded, Decimal(0))
    return {
        "episodes_with_cost": len(recorded),
        "usd_on_fully_measured_episodes": str(total) if recorded else None,
        "mean_usd_per_attempt": str(total / len(values))
        if values and len(recorded) == len(values)
        else None,
    }


def pass_rates(tasks, ks):
    """Macro-average each task's without-replacement pass@k estimate."""
    result = {}
    for k in ks:
        available = [t for t in tasks if t["scored"] >= k]
        value = None
        if tasks and len(available) == len(tasks):
            estimates = []
            for task in tasks:
                samples = comb(task["scored"], k)
                all_wrong = comb(task["scored"] - task["solved"], k)
                estimates.append((samples - all_wrong) / samples)
            value = mean(estimates)
        result[str(k)] = {"tasks_with_k": len(available), "value": value}
    return result


def correctness(episode, trace, gate):
    if trace is not None and trace.dropped is not None:
        return None, trace.dropped
    if not episode.ok or trace is None or not trace.ok:
        return None, "episode_error" if not episode.ok else "incomplete_trace"
    signal = trace.rewards.get(gate)
    if signal is None:
        return None, "missing_correctness"
    if signal.score not in (0, 1):
        raise ValueError(f"{gate} must be a binary correctness signal")
    return int(signal.score), None


def summarize(run_dir, plan_path, ks=(1,), receipts_path=None):
    """Read Prime's saved episodes. Never run a policy or call a billing service."""
    plan, plan_hash = load_json(plan_path)
    if not isinstance(plan, dict) or set(plan) - {
        "tasks",
        "model",
        "reward",
        "verifier_sha256",
    }:
        raise ValueError("unrecognized calibration plan fields")
    if "verifier_sha256" in plan and (
        not isinstance(plan["verifier_sha256"], str)
        or not re.fullmatch(r"[a-f0-9]{64}", plan["verifier_sha256"])
    ):
        raise ValueError("expected a SHA-256 digest for the pinned verifier")
    tiers = plan["tasks"]
    if (
        not isinstance(tiers, dict)
        or not tiers
        or any(
            not re.fullmatch(r"[a-f0-9]{64}", h)
            or not isinstance(t, str)
            or not t.strip()
            for h, t in tiers.items()
        )
    ):
        raise ValueError("tasks must map each frozen Prime task hash to a tier")
    if not all(
        isinstance(plan.get(key), str) and plan[key].strip()
        for key in ("model", "reward")
    ):
        raise ValueError("specify a model and a named binary reward")
    ks = sorted({1, *ks})
    if any(type(k) is not int or k < 1 for k in ks):
        raise ValueError("k must be a positive integer")
    config_path = run_dir / "configs/resolved/run.json"
    config, config_hash = load_json(config_path)
    if config["model"] != plan["model"]:
        raise ValueError("model differs from the frozen plan")
    target = config["num_rollouts"]
    if type(target) is not int or target < 1:
        raise ValueError("expected a positive num_rollouts in the saved run config")
    receipts, receipts_hash = load_json(receipts_path) if receipts_path else ({}, None)
    if not isinstance(receipts, dict):
        raise ValueError("receipts must be keyed by Prime episode ID")

    tasks = {
        h: {"tier": tier, "attempted": 0, "scored": 0, "solved": 0}
        for h, tier in tiers.items()
    }
    attempts = {}
    trace_ids = set()
    run_ids = set()
    environments = set()
    versions = set()
    excluded = Counter()
    trace_digest = hashlib.sha256()
    with (run_dir / "traces.jsonl").open("rb") as stream:
        for line in stream:
            trace_digest.update(line)
            if not line.strip():
                continue
            row = json.loads(line, object_pairs_hook=unique_keys)
            if not row.get("id") or any(not t.get("id") for t in row["traces"]):
                raise ValueError("missing episode or trace ID")
            ep = WireEpisode.model_validate(row)
            if ep.id in attempts or len(ep.traces) > 1:
                raise ValueError(
                    f"duplicate episode or unsupported multi-agent episode {ep.id}"
                )
            h = ep.task.hash
            if h not in tasks or h != task_key(row["task"]["data"]):
                raise ValueError(f"unexpected task content in episode {ep.id}")
            if ep.run is None:
                raise ValueError("expected a vf-run episode with a run ID")
            run_ids.add(ep.run.id)
            environments.add(ep.env.id)
            trace = ep.traces[0] if ep.traces else None
            if trace is not None:
                if (
                    trace.id in trace_ids
                    or trace.task.hash != h
                    or task_key(row["traces"][0]["task"]["data"]) != h
                ):
                    raise ValueError(
                        f"duplicate trace or mismatched task in episode {ep.id}"
                    )
                trace_ids.add(trace.id)
                if trace.run is None or trace.run.id != ep.run.id:
                    raise ValueError(f"trace run differs from episode {ep.id}")
                if any(
                    call.model and call.model != plan["model"] for call in trace.calls
                ):
                    raise ValueError(f"model mismatch in trace {trace.id}")
            solved, reason = correctness(ep, trace, plan["reward"])
            task = tasks[h]
            task["attempted"] += 1
            if reason is None:
                versions.add(trace.info.get("verifier_sha256"))
                task["scored"] += 1
                task["solved"] += solved
            else:
                excluded[reason] += 1
            invoice = receipts.get(ep.id)
            cost = None
            if ep.id in receipts:
                if (
                    not isinstance(invoice, dict)
                    or not isinstance(invoice.get("source"), str)
                    or not invoice["source"].strip()
                ):
                    raise ValueError(f"missing cost source for episode {ep.id}")
                cost = dollars(invoice["total_usd"])
            attempts[ep.id] = {
                "trace_id": trace.id if trace is not None else None,
                "task": h,
                "solved": solved,
                "excluded": reason,
                "inference_usd": inference_cost(trace),
                "total_usd": cost,
                "cost_source": invoice["source"] if invoice else None,
            }
    if len(run_ids) > 1 or len(environments) > 1 or len(versions) > 1:
        raise ValueError("mixed runs, environments or verifier revisions")
    if "verifier_sha256" in plan and versions and versions != {plan["verifier_sha256"]}:
        raise ValueError("verifier revision differs from the frozen plan")
    if set(receipts) - attempts.keys():
        raise ValueError("receipt has no matching episode in this run")

    all_tasks = list(tasks.values())
    rows = list(attempts.values())
    by_tier = {}
    for tier in dict.fromkeys(tiers.values()):
        members = [task for task in all_tasks if task["tier"] == tier]
        by_tier[tier] = {
            "task_count": len(members),
            "attempted": sum(task["attempted"] for task in members),
            "scored": sum(task["scored"] for task in members),
            "solved": sum(task["solved"] for task in members),
            "pass_at_k": pass_rates(members, ks),
        }
    return {
        "model": plan["model"],
        "reward": plan["reward"],
        "run_id": next(iter(run_ids), None),
        "environment": next(iter(environments), None),
        "verifier_sha256": next(iter(versions), None),
        "sha256": {
            "plan": plan_hash,
            "config": config_hash,
            "traces": trace_digest.hexdigest(),
            "receipts": receipts_hash,
        },
        "rollouts_requested_per_task": target,
        "tasks_with_requested_scored_count": sum(
            t["scored"] >= target for t in all_tasks
        ),
        "attempted": len(rows),
        "scored": sum(t["scored"] for t in all_tasks),
        "excluded": dict(excluded),
        "inference_cost": cost_summary([r["inference_usd"] for r in rows]),
        "total_cost": cost_summary([r["total_usd"] for r in rows]),
        "pass_at_k": pass_rates(all_tasks, ks),
        "tiers": by_tier,
        "tasks": tasks,
        "attempts": attempts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--k", type=int, nargs="+", default=[1])
    parser.add_argument(
        "--receipts", type=Path, help="measured total USD and source per episode ID"
    )
    args = parser.parse_args()
    try:
        report = summarize(args.run_dir, args.plan, args.k, args.receipts)
    except (OSError, ValueError, KeyError, ArithmeticError) as exc:
        parser.exit(2, f"Could not summarize this run: {exc}\n")
    print(json.dumps(report, indent=2, default=str, allow_nan=False))


if __name__ == "__main__":
    main()
