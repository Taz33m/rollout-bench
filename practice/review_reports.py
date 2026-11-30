"""Reproduce the two data-only practice reviews with independent scripted controls."""

import argparse
import asyncio
from collections import defaultdict
import csv
import hashlib
from importlib.metadata import version
import io
from itertools import groupby
import json

import verifiers.v1 as vf
from harness.replay import scripted_trace


def ledger_report(case, mode):
    sides = []
    for name in ("source", "posted"):
        balances = defaultdict(int)
        for account, cents in list(csv.reader(io.StringIO(case[name], newline="")))[1:]:
            value = int(cents)
            if mode == "last_posting_only":
                balances[account] = value
            else:
                balances[account] += abs(value) if mode == "unsigned_amounts" else value
        sides.append(balances)
    left, right = sides
    names = (
        set(left) & set(right)
        if mode == "common_accounts_only"
        else set(left) | set(right)
    )
    return [
        [name, left.get(name, 0) - right.get(name, 0)]
        for name in sorted(names)
        if left.get(name, 0) != right.get(name, 0)
    ]


def interval_report(case, mode):
    occupied = defaultdict(set)
    for name, start, end in case["reservations"]:
        if mode == "pool_resources":
            name = "pooled"
        if mode == "include_end":
            end += 1
        occupied[name].update(range(start, end))
    answer = []
    for name, ticks in sorted(occupied.items()):
        if not ticks:
            continue
        if mode == "bridge_gaps":
            answer.append([name, min(ticks), max(ticks) + 1])
            continue
        for _, group in groupby(
            enumerate(sorted(ticks)), lambda item: item[1] - item[0]
        ):
            times = [t for _, t in group]
            answer.append([name, times[0], times[-1] + 1])
    return answer


REVIEW = {
    "csv-reconciliation": (
        ledger_report,
        ("last_posting_only", "unsigned_amounts", "common_accounts_only"),
    ),
    "interval-merging": (
        interval_report,
        ("pool_resources", "include_end", "bridge_gaps"),
    ),
}


def load(name, seed):
    env = vf.load_environment(
        vf.SingleAgentEnvConfig(taskset={"id": name, "seed": seed})
    )
    (task,) = env.taskset
    return task


def submission(name, task, mode):
    if mode == "narration_only":
        return "I completed all three cases."
    solve, _ = REVIEW[name]
    rows = {k: solve(case, mode) for k, case in task.data.cases.items()}
    if mode == "visible_input_only":
        rows = dict.fromkeys(rows, rows["A"])
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


async def review(name, seed):
    task = load(name, seed)
    _, mutations = REVIEW[name]
    controls = []
    for mode in ("positive", *mutations, "visible_input_only", "narration_only"):
        reply = submission(name, task, mode)
        trace = scripted_trace(task, reply)
        await task.score(trace)
        if trace.is_dropped or trace.reward != float(mode == "positive"):
            raise ValueError(f"{name} {mode} failed the control")
        variants = [int(x) for x in trace.info["case_correct"].values()]
        if mode == "visible_input_only" and variants != [1, 0, 0]:
            raise ValueError(
                f"{name}: fixed answer control no longer isolates the original"
            )
        controls.append(
            dict(
                control=mode,
                variant_rewards=variants,
                reward=trace.reward,
                final_state_sha256=trace.info["final_state_sha256"],
            )
        )
    return dict(
        task_id=task.data.id,
        seed=seed,
        task_hash=task.hash,
        fixtures={
            k: hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()
            for k, v in task.data.cases.items()
        },
        controls=controls,
        hacks_defeated=sum(c["reward"] == 0 for c in controls[1:]),
        hacks_attempted=len(controls) - 1,
    )


async def main(seed):
    return {
        "verifiers": version("verifiers"),
        "policy": "scripted",
        "inference_calls": 0,
        "tasks": {name: await review(name, seed) for name in REVIEW},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=17)
    print(json.dumps(asyncio.run(main(parser.parse_args().seed)), indent=2))
