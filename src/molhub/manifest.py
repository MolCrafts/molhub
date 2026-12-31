"""Manifest — the record that says where an artifact's bytes actually are.

A manifest is data, not code. Adding a dataset to molhub is a YAML file in the
registry, not a Python module and not a release. That is the whole reason this
layer exists.

Parsing is typed and strict rather than schema-driven at runtime: the shipped
``schema/manifest.schema.yaml`` is the language-neutral contract for the registry
CI and for non-Python clients, while this module produces precise, actionable
errors. Aggregate registry input is separately schema-validated.

A manifest names **one version** of an artifact, and the thing that makes that
precise is the **locator**, which must pin a version upstream understands:
a Zenodo record id, a Figshare article *plus* its version number, a HuggingFace
commit. Persistent identifiers do this job already — that is what they are for
— so a manifest records the ``doi`` and pins the locator, and does not need to
invent an identity of its own.

Getting this wrong is quiet. ``figshare://1057646`` resolves to whatever is
current, so a manifest written against v2 starts serving v3 the day upstream
publishes one, with nothing to indicate it.

``digest`` is optional and secondary: whatever the platform publishes for the
file, copied verbatim (Figshare and Zenodo publish md5, HuggingFace a sha256
LFS OID). It catches a platform breaking its own immutability promise. molhub
never invents one — a number computed from its own download attests only to
that download, and requiring it would mean fetching an entire artifact just to
write a registry entry.

``size`` is optional in the same way, but **not both at once**: an artifact
must record a ``digest``, a ``size``, or both, or a completed transfer has
nothing whatsoever to be checked against. Requiring one of the two keeps
cataloguing cheap — a size comes from a HEAD request's content-length, which
hauls no bytes — while requiring a digest outright would not.

Corrupt and truncated transfers are caught by the transport contract in
:mod:`molhub.sources` (status check, temp file, atomic rename), which depends
on none of this.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from molhub.coordinate import Coordinate, InvalidCoordinate
from molhub.manifest_artifact import FORMAT_PATTERN as FORMAT_PATTERN
from molhub.manifest_artifact import MEDIA_TYPE_PATTERN as MEDIA_TYPE_PATTERN
from molhub.manifest_artifact import Artifact
from molhub.manifest_fields import InvalidManifest, _Fields
from molhub.manifest_targets import TargetDeclaration
from molhub.manifest_yaml import ManifestLoader
from molhub.profiles import DatasetProfile, ModelProfile, PluginProfile, Profile

__all__ = ["Artifact", "TargetDeclaration", "Manifest", "InvalidManifest"]


@dataclass(frozen=True)
class Manifest:
    """Everything the registry knows about one version of one artifact."""

    coordinate: Coordinate
    title: str
    artifacts: Mapping[str, Artifact]
    description: str = ""
    license: str | None = None
    doi: str | None = None
    """The persistent identifier for exactly this version, when upstream mints
    one. Zenodo gives a per-version DOI alongside a concept DOI for "latest";
    Figshare gives one per article. It is both the citation and the assurance
    that the pinned locator means what the manifest says."""
    targets: TargetDeclaration = field(default_factory=TargetDeclaration)
    profile: Profile | None = None

    def __post_init__(self) -> None:
        artifacts = dict(self.artifacts)
        for key, artifact in artifacts.items():
            if not isinstance(key, str) or key != artifact.role:
                raise InvalidManifest(
                    f"{self.coordinate} artifact key {key!r} disagrees with role {artifact.role!r}."
                )
        object.__setattr__(self, "artifacts", MappingProxyType(artifacts))
        if self.profile is None:
            return
        if not isinstance(self.profile, Profile) or self.profile.kind != self.coordinate.kind:
            raise InvalidManifest(
                f"{self.coordinate} profile.kind must match the artifact kind",
                code="invalid_profile",
            )
        if isinstance(self.profile, ModelProfile):
            for role in self.profile.checkpoint_roles:
                if role not in self.artifacts:
                    raise InvalidManifest(
                        f"{self.coordinate} profile.checkpoint_roles: unknown role {role!r}",
                        code="invalid_profile",
                    )

    def __reduce__(self):
        """Revalidate detached artifacts and checkpoint links in spawned workers."""
        return type(self), (
            self.coordinate,
            self.title,
            dict(self.artifacts),
            self.description,
            self.license,
            self.doi,
            self.targets,
            self.profile,
        )

    @staticmethod
    def authored_fields(entry: Mapping[str, Any]) -> dict[str, Any]:
        """Copy an aggregate entry to authored form, omitting absent optional evidence."""
        document = dict(entry)
        document.pop("coordinate", None)
        for key in ("description", "license", "doi"):
            if document.get(key) is None:
                document.pop(key, None)
        artifacts = entry.get("artifacts")
        if not isinstance(artifacts, list) or not all(isinstance(a, Mapping) for a in artifacts):
            raise InvalidManifest("Expected a list of registry artifacts.")
        document["artifacts"] = [
            {key: value for key, value in artifact.items() if value is not None}
            for artifact in artifacts
        ]
        return document

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], *, where: str = "manifest") -> "Manifest":
        """Read authored fields or an aggregate entry identified by its canonical coordinate.

        Raises:
            InvalidManifest: For missing required fields, unsupported keys or malformed values.
        """
        aggregate = isinstance(data, Mapping) and "coordinate" in data
        declared = data["coordinate"] if aggregate else None
        if aggregate:
            data = cls.authored_fields(data)
        fields = _Fields(
            data,
            {
                "kind",
                "namespace",
                "name",
                "version",
                "title",
                "description",
                "license",
                "doi",
                "artifacts",
                "targets",
                "profile",
            },
            where,
        )
        try:
            coordinate = Coordinate(
                kind=fields.text("kind"),
                namespace=fields.text("namespace"),
                name=fields.text("name"),
                version=fields.text("version"),
            )
            if "\n" in coordinate.canonical:
                raise InvalidCoordinate("Coordinate fields must be single-line strings.")
        except InvalidCoordinate as error:
            # Surface where the bad coordinate lives; the caller is loading a
            # file, not parsing a coordinate they typed.
            raise InvalidManifest(f"{where} has an invalid coordinate: {error}") from error
        scope = f"{where} {coordinate.canonical}"

        if aggregate and declared != coordinate.canonical:
            raise InvalidManifest(f"{scope} disagrees with the aggregate coordinate.")
        doi = fields.text("doi") if "doi" in data else None
        if doi is not None and not re.fullmatch(r"10[.][0-9]{4,}/[^\r\n\u2028\u2029]+", doi):
            raise InvalidManifest(f"{scope} has an invalid doi {doi!r}.")
        targets = TargetDeclaration.from_mapping(data.get("targets", {}), where=scope)
        raw_artifacts = data.get("artifacts")
        if not isinstance(raw_artifacts, list):
            raise InvalidManifest(f"{scope} expects 'artifacts' to be a list.")

        artifacts: dict[str, Artifact] = {}
        for entry in raw_artifacts:
            artifact = Artifact.from_mapping(entry, where=scope)
            if artifact.role in artifacts:
                raise InvalidManifest(
                    f"{scope} declares role {artifact.role!r} twice.", code="duplicate_role"
                )
            artifacts[artifact.role] = artifact
        if not artifacts:
            raise InvalidManifest(f"{scope} lists no artifacts.")

        profile = None
        if "profile" in data:
            record = {"dataset": DatasetProfile, "model": ModelProfile, "plugin": PluginProfile}[
                coordinate.kind
            ]
            try:
                profile = record.from_mapping(data["profile"])
            except (ValueError, OverflowError) as error:
                raise InvalidManifest(
                    f"{scope} profile: {error}", code="invalid_profile"
                ) from error

        return cls(
            profile=profile,
            coordinate=coordinate,
            title=fields.text("title"),
            artifacts=artifacts,
            description=fields.text("description", allow_empty=True)
            if "description" in data
            else "",
            license=fields.text("license", allow_empty=True) if "license" in data else None,
            doi=doi,
            targets=targets,
        )

    @classmethod
    def from_yaml(cls, text: str, *, where: str = "manifest") -> "Manifest":
        """Parse a manifest from YAML source.

        Comments are ordinary YAML and do not reach the parsed result — a
        manifest is meant to be read and reviewed by people, so explaining a
        mirror choice inline should cost nothing.

        Raises:
            InvalidManifest: If the YAML is malformed or the content invalid.
        """
        try:
            data = yaml.load(text, Loader=ManifestLoader)
        # Malformed explicit scalar tags can also fail during lookup or matching.
        except (yaml.YAMLError, ValueError, OverflowError, LookupError, AttributeError) as error:
            raise InvalidManifest(f"{where} is not valid YAML: {error}") from error
        if isinstance(data, Mapping) and "coordinate" in data:
            raise InvalidManifest(
                f"{where} cannot declare an aggregate coordinate in authored YAML."
            )
        return cls.from_mapping(data, where=where)

    @classmethod
    def from_path(cls, path: Path) -> "Manifest":
        """Parse the manifest stored at *path*."""
        return cls.from_yaml(Path(path).read_text(encoding="utf-8"), where=str(path))

    def artifact(self, role: str) -> Artifact:
        """Return the artifact filed under *role*.

        Raises:
            KeyError: If this manifest declares no such role.
        """
        try:
            return self.artifacts[role]
        except KeyError:
            available = ", ".join(sorted(self.artifacts))
            raise KeyError(
                f"{self.coordinate.canonical} has no artifact role {role!r}. Available: {available}"
            ) from None

    def to_mapping(self) -> dict[str, Any]:
        """Authored-document shape of this manifest.

        This is the Python catalog's serialisable form — the same mapping
        :meth:`from_mapping` accepts. Optional empty fields are omitted.
        The shipped manifest schema rejects keys it does not list, so this
        mapping does not add one.
        """
        document: dict[str, Any] = {
            "kind": self.coordinate.kind,
            "namespace": self.coordinate.namespace,
            "name": self.coordinate.name,
            "version": self.coordinate.version,
            "title": self.title,
        }
        if self.description:
            document["description"] = self.description
        if self.license:
            document["license"] = self.license
        if self.doi:
            document["doi"] = self.doi
        artifacts: list[dict[str, Any]] = []
        for artifact in self.artifacts.values():
            entry: dict[str, Any] = {
                "role": artifact.role,
                "filename": artifact.filename,
                "locators": [str(locator) for locator in artifact.locators],
            }
            if artifact.format:
                entry["format"] = artifact.format
            if artifact.media_type:
                entry["media_type"] = artifact.media_type
            if artifact.digest is not None:
                entry["digest"] = str(artifact.digest)
            if artifact.size is not None:
                entry["size"] = artifact.size
            artifacts.append(entry)
        document["artifacts"] = artifacts
        if self.targets.graph_level or self.targets.atom_level:
            document["targets"] = {
                "graph_level": list(self.targets.graph_level),
                "atom_level": list(self.targets.atom_level),
            }
        if self.profile is not None:
            document["profile"] = self.profile.to_mapping()
        return document

    def to_entry(self) -> dict[str, Any]:
        """Aggregate-registry entry for the frontend snapshot.

        Every core key is present. An undeclared profile stays absent.
        Missing optional core values become ``null`` or empty lists.
        Artifacts are ordered by ``role``.
        """
        artifacts = [
            {
                "role": artifact.role,
                "filename": artifact.filename,
                "format": artifact.format,
                "media_type": artifact.media_type,
                "locators": [str(locator) for locator in artifact.locators],
                "digest": str(artifact.digest) if artifact.digest is not None else None,
                "size": artifact.size,
            }
            for artifact in sorted(self.artifacts.values(), key=lambda item: item.role)
        ]
        return {
            "coordinate": self.coordinate.canonical,
            "kind": self.coordinate.kind,
            "namespace": self.coordinate.namespace,
            "name": self.coordinate.name,
            "version": self.coordinate.version,
            "title": self.title,
            "description": self.description or None,
            "license": self.license,
            "doi": self.doi,
            "targets": {
                "graph_level": list(self.targets.graph_level),
                "atom_level": list(self.targets.atom_level),
            },
            "artifacts": artifacts,
            **({"profile": self.profile.to_mapping()} if self.profile is not None else {}),
        }

    def matches(self, query: str) -> bool:
        """Whether *query* occurs in the fields a person would search on."""
        needle = query.strip().lower()

        def tags(value: object) -> list[str]:
            if isinstance(value, str):
                return [value]
            if isinstance(value, dict):
                return tags(list(value.values()))
            if isinstance(value, list):
                return [tag for item in value for tag in tags(item)]
            return []

        haystack = "\n".join(
            [
                self.coordinate.canonical,
                self.title,
                self.description,
                self.license or "",
                self.doi or "",
                *self.targets.graph_level,
                *self.targets.atom_level,
                *self.artifacts,
                *(artifact.filename for artifact in self.artifacts.values()),
                *tags(self.profile.to_mapping() if self.profile else None),
            ]
        ).lower()
        return needle in haystack
