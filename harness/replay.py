"""Build a native one-turn Prime trace from a recorded submission."""

import verifiers.v1 as vf
from verifiers.v1.graph import MessageNode
from verifiers.v1.types import AssistantMessage, UserMessage


def scripted_trace(task, submission):
    return vf.Trace(
        task=vf.TraceTask(
            type=type(task).__name__, data=task.data, key=task.key, hash=task.hash
        ),
        agent=vf.AgentInfo(config=vf.AgentConfig()),
        nodes=[
            MessageNode(
                parent=None,
                message=UserMessage(content=task.data.prompt),
                sampled=False,
            ),
            MessageNode(
                parent=0, message=AssistantMessage(content=submission), sampled=True
            ),
        ],
    )
