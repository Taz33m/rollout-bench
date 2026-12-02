"""Prime v1 taskset for sandboxed interval merging."""

import asyncio
import os
from pathlib import Path

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness
from harness.runner import run_variants

from . import task


class IntervalData(vf.TaskData):
    manifest_sha256: str


class AvailabilityTask(vf.Task[IntervalData]):
    @vf.stop
    async def single_turn(self, trace: vf.Trace) -> bool:
        return trace.num_turns >= 1

    @vf.reward(weight=1)
    async def exact_intervals(self, trace: vf.Trace) -> float:
        try:
            program = (trace.last_reply or "").encode("utf-8")
        except UnicodeEncodeError:
            return 0.0
        if not program or len(program) > 48 * 1024:
            return 0.0

        try:
            _, _, cases = task.load_inputs(self.data.manifest_sha256, program)
            trace.info["verifier_sha256"] = task.digest(
                Path(task.__file__).read_bytes()
            )
            results = await asyncio.to_thread(
                run_variants,
                cases[0],
                cases[1:],
                ["python", "-I", "-B", task.PROGRAM],
                verifier=task.verify,
                trace_dir=Path(
                    os.environ.get("RL_TRACE_DIR", "traces/interval-availability")
                ),
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            trace.drop("infra_error")
            raise vf.TaskError(
                "could not load or run frozen interval fixtures"
            ) from exc

        trace.info["fixture_attempts"] = [
            {
                "fixture": f.id,
                "attempt": r.trace.stem,
                "outcome": r.outcome.value,
                "reward": r.reward,
            }
            for f, r in zip(cases, results, strict=True)
        ]
        for result in results:
            if result.reward is None:
                trace.drop(result.outcome.value)
                raise vf.TaskError(f"{result.outcome.value} during interval grading")
        return float(all(result.reward == 1.0 for result in results))


class AvailabilityTaskset(vf.Taskset[AvailabilityTask]):
    def load(self):
        directions, manifest, cases = task.load_inputs()
        first = cases[0].files[task.INPUT].decode("utf-8")
        return [
            AvailabilityTask(
                IntervalData(
                    id="interval-availability-v1",
                    prompt=directions + "\n\n" + first,
                    manifest_sha256=manifest,
                ),
                self.config.task,
            )
        ]


__all__ = ["AvailabilityTaskset", "NullHarness"]
