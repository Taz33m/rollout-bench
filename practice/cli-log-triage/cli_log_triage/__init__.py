"""Single-turn Prime Intellect taskset with a host-side execution grader."""

import asyncio
import os
from pathlib import Path

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness

from harness.prime_tools import WorkspaceConfig, WorkspaceState
from harness.runner import run_variants
from harness.sandbox import Limits
from harness.verifier import Outcome
from .task import PROMPT, fixtures, verify


class TriageData(vf.TaskData):
    seed: int


class TriageTaskConfig(vf.TaskConfig):
    interactive: bool = False


class TriageConfig(vf.TasksetConfig):
    seed: int = 17
    task: TriageTaskConfig = TriageTaskConfig()


class TriageTask(vf.Task[TriageData, WorkspaceState, TriageTaskConfig]):
    @classmethod
    def toolsets(cls, config):
        if config.interactive:
            from .tools import TriageTools

            directory = Path(os.environ.get("RL_TRACE_DIR", "traces")).resolve()
            return [TriageTools(WorkspaceConfig(trace_dir=directory))]
        return []

    @vf.stop
    async def single_turn(self, trace: vf.Trace) -> bool:
        return not self.config.interactive and trace.num_turns >= 1

    @vf.reward(weight=1)
    async def triage_report(self, trace: vf.Trace) -> float:
        if self.config.interactive:
            trace.info["workspace_attempt"] = trace.state.workspace_attempt
            if trace.state.workspace_failure == "infra_error":
                trace.drop("infra_error")
                raise vf.TaskError("interactive workspace transport failed")
            if trace.state.workspace_failure == "agent_failed":
                trace.info["submission_error"] = "interactive workspace resource limit"
                return 0.0
        original, *variants = fixtures(self.data.seed)
        program = trace.last_reply or ""
        try:
            encoded = program.encode("utf-8")
        except UnicodeEncodeError:
            encoded = b"\x00"
        if b"\x00" in encoded or len(encoded) > 65536:
            trace.info["submission_error"] = "invalid shell program encoding or length"
            return 0.0
        results = await asyncio.to_thread(
            run_variants,
            original,
            variants,
            ["sh", "-c", program],
            verifier=verify,
            limits=Limits(wall_seconds=2),
            trace_dir=Path(os.environ.get("RL_TRACE_DIR", "traces")),
        )
        trace.info["fixture_attempts"] = [
            {
                "id": fixture.id,
                "outcome": result.outcome.value,
                "reward": result.reward,
                "attempt": result.trace.stem,
            }
            for fixture, result in zip([original, *variants], results, strict=True)
        ]
        for result in results:
            if result.reward is None:
                trace.drop(result.outcome.value)
                raise vf.TaskError(f"{result.outcome.value} during {result.trace.stem}")
        return float(all(result.outcome == Outcome.SOLVED for result in results))


class LogTriageTaskset(vf.Taskset[TriageTask, TriageConfig]):
    def load(self) -> list[TriageTask]:
        prompt = PROMPT
        if self.config.task.interactive:
            prompt += (
                "\n\nYou may inspect the first input with the workspace tools. "
                "Submit the complete shell program in your final reply. "
                "Grading starts with fresh copies of each input."
            )
        return [
            TriageTask(
                TriageData(
                    id=f"cli-log-triage-{self.config.seed}",
                    prompt=prompt,
                    seed=self.config.seed,
                ),
                self.config.task,
            )
        ]


# The bundled text-only harness takes one submission. Execution happens in fresh
# capped containers controlled by the host-side grader.
__all__ = ["LogTriageTaskset", "NullHarness"]
