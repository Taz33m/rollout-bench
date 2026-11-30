"""Domain-specific public log reader for the interactive practice task."""

import verifiers.v1 as vf

from harness.prime_tools import WorkspaceTools
from .task import fixtures


READ_EVENTS = """import json, sys
stage = sys.argv[1]
with open('events.jsonl', encoding='utf-8') as events:
    for line in events:
        if not stage or json.loads(line)['stage'] == stage:
            print(line, end='')
"""


class TriageTools(WorkspaceTools):
    def public_fixture(self, task_data):
        return fixtures(task_data.seed)[0]

    @vf.tool
    async def read_events(self, stage: str = "") -> dict:
        """Read raw JSONL records in delivery order, optionally restricted to one stage."""
        return await self.run_in_workspace(
            "read_events", ["python", "-I", "-c", READ_EVENTS, stage]
        )


if __name__ == "__main__":
    TriageTools.run()
