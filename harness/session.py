"""One private Docker container for the full sequence of tool calls in an episode."""

import asyncio
import base64
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryFile
import time
import uuid

from .sandbox import (
    MIB,
    Limits,
    container_command,
    decode_state,
    remove_container,
    validate_argv,
)
from .verifier import Fixture

SESSION_IMAGE = "rl-session:verifiers-0.4.1"


@dataclass(frozen=True)
class Checkpoint:
    episode: str
    generation: int
    state_sha256: str


class SessionExpired(RuntimeError):
    """The whole episode reached its configured wall-clock lifetime."""


def stderr_tail(stream):
    stream.seek(0, 2)
    stream.seek(max(0, stream.tell() - 2048))
    return stream.read().decode(errors="replace").strip()


class SandboxSession:
    def __init__(self, name, proc, stderr, limits, emit):
        self.name = name
        self.proc = proc
        self.stderr = stderr
        self.limits = limits
        self.emit = emit
        self.cold_start_seconds = None
        self._busy = False
        self._terminal = False
        self._checkpoint = None

    async def _exchange(self, request):
        if self._terminal:
            raise RuntimeError("sandbox session has ended")
        if self._busy:
            raise RuntimeError(
                "finish the current sandbox operation before starting another"
            )
        self._busy = True
        try:
            async with asyncio.timeout(self.limits.wall_seconds + 35):
                # The lifetime watchdog may already have sent its terminal
                # receipt and closed stdin while the policy was idle.
                with suppress(BrokenPipeError, ConnectionResetError):
                    self.proc.stdin.write(json.dumps(request).encode() + b"\n")
                    await self.proc.stdin.drain()
                reply = await self.proc.stdout.readline()
                if not reply:
                    detail = stderr_tail(self.stderr)
                    raise RuntimeError(f"sandbox closed before replying: {detail}")
                result = json.loads(reply)
                if result.get("session_expired"):
                    raise SessionExpired("sandbox session lifetime exceeded")
                return result
        except SessionExpired:
            self._terminal = True
            self.emit("session_expired")
            raise
        except BaseException as exc:
            # A lost response makes the following wire operation ambiguous.
            self._terminal = True
            self.emit(
                "operation_cancelled"
                if isinstance(exc, asyncio.CancelledError)
                else "infra_error",
                detail=str(exc),
            )
            raise
        finally:
            self._busy = False

    async def step(self, argv, *, tool="exec"):
        validate_argv(argv)
        if self._busy or self._terminal:
            raise RuntimeError("sandbox is busy or has ended")
        self.emit("tool_call", tool=tool, argv=list(argv))
        result = await self._exchange({"op": "step", "argv": list(argv)})
        self.emit("tool_result", tool=tool, **result)
        if result["timed_out"] or result.get("limit"):
            self._terminal = True
        return result

    async def state(self):
        """Capture final-state input for a trusted host verifier."""
        reply = await self._exchange({"op": "state"})
        return decode_state(reply["entries"])

    async def snapshot(self):
        reply = await self._exchange({"op": "snapshot"})
        checkpoint = Checkpoint(self.name, reply["generation"], reply["state_sha256"])
        self._checkpoint = checkpoint
        self.emit("snapshot", **reply)
        return checkpoint

    async def restore(self, checkpoint):
        if self._checkpoint is None or self._checkpoint != checkpoint:
            raise ValueError("restore requires this session's current checkpoint")
        reply = await self._exchange(
            {"op": "restore", "generation": checkpoint.generation}
        )
        if reply["state_sha256"] != checkpoint.state_sha256:
            self._terminal = True
            self.emit(
                "infra_error",
                detail="checkpoint digest mismatch",
                expected=checkpoint.state_sha256,
                observed=reply["state_sha256"],
            )
            raise RuntimeError("restored workspace digest differs from its checkpoint")
        self.emit("restore", generation=checkpoint.generation, **reply)


async def close_container(proc, name, emit):
    try:
        if proc is not None:
            proc.stdin.close()
            try:
                async with asyncio.timeout(2):
                    await proc.wait()
            except TimeoutError:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
    finally:
        try:
            await asyncio.to_thread(remove_container, name)
        except Exception as exc:
            emit("cleanup_error", detail=str(exc))
            raise
        emit("sandbox_closed")


@asynccontextmanager
async def sandbox_session(
    fixture: Fixture,
    *,
    trace_dir: Path,
    limits=Limits(),
    image=SESSION_IMAGE,
    lifetime_seconds=300,
):
    """Open a bounded multi-turn episode. One tool process runs at a time."""
    if type(lifetime_seconds) is not int or not 0 < lifetime_seconds <= 2**31 - 1:
        raise ValueError("lifetime_seconds must be a positive signed 32-bit integer")
    rollout = uuid.uuid4().hex
    name = f"rl-{rollout}-0"
    trace_dir.mkdir(parents=True, exist_ok=True)
    with (
        (trace_dir / f"{name}.jsonl").open("x", encoding="utf-8") as log,
        TemporaryFile() as stderr,
    ):

        def emit(event, **fields):
            row = dict(
                v=1,
                rollout=rollout,
                attempt=0,
                fixture=fixture.id,
                time_ns=time.time_ns(),
                event=event,
                **fields,
            )
            log.write(json.dumps(row, allow_nan=False) + "\n")
            log.flush()

        emit(
            "rollout_started",
            image=image,
            limits=vars(limits),
            lifetime_seconds=lifetime_seconds,
            fixture_metadata=fixture.metadata,
        )
        cmd = container_command(name, image, limits, session=True)
        started = time.monotonic()
        proc = None
        session = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr,
                limit=max(
                    2 * limits.disk_mib * MIB + 96 * MIB, 2 * limits.output_bytes + MIB
                ),
            )
            async with asyncio.timeout(60):
                if await proc.stdout.readexactly(1) != b"R":
                    raise RuntimeError("invalid supervisor startup marker")
            session = SandboxSession(name, proc, stderr, limits, emit)
            session.cold_start_seconds = time.monotonic() - started
            ready = await session._exchange(
                dict(
                    files={
                        path: base64.b64encode(data).decode()
                        for path, data in fixture.files.items()
                    },
                    wall_seconds=limits.wall_seconds,
                    disk_bytes=limits.disk_mib * MIB,
                    output_bytes=limits.output_bytes,
                    lifetime_seconds=lifetime_seconds,
                )
            )
            if ready != {"ready": True}:
                raise RuntimeError("supervisor did not initialize the episode")
            emit("sandbox_ready", cold_start_seconds=session.cold_start_seconds)
            yield session
        except Exception as exc:
            if session is None:
                emit(
                    "infra_error",
                    detail=f"session startup failed: {exc} {stderr_tail(stderr)}",
                )
            raise
        finally:
            if session is not None:
                session._terminal = True
            cleanup = asyncio.create_task(close_container(proc, name, emit))
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await cleanup
                raise
