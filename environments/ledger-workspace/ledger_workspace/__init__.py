"""Prime Intellect multi-turn ledger reconciliation environment."""

import asyncio
import json
import os
from typing import Literal
from pathlib import Path

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness
from harness.prime_tools import WorkspaceConfig, WorkspaceState
from harness.runner import run_variants
from harness.verifier import Outcome

from . import distribution
from .task import MANIFEST, PROGRAM, PROMPT, digest, fixtures, verify


def trace_dir():
    return Path(os.environ.get("RL_TRACE_DIR", "traces/ledger-workspace")).resolve()


class LedgerData(vf.TaskData):
    manifest_sha256: str


class LedgerTask(vf.Task[LedgerData, WorkspaceState]):
    @classmethod
    def toolsets(cls, config):
        from .tools import LedgerTools

        return [LedgerTools(WorkspaceConfig(trace_dir=trace_dir()))]

    @vf.reward(weight=1)
    async def exact_reconciliation(self, trace: vf.Trace) -> float:
        if self.data.id != "ledger-workspace-v1":
            trace.info["verifier_sha256"] = distribution.grader_digest()
        trace.info["workspace_attempt"] = trace.state.workspace_attempt
        if trace.state.workspace_failure == "infra_error":
            trace.drop("infra_error")
            raise vf.TaskError("ledger workspace transport failed")
        program = trace.state.artifacts.get(PROGRAM)
        if trace.state.workspace_failure or program is None:
            return 0.0
        trace.info["submitted_sha256"] = digest(program)
        try:
            original, *variants = distribution.task_inputs(self.data, program)
            results = await asyncio.to_thread(
                run_variants,
                original,
                variants,
                ["python", "-I", "-B", PROGRAM],
                trace_dir=trace_dir(),
                verifier=verify,
            )
        except (OSError, ValueError) as exc:
            trace.drop("infra_error")
            raise vf.TaskError("could not prepare ledger grading") from exc
        trace.info["fixture_attempts"] = [
            {
                "id": case.id,
                "outcome": r.outcome.value,
                "reward": r.reward,
                "attempt": r.trace.stem,
            }
            for case, r in zip([original, *variants], results, strict=True)
        ]
        for r in results:
            if r.reward is None:
                trace.drop(r.outcome.value)
                raise vf.TaskError(f"{r.outcome.value} during ledger grading")
        return float(all(r.outcome == Outcome.SOLVED for r in results))


class LedgerConfig(vf.TasksetConfig):
    distribution: Literal["original", "calibration-v1"] = "original"


class LedgerTaskset(vf.Taskset[LedgerTask, LedgerConfig]):
    def load(self):
        if self.config.distribution == "calibration-v1":
            raw = distribution.MANIFEST.read_bytes()
            tasks = []
            for task_id, spec in json.loads(raw)["tasks"].items():
                directions = distribution.prompt(spec["tier"], spec["cutoff"])
                if digest(directions.encode()) != spec["prompt_sha256"]:
                    raise ValueError(f"calibration prompt changed for {task_id}")
                data = LedgerData(
                    id=task_id, prompt=directions, manifest_sha256=digest(raw)
                )
                distribution.task_inputs(data)
                tasks.append(LedgerTask(data, self.config.task))
            return tasks
        manifest_hash = digest(MANIFEST.read_bytes())
        fixtures(manifest_hash)
        return [
            LedgerTask(
                LedgerData(
                    id="ledger-workspace-v1",
                    prompt=PROMPT,
                    manifest_sha256=manifest_hash,
                ),
                self.config.task,
            )
        ]


__all__ = ["LedgerTaskset", "NullHarness"]
