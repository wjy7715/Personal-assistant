"""Structured boundary shared by all local specialist workers."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class SpecialistRequest:
    """A self-contained request; specialists must not fetch omitted context."""

    goal: str
    text: str
    context: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SpecialistResult:
    """Structured, auditable output from one narrow specialist responsibility."""

    specialist: str
    title: str
    summary: str
    sections: dict[str, list[str]]
    warnings: tuple[str, ...] = ()
    mode: str = "read_only"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
