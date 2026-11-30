"""Prime v1 adapter. The independent verifier is supplied on the trusted host."""

import asyncio
import os
from pathlib import Path

import verifiers.v1 as vf
from verifiers.v1.harnesses.null import NullHarness
from harness.verifier import Outcome

from .fixtures import sha256

ROOT = Path(__file__).parent


class OrderData(vf.TaskData):
    manifest_sha256: str


class OrderTask(vf.Task[OrderData]):
    @vf.stop
    async def single_turn(self, trace: vf.Trace) -> bool:
        return trace.num_turns >= 1

    @vf.reward(weight=1)
    async def exact_repair(self, trace: vf.Trace) -> float:
        from .runner import load_author_verifier, load_inputs, run_submission

        try:
            program = (trace.last_reply or "").encode("utf-8")
        except UnicodeEncodeError:
            return 0.0
        path = ROOT / "manifest.json"
        try:
            if sha256(path.read_bytes()) != self.data.manifest_sha256:
                raise ValueError("task manifest changed after task creation")
            cases = load_inputs(path, program)
        except Exception as exc:
            trace.drop("infra_error")
            raise vf.TaskError("could not load the frozen SQL inputs") from exc
        try:
            verify, verifier_hash = load_author_verifier()
            trace.info["verifier_sha256"] = verifier_hash
        except Exception as exc:
            trace.drop("verifier_error")
            raise vf.TaskError("independent host verifier unavailable") from exc
        try:
            results = await asyncio.to_thread(
                run_submission,
                cases,
                verify,
                Path(os.environ.get("RL_TRACE_DIR", "traces/order-total-repair")),
            )
        except OSError as exc:
            trace.drop("infra_error")
            raise vf.TaskError("could not complete the SQL rollout trace") from exc
        trace.info["fixture_attempts"] = [
            dict(
                id=f.id, outcome=r.outcome.value, reward=r.reward, attempt=r.trace.stem
            )
            for f, r in zip(cases, results, strict=True)
        ]
        for result in results:
            if result.reward is None:
                trace.drop(result.outcome.value)
                raise vf.TaskError(f"{result.outcome.value} during {result.trace.stem}")
        return float(all(result.outcome == Outcome.SOLVED for result in results))


class OrderTaskset(vf.Taskset[OrderTask]):
    def load(self):
        from .runner import load_manifest

        raw = (ROOT / "manifest.json").read_bytes()
        manifest = load_manifest(ROOT / "manifest.json")
        return [
            OrderTask(
                OrderData(
                    id=f"{manifest['id']}-v{manifest['version']}",
                    prompt=(ROOT / manifest["task"]).read_text(),
                    manifest_sha256=sha256(raw),
                ),
                self.config.task,
            )
        ]


__all__ = ["OrderTaskset", "NullHarness"]
