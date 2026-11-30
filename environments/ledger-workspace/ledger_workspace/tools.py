"""Prime tools for one persistent ledger workspace."""

from typing import Literal

import verifiers.v1 as vf

from harness.prime_tools import WorkspaceTools
from harness.session import SessionExpired
from .distribution import task_inputs
from .task import MAX_PROGRAM_BYTES, PROGRAM, digest

READ_LEDGER = """import csv, itertools, json, sys
with open(sys.argv[1], encoding='utf-8', newline='') as stream:
    rows = csv.DictReader(stream)
    start, count = map(int, sys.argv[2:])
    print(json.dumps(list(itertools.islice(rows, start, start + count)), ensure_ascii=False))
"""


class LedgerTools(WorkspaceTools):
    saved = None

    def public_fixture(self, task_data):
        return task_inputs(task_data)[0]

    @vf.tool
    async def read_ledger(
        self, ledger: Literal["source", "posted"], offset: int = 0, count: int = 20
    ) -> dict:
        """Read up to 100 parsed CSV postings, starting at a zero-based row offset."""
        if not (0 <= offset <= 1_000_000 and 1 <= count <= 100):
            self.session.emit(
                "tool_call", tool="read_ledger", offset=offset, count=count
            )
            result = {"error": "use offset 0..1000000 and count 1..100"}
            self.session.emit("tool_result", tool="read_ledger", **result)
            return result
        return await self.run_in_workspace(
            "read_ledger",
            [
                "python",
                "-I",
                "-S",
                "-c",
                READ_LEDGER,
                ledger + ".csv",
                str(offset),
                str(count),
            ],
        )

    async def workspace_action(self, name, action):
        self.session.emit("tool_call", tool=name)
        if self.state.workspace_failure:
            result = {"failure": self.state.workspace_failure}
        else:
            try:
                result = await action()
            except SessionExpired:
                self.state.workspace_failure = "agent_failed"
                result = {"failure": "agent_failed"}
            except (OSError, RuntimeError, ValueError) as exc:
                self.state.workspace_failure = "infra_error"
                result = {"failure": "infra_error", "detail": str(exc)}
        self.session.emit("tool_result", tool=name, **result)
        return result

    @vf.tool
    async def save_checkpoint(self) -> dict:
        """Save the current work directory at this tool boundary. Replaces the prior checkpoint."""

        async def save():
            self.saved = await self.session.snapshot()
            return {"state_sha256": self.saved.state_sha256}

        return await self.workspace_action("save_checkpoint", save)

    @vf.tool
    async def restore_checkpoint(self) -> dict:
        """Restore files to the latest saved checkpoint and clear the previous submission."""

        async def restore():
            if self.saved is None:
                return {"error": "save a checkpoint first"}
            await self.session.restore(self.saved)
            self.state.artifacts.pop(PROGRAM, None)
            return {"state_sha256": self.saved.state_sha256}

        return await self.workspace_action("restore_checkpoint", restore)

    @vf.tool
    async def submit_program(self) -> dict:
        """Submit the current regular reconcile.py file for replay on fresh ledgers."""

        async def submit():
            state = await self.session.state()
            raw = state.files.get(PROGRAM)
            if raw is None or len(raw) > MAX_PROGRAM_BYTES:
                return {
                    "error": "expected a regular reconcile.py file of at most 48 KiB"
                }
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"error": "reconcile.py must contain UTF-8 text"}
            self.state.artifacts[PROGRAM] = raw
            return {"submitted_sha256": digest(raw)}

        return await self.workspace_action("submit_program", submit)


if __name__ == "__main__":
    LedgerTools.run()
