"""Navigation metadata derived from the pins of a single artifact."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

_NUMERIC = re.compile(r"v?[0-9]+(?:\.[0-9]+)*")


class UnknownArtifact(KeyError):
    """No manifest in the registry matches the requested coordinate."""

    code = "unknown_artifact"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self._message = message

    def __str__(self) -> str:
        return self._message


@dataclass(frozen=True)
class FamilyVersion:
    """A pinned version and whether a strictly greater numeric version exists."""

    label: str
    coordinate: str
    superseded: bool


@dataclass(frozen=True)
class ArtifactFamily:
    """A navigation head and the complete ordered list of pins."""

    family: str
    head: str
    head_coordinate: str
    basis: Literal["numeric", "fallback", "override"]
    versions: list[FamilyVersion]

    @staticmethod
    def _components(label: str) -> tuple[tuple[int, str], ...]:
        if not _NUMERIC.fullmatch(label):
            return ()
        digits = (part.lstrip("0") or "0" for part in label.removeprefix("v").split("."))
        return tuple((len(part), part) for part in digits)

    @classmethod
    def from_labels(cls, family: str, labels: list[str], head: str | None = None) -> ArtifactFamily:
        """Project registry labels, rejecting an absent family or override."""
        if not labels or (head is not None and head not in labels):
            raise UnknownArtifact(f"{family}@{head or ''} is not registered.")
        ordered = sorted((cls._components(label), label) for label in labels)
        maximum, last = ordered[-1]
        selected = last if head is None else head
        return cls(
            family,
            selected,
            f"{family}@{selected}",
            "override" if head is not None else "numeric" if maximum else "fallback",
            [
                FamilyVersion(label, f"{family}@{label}", bool(key) and key < maximum)
                for key, label in ordered
            ],
        )
