"""Host-only extension point. Task authors own the reference and the decision."""

from dataclasses import dataclass, field
from enum import Enum


class Outcome(str, Enum):
    SOLVED = "solved"
    FAILED = "agent_failed"
    INFRA = "infra_error"
    VERIFIER = "verifier_error"


@dataclass(frozen=True)
class Fixture:
    id: str
    files: dict[str, bytes]
    metadata: dict = field(default_factory=dict)


@dataclass
class EndState:
    files: dict[str, bytes] = field(default_factory=dict)
    modes: dict[str, int] = field(default_factory=dict)
    links: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Verdict:
    solved: bool
    reward: float
    diagnostics: dict = field(default_factory=dict)


def verify(fixture: Fixture, state: EndState) -> Verdict:
    """Compute the reference privately on the host and inspect the final state."""
    raise NotImplementedError
