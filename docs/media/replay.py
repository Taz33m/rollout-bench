"""Print the recorded control results used by the VHS demos."""

import argparse
import json
from pathlib import Path
import sys
import time

EVIDENCE = Path(__file__).with_name("evidence.json")


def accent(text, color):
    return f"\033[{color}m{text}\033[0m" if sys.stdout.isatty() else str(text)


def emit(text="", pause=0):
    print(text, flush=True)
    if pause and sys.stdout.isatty():
        time.sleep(pause)


def order_repair(run):
    emit(
        accent("order total repair", "1;36")
        + accent("  /  scripted control replay", "37")
    )
    emit()
    header = f"{'control':<26}{'200':>6}{'800':>6}{'2,000':>7}{'reward':>10}"
    emit(accent(header, "37"), 0.2)
    for name, scores, reward in run["controls"]:
        cells = "".join(
            accent(f"{score:>{width}}", "32" if score else "33")
            for score, width in zip([*scores, reward], [6, 6, 7, 10], strict=True)
        )
        emit(f"{name:<26}{cells}", 0.45)
    emit()
    fixed = run["corrupting_write"]["rows_fixed"]
    touched = run["corrupting_write"]["protected_violations"]
    emit(f"corrupting write  {fixed} totals fixed, {touched} protected values changed")
    checks = run["fixture_checks_passed"]
    defeated, attempted = run["shortcuts"]
    emit(
        accent(
            f"{checks} fixture checks passed  /  {defeated}/{attempted} shortcuts scored zero",
            "32",
        )
    )


def ledger_replay(run):
    emit(
        accent("ledger workspace", "1;36")
        + accent("  /  scripted control replay", "37")
    )
    emit()
    emit(f"save      sha256 {run['saved_sha256'][:16]}…", 0.55)
    emit(f"mutate    {len(run['steps'])} tool steps", 0.55)
    emit(f"restore   sha256 {run['restored_sha256'][:16]}…", 0.55)
    for index, step in enumerate(run["steps"], 1):
        matches = step["output_matches"] and step["state_matches"]
        indicator = accent("●" if matches else "×", "32" if matches else "31")
        if sys.stdout.isatty():
            print(
                f"\rreplay    {indicator}  {index:>2}/{len(run['steps'])}  output + state",
                end="",
                flush=True,
            )
            time.sleep(0.13)
    clear_line = "\r\033[K" if sys.stdout.isatty() else ""
    matches = sum(s["output_matches"] and s["state_matches"] for s in run["steps"])
    emit(
        f"{clear_line}replay    {matches}/{len(run['steps'])} outputs and state hashes match"
    )
    emit()
    scores = " / ".join(map(str, run["fixture_scores"]))
    emit(accent(f"grade     {scores}", "32"))
    emit(
        f"startup   {run['median_cold_start_seconds']:.3f} s median on local arm64 docker"
    )
    emit(
        f"cleanup   {run['remaining_containers']}/{run['checked_containers']} containers left"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("demo", choices=("sql", "ledger"))
    args = parser.parse_args()
    data = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    render = {"sql": order_repair, "ledger": ledger_replay}[args.demo]
    render(data[args.demo])


if __name__ == "__main__":
    main()
