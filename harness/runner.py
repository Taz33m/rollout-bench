"""One JSONL trace per attempt. The host verifier receives only fixture and final state."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json
import math
import subprocess
from pathlib import Path
import time
import uuid

from .sandbox import IMAGE, Limits, run_container, validate_argv
from .verifier import EndState, Fixture, Outcome, Verdict, verify


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    reward: float | None
    trace: Path


def run_rollout(
    fixture: Fixture,
    argv: Sequence[str],
    *,
    trace_dir: Path,
    verifier: Callable[[Fixture, EndState], Verdict] = verify,
    limits: Limits = Limits(),
    image: str = IMAGE,
    infra_retries: int = 1,
) -> Result:
    validate_argv(argv)
    if type(infra_retries) is not int or infra_retries < 0:
        raise ValueError("infra_retries must be a nonnegative integer")
    trace_dir.mkdir(parents=True, exist_ok=True)
    rollout = uuid.uuid4().hex
    for attempt in range(infra_retries + 1):
        name = f"rl-{rollout}-{attempt}"
        path = trace_dir / f"{name}.jsonl"
        with path.open("x", encoding="utf-8") as log:

            def emit(event, **fields):
                row = dict(
                    v=1,
                    rollout=rollout,
                    attempt=attempt,
                    fixture=fixture.id,
                    event=event,
                    time_ns=time.time_ns(),
                    **fields,
                )
                log.write(json.dumps(row, allow_nan=False) + "\n")
                log.flush()

            emit(
                "rollout_started",
                image=image,
                limits=vars(limits),
                fixture_metadata=fixture.metadata,
            )
            emit("tool_call", tool="exec", argv=list(argv))
            reward = None
            try:
                state, report = run_container(name, fixture, argv, limits, image)
            except (
                OSError,
                RuntimeError,
                ValueError,
                subprocess.SubprocessError,
            ) as exc:
                outcome = Outcome.INFRA
                emit("infra_error", detail=str(exc))
            else:
                emit("tool_result", tool="exec", **report)
                if report["timed_out"] or report.get("limit"):
                    outcome, reward = Outcome.FAILED, 0.0
                else:
                    try:
                        decision = verifier(fixture, state)
                        if (
                            not isinstance(decision, Verdict)
                            or type(decision.solved) is not bool
                        ):
                            raise ValueError(
                                "expected Verdict(solved=bool, reward=number)"
                            )
                        if (
                            not math.isfinite(decision.reward)
                            or decision.reward < 0
                            or (not decision.solved and decision.reward != 0)
                        ):
                            raise ValueError(
                                "reward must be finite, nonnegative and zero on failed correctness"
                            )
                        outcome = Outcome.SOLVED if decision.solved else Outcome.FAILED
                        reward = float(decision.reward)
                        if decision.diagnostics:
                            try:
                                emit(
                                    "verifier_diagnostics",
                                    diagnostics=decision.diagnostics,
                                )
                            except (ValueError, TypeError, RecursionError):
                                emit(
                                    "diagnostic_error",
                                    detail="diagnostics were not JSON-serializable",
                                )
                    except Exception as exc:
                        outcome = Outcome.VERIFIER
                        emit("verifier_error", detail=f"{type(exc).__name__}: {exc}")
            emit("rollout_finished", outcome=outcome.value, reward=reward)
        if outcome != Outcome.INFRA or attempt == infra_retries:
            return Result(outcome, reward, path)


def run_variants(
    original: Fixture, variants: Sequence[Fixture], argv: Sequence[str], **options
) -> list[Result]:
    """Replay the same action in a fresh container for each of three distinct inputs."""
    fixtures = [original, *variants]
    if len(fixtures) != 3 or len({f.id for f in fixtures}) != 3:
        raise ValueError("provide the original and two uniquely named perturbations")
    if any(
        f.files == other.files for i, f in enumerate(fixtures) for other in fixtures[:i]
    ):
        raise ValueError("each perturbation needs distinct public input bytes")
    return [run_rollout(f, argv, **options) for f in fixtures]
