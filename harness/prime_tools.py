"""Per-rollout Prime tools backed by one offline Docker workspace."""

import asyncio
import base64
from functools import wraps
from pathlib import Path
import signal
from typing import Literal

import verifiers.v1 as vf

from .session import SessionExpired, sandbox_session
from .verifier import Fixture


class WorkspaceState(vf.State):
    workspace_attempt: str | None = None
    workspace_failure: Literal["agent_failed", "infra_error"] | None = None


class WorkspaceConfig(vf.ToolsetConfig):
    trace_dir: Path


WRITE_TEXT = """from pathlib import Path
import sys
path = Path(sys.argv[1])
if path.is_absolute() or not path.resolve().is_relative_to(Path.cwd()):
    sys.exit('supply a path inside the workspace')
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(sys.argv[2], encoding='utf-8')
"""

LIST_WHEELS = """from pathlib import Path
import sys
prefix = sys.argv[1].casefold().replace('-', '_')
for wheel in sorted(Path('/opt/wheels').glob('*.whl')):
    if wheel.name.casefold().startswith(prefix):
        print(wheel.name)
"""


class WorkspaceTools(vf.Toolset[WorkspaceConfig, WorkspaceState]):
    TOOL_PREFIX = None

    @classmethod
    def run(cls):
        # Uvicorn replays SIGTERM after its server stops. Let Prime unwind the
        # outer async exit stack and finish Docker teardown on that signal.
        def terminate(signum, frame):
            raise SystemExit(0)

        previous = signal.signal(signal.SIGTERM, terminate)
        try:
            super().run()
        finally:
            signal.signal(signal.SIGTERM, previous)

    def public_fixture(self, task_data) -> Fixture:
        """The domain adapter supplies the public inputs for this rollout."""
        raise NotImplementedError

    async def setup_task(self, task_data):
        self._call_lock = asyncio.Lock()
        self.session = await self._exit_stack.enter_async_context(
            sandbox_session(
                self.public_fixture(task_data), trace_dir=self.config.trace_dir
            )
        )

        # Link even an episode whose policy answers without using any tools.
        async def record_attempt():
            self.state.workspace_attempt = self.session.name

        await super()._with_state(record_attempt)()

    def _with_state(self, fn):
        # Prime 0.4.1 pulls and replaces an entire State with each MCP call.
        # Serialize the pull, tool execution and push together for one workspace.
        parent = super()._with_state(fn)

        @wraps(parent)
        async def serial(*args, **kwargs):
            async with self._call_lock:
                return await parent(*args, **kwargs)

        return serial

    async def run_in_workspace(self, tool, argv):
        # All supported guest architectures can pass a 64 KiB UTF-8 string
        # through execve. Invalid model input is a recoverable tool error.
        try:
            invalid = any(
                "\0" in arg or len(arg.encode("utf-8")) > 65536 for arg in argv
            )
        except UnicodeEncodeError:
            invalid = True
        if self.state.workspace_failure or invalid:
            self.session.emit("tool_call", tool=tool)
            result = dict(
                exit_code=None,
                output="workspace session ended",
                truncated=False,
                failure=self.state.workspace_failure,
            )
            if not self.state.workspace_failure:
                result.update(
                    exit_code=2,
                    output="tool arguments must be NUL-free UTF-8 of at most 65536 bytes each",
                )
            self.session.emit("tool_result", tool=tool, skipped=True, **result)
            return result
        try:
            report = await self.session.step(argv, tool=tool)
        except SessionExpired:
            self.state.workspace_failure = "agent_failed"
        except (OSError, RuntimeError, ValueError) as exc:
            self.state.workspace_failure = "infra_error"
            self.session.emit(
                "tool_result", tool=tool, failure="infra_error", detail=str(exc)
            )
            return {"failure": "infra_error"}
        else:
            if report["timed_out"] or report.get("limit"):
                self.state.workspace_failure = "agent_failed"
            output = base64.b64decode(report["output_b64"], validate=True)
            return dict(
                exit_code=report["exit_code"],
                output=output.decode("utf-8", errors="replace"),
                truncated=len(output) < report["output_bytes"],
                failure=self.state.workspace_failure,
            )
        self.session.emit(
            "tool_result", tool=tool, failure=self.state.workspace_failure
        )
        return {"failure": self.state.workspace_failure}

    @vf.tool
    async def shell(self, command: str) -> dict:
        """Run a POSIX shell command in the shared offline work directory."""
        return await self.run_in_workspace("shell", ["sh", "-c", command])

    @vf.tool
    async def write_file(self, path: str, text: str) -> dict:
        """Write UTF-8 text at a workspace-relative path. Creates missing parent directories."""
        return await self.run_in_workspace(
            "write_file", ["python", "-I", "-c", WRITE_TEXT, path, text]
        )

    @vf.tool
    async def list_packages(self, prefix: str = "") -> dict:
        """List wheel filenames in the offline package index with an optional name prefix."""
        return await self.run_in_workspace(
            "list_packages", ["python", "-I", "-c", LIST_WHEELS, prefix]
        )

    @vf.tool
    async def emit_event(self, message: str) -> dict:
        """Attach a progress note to the rollout trace."""
        result = await self.run_in_workspace("emit_event", ["printf", "%s", message])
        if result.get("exit_code") == 0 and not result["failure"]:
            self.session.emit(
                "policy_event", message=result["output"], truncated=result["truncated"]
            )
        return result
