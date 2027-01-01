"""Ordered changes between two pinned registry entries."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal

from molhub.manifest import InvalidManifest


class FamilyMismatch(ValueError):
    """Both pins exist but name different families."""

    code = "family_mismatch"


@dataclass(frozen=True)
class MetadataChange:
    """One field or whole role, with missing evidence represented by None."""

    path: list[str]
    operation: Literal["added", "removed", "changed"]
    before: object
    after: object


@dataclass(frozen=True)
class VersionComparison:
    """Declared differences in left-to-right order, without inspecting files."""

    left: str
    right: str
    changes: list[MetadataChange]

    @classmethod
    def between(cls, left: dict[str, Any], right: dict[str, Any]) -> VersionComparison:
        """Compare two canonical aggregate entries from the same family."""
        a, b = left["coordinate"], right["coordinate"]
        if a.partition("@")[0] != b.partition("@")[0]:
            raise FamilyMismatch(f"{a} and {b} belong to different families.")
        changes = []

        def record(path: list[str], before: object, after: object) -> None:
            if isinstance(before, dict) and isinstance(after, dict):
                for key in sorted(before.keys() | after.keys()):
                    record([*path, key], before.get(key), after.get(key))
                return
            # JSON booleans are distinct from the numbers 0 and 1 in parameter maps.
            if before != after or isinstance(before, bool) != isinstance(after, bool):
                changes.append(
                    MetadataChange(
                        path,
                        "added" if before is None else "removed" if after is None else "changed",
                        deepcopy(before),
                        deepcopy(after),
                    )
                )

        for key in ("title", "description", "license", "doi"):
            before, after = left[key], right[key]
            if key in ("description", "license"):
                before, after = before or None, after or None
            record([key], before, after)
        for scope in ("graph_level", "atom_level"):
            record(["targets", scope], left["targets"][scope], right["targets"][scope])
        old = cls._by_role(left)
        new = cls._by_role(right)
        for role in sorted(old.keys() | new.keys()):
            if role not in old or role not in new:
                record(["artifacts", role], old.get(role), new.get(role))
                continue
            for key in ("filename", "format", "media_type", "size", "locators", "digest"):
                record(["artifacts", role, key], old[role][key], new[role][key])
        record(["profile"], left.get("profile"), right.get("profile"))
        return cls(a, b, changes)

    @staticmethod
    def _by_role(entry: dict[str, Any]) -> dict[str, dict[str, Any]]:
        roles = {}
        for item in entry["artifacts"]:
            role = item["role"]
            if role in roles:
                raise InvalidManifest(f"{entry['coordinate']} declares role {role!r} twice.")
            roles[role] = item
        return roles
