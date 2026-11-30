"""Validate, launch, or summarize the preregistered Ledger Workspace run."""

import argparse
from decimal import Decimal
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from ledger_workspace import distribution
from review.calibration import cost_summary, summarize

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "calibration/ledger-v1"
RUN_CONFIG = PLAN / "run.toml"
VF = Path(sys.executable).with_name("vf-run")


def check():
    protocol = json.loads((PLAN / "freeze.json").read_text())
    for name, expected in protocol["sha256"].items():
        if distribution.digest((ROOT / name).read_bytes()) != expected:
            raise ValueError(f"frozen file changed: {name}")
        if "/ledger_workspace/" in name:
            installed = distribution.MANIFEST.parent / Path(name).name
            if distribution.digest(installed.read_bytes()) != expected:
                raise ValueError(
                    f"installed package differs from the freeze: {installed}"
                )
    for pkg, expected in protocol["versions"].items():
        if version(pkg) != expected:
            raise ValueError(f"expected {pkg} {expected}")
    plan = json.loads((PLAN / "plan.json").read_text())
    import verifiers.v1 as vf

    env = vf.load_environment(
        vf.SingleAgentEnvConfig(
            taskset={"id": "ledger-workspace", "distribution": "calibration-v1"}
        )
    )
    tiers = json.loads(distribution.MANIFEST.read_text())["tasks"]
    if {t.hash: tiers[t.data.id]["tier"] for t in env.taskset} != plan["tasks"]:
        raise ValueError("installed Prime tasks differ from the freeze")
    return protocol


def dry_config():
    with TemporaryDirectory(prefix="ledger-config-") as directory:
        subprocess.run(
            [str(VF), "@", str(RUN_CONFIG), "--dry-run", "true", "-o", directory],
            cwd=ROOT,
            check=True,
            stdout=sys.stderr,
        )
        (path,) = Path(directory).glob("*/configs/resolved/run.json")
        return json.loads(path.read_text())


def comparable(config):
    return {
        k: v for k, v in config.items() if k not in ("output_dir", "run", "verbose")
    }


def report(run_dir, protocol):
    observed = json.loads((run_dir / "configs/resolved/run.json").read_text())
    if comparable(observed) != comparable(dry_config()):
        raise ValueError(
            "run configuration differs from frozen model, sampling or environment"
        )
    r = summarize(run_dir, PLAN / "plan.json", (1, 2, 4))
    tier_map = json.loads((PLAN / "plan.json").read_text())["tasks"]
    for tier in r["tiers"]:
        amounts = [
            e["inference_usd"]
            for e in r["attempts"].values()
            if tier_map[e["task"]] == tier
        ]
        r["tiers"][tier]["inference_cost"] = cost_summary(amounts)
    n = observed["num_rollouts"]
    complete = all(
        t["attempted"] == n and t["scored"] == n for t in r["tasks"].values()
    )
    mean = r["pass_at_k"]["1"]["value"]
    rates = [r["tiers"][tier]["pass_at_k"]["1"]["value"] for tier in distribution.TIERS]
    nonflat = len(set(rates)) > 1 if complete else None
    r["gate"] = {
        "complete": complete,
        "mean_solve_rate": mean if complete else None,
        "in_target": 0.2 <= mean <= 0.6 if complete else None,
        "nonflat": nonflat,
        "passed": bool(nonflat and 0.2 <= mean <= 0.6) if complete else None,
    }
    # Provide a separate rate-card estimate when Prime omits billed usage.cost.
    prices = protocol["prime_prices_usd_per_million"]
    estimates = []
    for line in (run_dir / "traces.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        ep = json.loads(line)
        calls = [c.get("usage") for tr in ep["traces"] for c in tr.get("calls", [])]
        calls.extend(u for tr in ep["traces"] for u in tr.get("extra_usage", []))
        estimate = None
        if calls and all(
            u is not None and "prompt_tokens" in u and "completion_tokens" in u
            for u in calls
        ):
            estimate = sum(
                (
                    Decimal(u["prompt_tokens"]) * Decimal(prices["input"])
                    + Decimal(u.get("cached_input_tokens") or 0)
                    * Decimal(prices["cache_read"])
                    + Decimal(u["completion_tokens"]) * Decimal(prices["output"])
                )
                for u in calls
            ) / Decimal(1000000)
        estimates.append(estimate)
    r["estimated_inference_cost_at_frozen_rates"] = cost_summary(estimates)
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["check", "run", "report"])
    args = ap.parse_args()
    protocol = check()
    cfg = tomllib.loads(RUN_CONFIG.read_text())
    folder = ROOT / cfg["output_dir"] / cfg["run"]["dir"]
    if args.command == "report":
        print(
            json.dumps(report(folder, protocol), indent=2, default=str, allow_nan=False)
        )
    elif args.command == "check":
        dry_config()
        print(
            "Verified nine frozen tasks, package and run configuration. No inference requested."
        )
    else:
        env = os.environ.copy()
        if not env.get("PRIME_API_KEY"):
            local = Path.home() / ".prime/config.json"
            env["PRIME_API_KEY"] = json.loads(local.read_text())["api_key"]
        env["RL_TRACE_DIR"] = str(folder / "sandbox")
        subprocess.run([str(VF), "@", str(RUN_CONFIG)], cwd=ROOT, env=env, check=True)


if __name__ == "__main__":
    main()
