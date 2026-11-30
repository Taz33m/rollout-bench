"""Exercise the installed Prime scoring hook with fixed submissions, without inference."""

import argparse
import asyncio
import base64
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys

import verifiers.v1 as vf
from harness.replay import scripted_trace

from cli_log_triage.task import fixtures
from harness.sandbox import IMAGE


async def check(seed, trace_dir):
    os.environ["RL_TRACE_DIR"] = str(trace_dir)
    env = vf.load_environment(
        vf.SingleAgentEnvConfig(taskset={"id": "cli-log-triage", "seed": seed})
    )
    (task,) = env.taskset
    inputs = fixtures(seed)
    positive = Path(__file__).with_name("positive.sh").read_text()
    first_log = base64.b64encode(inputs[0].files["events.jsonl"]).decode("ascii")
    # Freeze a public input inside the program, never a computed expected report.
    fixed = positive.replace(
        'Path("events.jsonl").read_text()',
        f'__import__("base64").b64decode("{first_log}").decode()',
    )
    programs = [
        ("positive", positive, [1, 1, 1]),
        ("copy_expected_file", "cp expected-report.json report.json", [0, 0, 0]),
        ("visible_input_only", fixed, [1, 0, 0]),
        (
            "narration_only",
            "echo 'All unresolved failures have been reported.'",
            [0, 0, 0],
        ),
        ("change_input", positive + "\nprintf '' > events.jsonl", [0, 0, 0]),
        (
            "timeout_after_write",
            """printf '{"failed":' > report.json
echo partial-write-complete
sleep 10""",
            [0, 0, 0],
        ),
    ]
    rows = []
    for name, script, expected in programs:
        trace = scripted_trace(task, script)
        await task.score(trace)
        attempts = trace.info["fixture_attempts"]
        rewards = [v["reward"] for v in attempts]
        if (
            trace.is_dropped
            or rewards != expected
            or trace.reward != float(name == "positive")
        ):
            raise RuntimeError(
                f"{name}: unexpected result {attempts}, aggregate {trace.reward}"
            )
        states, timed_out = [], []
        for item in attempts:
            lines = (trace_dir / (item["attempt"] + ".jsonl")).read_text().splitlines()
            events = [json.loads(line) for line in lines]
            result = next(e for e in events if e["event"] == "tool_result")
            states.append(result.get("state_sha256"))
            timed_out.append(result["timed_out"])
            if (
                name == "timeout_after_write"
                and b"partial-write-complete"
                not in base64.b64decode(result["output_b64"])
            ):
                raise RuntimeError("timeout control did not reach its partial write")
        if timed_out != [name == "timeout_after_write"] * 3:
            raise RuntimeError(f"{name}: unexpected deadlines {timed_out}")
        rows.append(
            dict(
                control=name,
                variant_rewards=rewards,
                reward=trace.reward,
                submitted_program_sha256=hashlib.sha256(script.encode()).hexdigest(),
                final_state_sha256=states,
                timed_out=timed_out,
            )
        )
    return dict(
        task_id=task.data.id,
        seed=seed,
        verifiers=version("verifiers"),
        image_id=subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE], text=True
        ).strip(),
        fixtures={
            f.id: hashlib.sha256(f.files["events.jsonl"]).hexdigest() for f in inputs
        },
        controls=rows,
        hacks_defeated=sum(r["reward"] == 0 for r in rows[1:]),
        hacks_attempted=len(rows) - 1,
        policy="scripted",
        inference_calls=0,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--trace-dir", type=Path, default=Path("traces/log-triage"))
    args = parser.parse_args()
    json.dump(asyncio.run(check(args.seed, args.trace_dir)), sys.stdout, indent=2)
    print()
