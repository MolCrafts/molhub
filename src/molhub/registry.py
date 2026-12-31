"""Registry — the registry of manifests a client resolves coordinates against.

The built-in catalog is Python: each dataset module declares a ``MANIFEST``
and :meth:`Registry.builtin` collects them. A fresh install therefore
resolves the built-in datasets with no config file and no network.

``$MOLHUB_REGISTRY`` still names an optional directory of extra YAML
manifests (tests and a local overlay). The project itself ships none.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import replace
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator

from molhub.comparison import VersionComparison
from molhub.coordinate import Coordinate, InvalidCoordinate
from molhub.family import ArtifactFamily, UnknownArtifact
from molhub.manifest import InvalidManifest, Manifest
from molhub.snapshot_errors import SnapshotError
from molhub.sources.errors import InvalidLocator

__all__ = ["RegistrySource", "Registry", "UnknownArtifact"]

JSON_LIMIT = 32 * 1024 * 1024
ENV_VAR = "MOLHUB_REGISTRY"


class _DuplicateCoordinate(SnapshotError, InvalidManifest):
    """A duplicate authored pin violates both manifest and snapshot admission."""


class RegistrySource:
    """A directory of manifests laid out as ``<kind>/<namespace>/<name>/<version>.yaml``.

    Args:
        root: Directory to read from.
    """

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).expanduser()

    @classmethod
    def resolve(cls, root: str | Path | None = None) -> "RegistrySource":
        """Pick a YAML overlay: explicit path, then ``$MOLHUB_REGISTRY``.

        There is no bundled YAML directory. The package catalog is
        :meth:`Registry.builtin`.
        """
        if root is not None:
            return cls(root)
        if configured := os.environ.get(ENV_VAR):
            return cls(configured)
        raise FileNotFoundError(
            f"{ENV_VAR} is unset. The package catalog is Registry.builtin(); "
            "a directory path is only needed for a local YAML overlay."
        )

    @property
    def root(self) -> Path:
        """The directory this source reads."""
        return self._root

    def path_for(self, coordinate: Coordinate) -> Path:
        """Where *coordinate*'s manifest would live, whether or not it exists."""
        return self._root / coordinate.relative_path()

    def manifest_paths(self) -> Iterator[Path]:
        """Yield every manifest file in the source, in sorted order."""
        if not self._root.is_dir():
            return
        yield from sorted(self._root.rglob("*.yaml"))

    def __repr__(self) -> str:
        return f"RegistrySource({str(self._root)!r})"


class Registry:
    """Every manifest a source offers, loaded and queryable.

    Args:
        manifests: The manifests to serve, keyed by canonical coordinate.
    """

    def __init__(self, manifests: dict[str, Manifest] | None = None) -> None:
        self._published: dict[str, dict[str, Any]] = {}
        self._by_coordinate: dict[str, Manifest] = dict(manifests or {})

    @classmethod
    def builtin(cls) -> "Registry":
        """The package catalog: every ``MANIFEST`` declared in Python."""
        from molhub.catalog import builtin_manifests

        index = {}
        for manifest in builtin_manifests():
            pin = manifest.coordinate.canonical
            if pin in index:
                raise InvalidManifest(f"Registry contains {pin} twice.")
            index[pin] = manifest
        return cls(
            {
                manifest.coordinate.canonical: replace(
                    manifest, artifacts=dict(sorted(manifest.artifacts.items()))
                )
                for manifest in index.values()
            }
        )

    def snapshot(self) -> dict[str, object]:
        """Canonical entries-only aggregate for all clients.

        Preserve published evidence or project authored manifests through
        :meth:`Manifest.to_entry`.
        """
        return {
            "entries": [self.evidence(m.coordinate.canonical) for m in self.search()],
        }

    @staticmethod
    @cache
    def schema() -> Validator:
        """The shipped aggregate contract, also used for the status identifier."""
        path = Path(__file__).with_name("schema") / "registry.schema.yaml"
        return Draft202012Validator(yaml.safe_load(path.read_text(encoding="utf-8")))

    @classmethod
    def schema_id(cls) -> str:
        """Informational identifier for the shipped aggregate schema."""
        schema = cls.schema().schema
        assert isinstance(schema, dict)
        return schema["$id"]

    @classmethod
    def _check_unicode(cls, value: Any) -> None:
        """JSON escapes may contain unpaired surrogates even in valid UTF-8."""
        if isinstance(value, str):
            value.encode("utf-8")
        elif isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise UnicodeError("Expected a string key")
                key.encode("utf-8")
                cls._check_unicode(item)
        elif isinstance(value, list):
            for item in value:
                cls._check_unicode(item)

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> Registry:
        """Validate an entries-only aggregate, reporting profile errors as invalid_profile."""
        error = next(iter(cls.schema().iter_errors(document)), None)
        if error is not None:
            # The discriminator's oneOf reports the entry. Its child errors
            # carry the instance paths of the fields that failed validation.
            pending = [error]
            while pending:
                failure = pending.pop()
                path = failure.absolute_path
                if len(path) >= 3 and path[0] == "entries" and path[2] == "profile":
                    raise SnapshotError(
                        "invalid_profile", f"{failure.json_path}: {failure.message}"
                    )
                pending.extend(reversed(failure.context))
            raise SnapshotError("invalid_registry", "Expected spec/registry.schema.yaml")
        manifests = {}
        previous = ""
        for entry in document["entries"]:
            for field, value in entry.items():
                try:
                    cls._check_unicode(value)
                except UnicodeError as exc:
                    code = "invalid_profile" if field == "profile" else "invalid_registry"
                    raise SnapshotError(code, "Expected Unicode scalar values") from exc
            key = entry["coordinate"]
            if key in manifests:
                raise SnapshotError("duplicate_coordinate", key)
            roles = [a["role"] for a in entry["artifacts"]]
            if len(set(roles)) != len(roles):
                raise SnapshotError("duplicate_role", key)
            if any(a > b for a, b in pairwise(roles)) or any(
                not re.fullmatch(r"[A-Za-z0-9._@\u00a0-\ud7ff\ue000-\U0010ffff-]+", role)
                or role in {".", "..", "__proto__"}
                for role in roles
            ):
                raise SnapshotError("invalid_registry", "Unsafe or unordered role")
            # Python regex $ also matches before a final LF. The JSON Schema
            # patterns use ECMAScript anchors and dot excludes all line terminators.
            if re.search(r"[\r\n\u2028\u2029]", entry["doi"] or ""):
                raise SnapshotError("invalid_registry", "Invalid DOI")
            try:
                manifest = Manifest.from_mapping(entry)
            except (InvalidLocator, ValueError, OverflowError) as exc:
                if isinstance(exc, InvalidManifest) and exc.code == "invalid_profile":
                    raise SnapshotError(exc.code, str(exc)) from exc
                raise SnapshotError("invalid_registry") from exc
            if key <= previous or key != manifest.coordinate.canonical or "\n" in key:
                raise SnapshotError("invalid_registry", "Inconsistent or unordered coordinate")
            manifests[key] = manifest
            previous = key
        registry = cls(manifests)
        registry._published = {e["coordinate"]: deepcopy(e) for e in document["entries"]}
        return registry

    def evidence(self, pin: str) -> dict[str, Any] | None:
        """Return detached aggregate evidence, preserving empty and null fields."""
        if pin in self._published:
            return deepcopy(self._published[pin])
        manifest = self._by_coordinate.get(pin)
        return manifest.to_entry() if manifest else None

    @staticmethod
    def decode(raw: bytes) -> Any:
        """Decode UTF-8 JSON without losing duplicate fields."""

        def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            fields = dict(pairs)
            if len(fields) != len(pairs):
                raise ValueError("Duplicate JSON key")
            return fields

        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)

    @classmethod
    def from_bytes(cls, raw: bytes, *, official: bool = False) -> Registry:
        """Read bounded UTF-8 JSON. Official snapshots must contain entries."""
        if len(raw) > JSON_LIMIT:
            raise SnapshotError("registry_too_large")

        try:
            registry = cls.from_document(cls.decode(raw))
        except (ValueError, RecursionError) as exc:
            raise SnapshotError("invalid_registry") from exc
        if official and not registry:
            raise SnapshotError("empty_registry")
        return registry

    @classmethod
    def load(
        cls, source: Registry | RegistrySource | dict[str, Any] | str | Path | None = None
    ) -> Registry:
        """Read an aggregate, YAML overlay, or the default selected registry."""
        if isinstance(source, Registry):
            return source
        if isinstance(source, dict):
            return cls.from_document(source)
        if source is None or (isinstance(source, str) and "://" in source):
            from molhub.config import config
            from molhub.snapshots import Snapshots

            return Snapshots(Path(config.home_dir), source).registry
        if not isinstance(source, RegistrySource):
            path = Path(source).expanduser()
            if path.is_file() or (path.suffix.lower() == ".json" and not path.is_dir()):
                try:
                    with path.open("rb") as stream:
                        return cls.from_bytes(stream.read(JSON_LIMIT + 1))
                except OSError as exc:
                    raise SnapshotError("registry_source_missing", str(path)) from exc
            source = RegistrySource.resolve(source)
        manifests = {}
        paths = {}
        for path in source.manifest_paths():
            manifest = Manifest.from_path(path)
            key = manifest.coordinate.canonical
            if key in paths:
                raise _DuplicateCoordinate(
                    "duplicate_coordinate",
                    f"Registry contains {key} twice in {paths[key]} and {path}",
                )
            paths[key] = path
            manifests[key] = manifest
        return cls(manifests)

    def get(self, coordinate: Coordinate | str) -> Manifest:
        """Return the manifest for *coordinate*.

        Raises:
            UnknownArtifact: If the registry has no such coordinate. The message
                suggests other versions of the same artifact when they exist,
                since a stale version pin is the likeliest cause.
        """
        coord = Coordinate.coerce(coordinate)
        try:
            return self._by_coordinate[coord.canonical]
        except KeyError:
            raise UnknownArtifact(self._not_found_message(coord)) from None

    def families(self) -> list[ArtifactFamily]:
        """List every family in code-point order without changing search order."""
        groups: dict[str, list[str]] = {}
        for manifest in self._by_coordinate.values():
            pin = manifest.coordinate
            groups.setdefault(pin.unversioned, []).append(pin.version)
        return [ArtifactFamily.from_labels(key, groups[key]) for key in sorted(groups)]

    def family(self, unversioned: str, head: str | None = None) -> ArtifactFamily | None:
        """Look up a full family ID, returning None if absent. A head must exist."""
        # Validate with the coordinate grammar, but reject shorthand expansion.
        if (
            not isinstance(unversioned, str)
            or Coordinate.parse(f"{unversioned}@0").unversioned != unversioned
        ):
            raise InvalidCoordinate("Expected kind:namespace/name.")
        labels = [
            m.coordinate.version
            for m in self._by_coordinate.values()
            if m.coordinate.unversioned == unversioned
        ]
        if not labels and head is None:
            return None
        return ArtifactFamily.from_labels(unversioned, labels, head)

    def versions(self, unversioned: str) -> tuple[str, ...]:
        """List opaque then numeric labels in family order, or () if absent."""
        family = self.family(unversioned)
        return tuple(v.label for v in family.versions) if family else ()

    def compare(self, left: Coordinate | str, right: Coordinate | str) -> VersionComparison:
        """Compare the declared metadata of two pins without fetching files."""
        return VersionComparison.between(self.get(left).to_entry(), self.get(right).to_entry())

    def _not_found_message(self, coord: Coordinate) -> str:
        siblings = self.versions(coord.unversioned)
        if siblings:
            return (
                f"{coord.canonical} is not in the registry, but these versions are: "
                f"{', '.join(siblings)}."
            )
        return f"{coord.canonical} is not in the registry ({len(self)} artifacts loaded)."

    def search(
        self,
        *,
        kind: str | None = None,
        query: str | None = None,
        namespace: str | None = None,
        license: str | None = None,
        source: str | None = None,
        format: str | None = None,
        inspectable: str | None = None,
        target: str | None = None,
        scope: str | None = None,
        versions: str = "all",
    ) -> list[Manifest]:
        """Search pins in coordinate order. Head selection precedes filtering.

        Args:
            kind: Exact artifact kind.
            query: Case-insensitive substring over core metadata and profile strings.
            namespace: Exact namespace.
            license: Exact license label.
            source: Locator scheme on a matching role.
            format: Declared byte format on the same role.
            inspectable: Role state (direct, derived or unsupported).
            target: Exact target name.
            scope: Restrict target to graph or atom.
            versions: All pins ("all") or only family heads ("head").
        """
        if versions not in ("all", "head"):
            raise ValueError("versions must be all or head")
        if scope is not None and (scope not in ("graph", "atom") or target is None):
            raise ValueError("scope requires a target and must be graph or atom")
        if inspectable not in (None, "direct", "derived", "unsupported"):
            raise ValueError("inspectable must be direct, derived or unsupported")
        heads = {group.head_coordinate for group in self.families()} if versions == "head" else None
        found = []
        for manifest in self._by_coordinate.values():
            pin = manifest.coordinate
            if heads is not None and pin.canonical not in heads:
                continue
            if kind is not None and pin.kind != kind:
                continue
            if namespace is not None and pin.namespace != namespace:
                continue
            if license is not None and manifest.license != license:
                continue
            if query is not None and not manifest.matches(query):
                continue
            if target is not None and not (
                (scope != "atom" and target in manifest.targets.graph_level)
                or (scope != "graph" and target in manifest.targets.atom_level)
            ):
                continue
            if any(value is not None for value in (source, format, inspectable)) and not any(
                (format is None or role.format == format)
                and (source is None or any(loc.scheme == source for loc in role.locators))
                and (inspectable is None or role.inspectability() == inspectable)
                for role in manifest.artifacts.values()
            ):
                continue
            found.append(manifest)
        return sorted(found, key=lambda manifest: manifest.coordinate.canonical)

    def __len__(self) -> int:
        return len(self._by_coordinate)

    def __iter__(self) -> Iterator[Manifest]:
        return iter(self.search())

    def __contains__(self, coordinate: Coordinate | str) -> bool:
        try:
            return Coordinate.coerce(coordinate).canonical in self._by_coordinate
        except ValueError:
            return False
