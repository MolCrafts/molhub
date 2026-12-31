"""Declarative graph and atom targets in a manifest."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from molhub.manifest_fields import _Fields


@dataclass(frozen=True)
class TargetDeclaration:
    """Which targets an artifact carries, and at which level.

    Declarative metadata for display and for downstream consumers to act on.
    Nothing in this chain parses bytes according to it.
    """

    graph_level: tuple[str, ...] = field(default_factory=tuple)
    atom_level: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_mapping(
        cls, data: Mapping[str, Any], *, where: str = "manifest"
    ) -> "TargetDeclaration":
        """Read the optional target lists from a declared targets object."""
        fields = _Fields(data, {"graph_level", "atom_level"}, f"{where} targets")
        return cls(
            graph_level=tuple(fields.strings("graph_level")),
            atom_level=tuple(fields.strings("atom_level")),
        )
