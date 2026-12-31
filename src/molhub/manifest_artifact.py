"""Artifact metadata and platform locator admission."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Any
from urllib.parse import urlsplit

from molhub.manifest_fields import InvalidManifest, _Fields
from molhub.sources import Digest, InvalidDigest, InvalidLocator, Locator, RemoteFile, SourceError

_ABSENT = object()
FORMAT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._+-]*$")
MEDIA_TYPE_PATTERN = re.compile(r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+$")


@dataclass(frozen=True)
class Artifact:
    """One downloadable file belonging to an artifact.

    At least one of ``digest`` and ``size`` is always present: either alone is
    a usable cross-check on a completed transfer, but neither leaves one
    unverifiable. Construction raises InvalidManifest for missing evidence,
    invalid sizes, empty locator lists or unpinned platform locators.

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

    def inspectability(self) -> str:
        """Classify declared bytes using the Web Inspector's bounded direct path."""
        media = (self.media_type or "").lower()
        declared = (self.format or "").lower()
        if declared in {
            "chgcar",
            "cif",
            "cube",
            "dcd",
            "extxyz",
            "gro",
            "lammps",
            "lammps-dump",
            "mol2",
            "pdb",
            "poscar",
            "sdf",
            "trr",
            "xtc",
            "xyz",
        } or media in {
            "chemical/x-cif",
            "chemical/x-mdl-sdfile",
            "chemical/x-pdb",
            "chemical/x-xyz",
        }:
            if not any(locator.scheme in {"http", "https"} for locator in self.locators):
                return "unsupported"
            return "derived" if self.size is not None and self.size > 16 * 1024 * 1024 else "direct"
        if declared in {"mrec", "psmiles-csv"} or media in {
            "application/gzip",
            "application/x-tar",
            "application/zip",
        }:
            return "derived"
        return "unsupported"

    def __post_init__(self) -> None:
        if not isinstance(self.role, str) or not self.role:
            raise InvalidManifest("Artifact role must be a nonempty string.")

        if not isinstance(self.locators, tuple) or not all(
            isinstance(locator, Locator) for locator in self.locators
        ):
            raise InvalidManifest(f"Artifact {self.role!r} requires a tuple of locators.")
        _, size = self._transfer(
            [str(locator) for locator in self.locators],
            self.digest,
            self.size if self.size is not None else _ABSENT,
            f"Artifact {self.role!r}",
        )
        object.__setattr__(self, "size", size)

    @classmethod
    def _transfer(
        cls,
        raw_locators: list[str],
        digest: Digest | None,
        raw_size: object,
        scope: str,
    ) -> tuple[tuple[Locator, ...], int | None]:
        """Validate sources and evidence in declaration order before storing either."""
        if digest is not None and not isinstance(digest, Digest):
            raise InvalidManifest(f"{scope} has an unusable digest.")
        if not raw_locators:
            raise InvalidManifest(f"{scope} lists no locators.")
        locators = []
        for entry in raw_locators:
            if not re.fullmatch(r"[a-z][a-z0-9+.-]*://[^\r\n\u2028\u2029]+", entry):
                raise InvalidManifest(f"{scope} has an invalid locator {entry!r}.")
            try:
                locator = cls._locator(entry)
            except InvalidLocator as error:
                raise InvalidManifest(f"{scope} has an invalid locator: {error}") from error
            locators.append(locator)

        try:
            size = RemoteFile.require_size(raw_size) if raw_size is not _ABSENT else None
        except SourceError as error:
            message = f"{scope} declares size {raw_size!r}. {error}"
            if raw_size == 0:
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

        return tuple(locators), size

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
        if (http or locator.scheme in {"hf", "figshare", "zenodo"}) and re.search(
            r"(?i)%2f|%5c|\\|(?:^|/)(?:\.|%2e){1,2}(?:/|$)", raw_path
        ):
            raise InvalidManifest("Ambiguous locator path")
        if locator.scheme == "zenodo" and not re.fullmatch(r"[0-9]+(?:/.+)?", path):
            raise InvalidManifest("Pin Zenodo to a numeric record ID.")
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

        locators, size = cls._transfer(
            fields.strings("locators"), digest, data.get("size", _ABSENT), scope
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

        # The authored path already validated role and transfer evidence in source
        # order with scoped diagnostics. Do not run the same checks a second time.
        artifact = cls.__new__(cls)
        object.__setattr__(artifact, "role", role)
        object.__setattr__(artifact, "filename", fields.text("filename"))
        object.__setattr__(artifact, "locators", locators)
        object.__setattr__(artifact, "format", artifact_format)
        object.__setattr__(artifact, "media_type", media_type)
        object.__setattr__(artifact, "digest", digest)
        object.__setattr__(artifact, "size", size)
        return artifact
