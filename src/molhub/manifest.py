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
from ipaddress import IPv4Address
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

import yaml

from molhub.coordinate import Coordinate, InvalidCoordinate
from molhub.manifest_yaml import ManifestLoader
from molhub.profiles import DatasetProfile, ModelProfile, PluginProfile, Profile
from molhub.sources import Digest, InvalidDigest, InvalidLocator, Locator, RemoteFile, SourceError

__all__ = ["Artifact", "TargetDeclaration", "Manifest", "InvalidManifest"]

FORMAT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._+-]*$")
MEDIA_TYPE_PATTERN = re.compile(r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+$")


class InvalidManifest(ValueError):
    """A manifest violation with a stable conformance code."""

    def __init__(self, message: str, *, code: str = "invalid_manifest") -> None:
        super().__init__(message)
        self.code = code


class _Fields:
    """Read one closed object from the authored manifest without YAML coercion."""

    def __init__(self, data: Mapping[str, Any], allowed: set[str], where: str) -> None:
        if not isinstance(data, Mapping):
            raise InvalidManifest(f"{where} must be a mapping, got {type(data).__name__}.")
        for key in data:
            if key not in allowed:
                raise InvalidManifest(f"{where} has unsupported field {key!r}.")
        self.data = data
        self.where = where

    def text(self, key: str, *, allow_empty: bool = False) -> str:
        if key not in self.data:
            raise InvalidManifest(f"{self.where} is missing required field {key!r}.")
        value = self.data[key]
        if not isinstance(value, str) or re.search(r"[\ud800-\udfff]", value):
            raise InvalidManifest(f"{self.where} expects {key!r} to be a Unicode string.")
        if not value and not allow_empty:
            raise InvalidManifest(f"{self.where} has an empty {key!r}.")
        return value

    def strings(self, key: str) -> list[str]:
        values = self.data.get(key, [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) or re.search(r"[\ud800-\udfff]", value) for value in values
        ):
            raise InvalidManifest(f"{self.where} expects {key!r} to be a list of strings.")
        return values


@dataclass(frozen=True)
class Artifact:
    """One downloadable file belonging to an artifact.

    At least one of ``digest`` and ``size`` is always present: either alone is
    a usable cross-check on a completed transfer, but neither leaves one
    unverifiable.

    Attributes:
        role: How the consumer refers to this file — ``main``, ``exclude``, …
        filename: Name to give the file locally.
        format: Stable identifier for the artifact's byte format. Consumers
            use this instead of inferring a format from the filename.
        media_type: Optional IANA-style media type without parameters.
        locators: Ordered candidate sources; earlier ones are preferred.
        digest: What the platform publishes for this file, copied verbatim, or
            ``None`` when it publishes nothing. Used to confirm upstream still
            serves the version this manifest names.
        size: Byte count, from what the platform reports or a HEAD request.
            ``None`` only when a ``digest`` is present to check against.
    """

    role: str
    filename: str
    locators: tuple[Locator, ...]
    format: str | None = None
    media_type: str | None = None
    digest: Digest | None = None
    size: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.role, str) or not self.role:
            raise InvalidManifest("Artifact role must be a nonempty string.")

        if self.digest is not None and not isinstance(self.digest, Digest):
            raise InvalidManifest("Expected a published Digest.")
        if self.size is None and self.digest is None:
            raise InvalidManifest("Artifact records neither a digest nor a size.")
        if self.size is not None:
            try:
                object.__setattr__(self, "size", RemoteFile.require_size(self.size))
            except SourceError as error:
                raise InvalidManifest(f"Invalid size: {error}") from error
        if not isinstance(self.locators, tuple) or not self.locators:
            raise InvalidManifest("Artifact must declare locators.")
        for locator in self.locators:
            if not isinstance(locator, Locator) or not re.fullmatch(
                r"[a-z][a-z0-9+.-]*://[^\r\n\u2028\u2029]+", str(locator)
            ):
                raise InvalidManifest("Invalid locator.")
            try:
                if self._locator(str(locator)) != locator:
                    raise InvalidManifest("Inconsistent locator.")
            except InvalidLocator as error:
                raise InvalidManifest(f"Invalid locator: {error}") from error

    @staticmethod
    def _locator(text: str) -> Locator:
        """Apply the platform pin rules at admission, leaving custom schemes opaque."""
        original = Locator.parse(text)
        text = text.strip()
        locator = Locator.parse(text) if text != str(original) else original
        path = locator.path
        commit = r"[0-9a-fA-F]{7,64}"
        http = locator.scheme in {"http", "https"}
        raw_path = re.split(r"[?#]", path, maxsplit=1)[0] if http else path
        if (http or locator.scheme in {"hf", "figshare"}) and re.search(
            r"(?i)%2f|%5c|\\|(?:^|/)(?:\.|%2e){1,2}(?:/|$)", raw_path
        ):
            raise InvalidManifest("Ambiguous locator path")
        if locator.scheme == "figshare":
            if not re.fullmatch(r"[0-9]+/v[0-9]+/.+", path):
                raise InvalidManifest("Pin Figshare as article/vN/file")
        elif locator.scheme == "hf":
            if not re.fullmatch(rf"[^/]+/[^/@]+@{commit}/.+", path):
                raise InvalidManifest("Pin Hugging Face to a commit")
        elif http:
            # urlsplit accepts missing authorities and defers port validation.
            # Check the original spelling before a client can normalize it.
            try:
                url = urlsplit(text)
                host = (url.hostname or "").removesuffix(".")
                port = url.port
                if (
                    not host
                    or port == 0
                    or not re.fullmatch(
                        r"(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?", url.netloc
                    )
                ):
                    raise ValueError("Invalid HTTP authority")
                if ":" not in host:
                    if len(host) > 253 or any(
                        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                        for label in host.split(".")
                    ):
                        raise ValueError("Invalid HTTP host")
                    # WHATWG also accepts shortened, octal and hex IPv4 addresses.
                    if re.fullmatch(r"[0-9]+|0x[0-9a-f]*", host.split(".")[-1]):
                        IPv4Address(host)
            except ValueError as exc:
                raise InvalidManifest("Invalid HTTP locator") from exc
            if re.search(r"[\s\\\x00-\x1f\x7f-\x9f\ufeff]|%(?![0-9a-fA-F]{2})", text):
                raise InvalidManifest("Invalid HTTP locator")
            path = url.path
            if re.search(r"(?:^|\.)(?:huggingface\.co|hf\.co)$", host):
                if not re.fullmatch(
                    rf"/(?:(?:datasets|spaces|models)/)?(?:[^/]+/)?[^/]+/(?:resolve|blob|raw)/{commit}/.+",
                    path,
                ):
                    raise InvalidManifest("Pin Hugging Face to a commit")
            if re.search(r"(?:^|\.)(?:github|githubusercontent)\.com$", host):
                parts = [part for part in path.split("/") if part]
                github = host in {"github.com", "www.github.com"}
                if (
                    github
                    and parts[2:4] == ["releases", "download"]
                    and len(parts) > 5
                    and "%" not in parts[4]
                    and re.search("[0-9]", parts[4])
                ):
                    return original
                index = 3 if github and parts[2:3] in (["blob"], ["raw"]) else 2
                if len(parts) <= index or not re.fullmatch(commit, parts[index]):
                    raise InvalidManifest("Pin GitHub to a commit or versioned release")
        return original

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], *, where: str) -> "Artifact":
        """Build an artifact from one entry of a manifest's ``artifacts`` list.

        Raises:
            InvalidManifest: If a required field is missing or malformed.
        """
        fields = _Fields(
            data,
            {"role", "filename", "format", "media_type", "locators", "digest", "size"},
            f"{where} artifact",
        )
        role = fields.text("role")
        scope = f"{where} artifact {role!r}"
        raw_digest = fields.text("digest") if "digest" in data else None
        try:
            digest = Digest.parse(raw_digest) if raw_digest else None
        except InvalidDigest as error:
            raise InvalidManifest(f"{scope} has an unusable digest: {error}") from error

        if digest is not None and str(digest) != raw_digest:
            raise InvalidManifest(f"{scope} expects a canonical lowercase digest.")

        raw_locators = fields.strings("locators")
        if not raw_locators:
            raise InvalidManifest(f"{scope} lists no locators.")
        locators = []
        for entry in raw_locators:
            if not re.fullmatch(r"[a-z][a-z0-9+.-]*://[^\r\n\u2028\u2029]+", entry):
                raise InvalidManifest(f"{scope} has an invalid locator {entry!r}.")
            try:
                locator = Locator.parse(entry)
            except InvalidLocator as error:
                raise InvalidManifest(f"{scope} has an invalid locator: {error}") from error
            locators.append(locator)

        try:
            size = RemoteFile.require_size(data["size"]) if "size" in data else None
        except SourceError as error:
            message = f"{scope} declares size {data['size']!r}. {error}"
            if data["size"] == 0:
                message += " A zero-byte download indicates a failed transfer."
            raise InvalidManifest(message) from error
        if digest is None and size is None:
            raise InvalidManifest(
                f"{scope} records neither a digest nor a size, leaving nothing to "
                f"check a completed transfer against. Copy whatever checksum the "
                f"platform publishes; when it publishes none, a 'size' is an "
                f"acceptable answer and a HEAD request's content-length will give "
                f"you one without downloading the file. Never compute a digest "
                f"yourself — it would only attest to your own download."
            )

        artifact_format = fields.text("format") if "format" in data else None
        if artifact_format is not None and not FORMAT_PATTERN.fullmatch(artifact_format):
            raise InvalidManifest(
                f"{scope} has invalid format {artifact_format!r}; use a stable lowercase "
                "identifier such as 'extxyz' instead of a display label."
            )
        media_type = fields.text("media_type") if "media_type" in data else None
        if media_type is not None and not MEDIA_TYPE_PATTERN.fullmatch(media_type):
            raise InvalidManifest(
                f"{scope} has invalid media_type {media_type!r}; use a type/subtype "
                "without response parameters."
            )

        return cls(
            role=role,
            filename=fields.text("filename"),
            locators=tuple(locators),
            format=artifact_format,
            media_type=media_type,
            digest=digest,
            size=size,
        )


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
            ]
        ).lower()
        return needle in haystack
