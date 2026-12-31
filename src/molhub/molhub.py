"""Molhub — the one class a user needs to know.

It composes rather than implements: :class:`~molhub.registry.Registry` says where an
artifact's bytes are, and :class:`~molhub.sources.fetcher.Fetcher` gets them
under the transport contract, checking the manifest's digest when it records
one. This class sends no HTTP requests of its own and performs no checking of
its own; if it did, the transport contract would have two implementations and
only one of them would be tested.
"""

from __future__ import annotations

import os
from pathlib import Path

from molhub.coordinate import Coordinate
from molhub.manifest import Manifest
from molhub.registry import Registry, UnknownArtifact
from molhub.snapshots import Input, Snapshots
from molhub.sources import Fetcher

__all__ = ["Molhub"]


class Molhub:
    """Resolve, search, and fetch artifacts by coordinate.

    Args:
        registry: Where manifests come from. Accepts an :class:`Registry`, a YAML
            directory, aggregate document, JSON path or lazy URL. Defaults to
            environment, shared current snapshot, then the bundled catalog.
        offline: Forbid registry and artifact requests, including metadata.
        origin: Distribution base for snapshots.update() and snapshots.status(check=True).
        fetcher: How bytes are retrieved. Defaults to a :class:`Fetcher` with
            the discovered drivers and the shared cache under ``config.home_dir``,
            which files each artifact by coordinate and role.

    Example::

        hub = Molhub()
        paths = hub.fetch("dataset:molcrafts/qm9@v2")
        print(paths["main"])
    """

    def __init__(
        self,
        registry: Input = None,
        *,
        fetcher: Fetcher | None = None,
        offline: bool = False,
        origin: str | None = None,
    ) -> None:
        self._fetcher = fetcher or Fetcher()
        self.offline = offline or os.getenv("MOLHUB_OFFLINE") == "1"
        self.snapshots = Snapshots(
            self._fetcher.blobs.root, registry, origin=origin, offline=self.offline
        )

    @property
    def registry(self) -> Registry:
        """The loaded registry."""
        return self.snapshots.registry

    def resolve(self, coordinate: str | Coordinate) -> Manifest:
        """Return the manifest for *coordinate* without downloading artifact bytes.

        Args:
            coordinate: Full or shorthand coordinate.

        Returns:
            The :class:`~molhub.manifest.Manifest`.

        Raises:
            InvalidCoordinate: If the coordinate is malformed.
            UnknownArtifact: If the registry has no such coordinate.
        """
        try:
            return self.registry.get(coordinate)
        except UnknownArtifact as exc:
            status = self.snapshots.status()
            raise UnknownArtifact(
                f"unknown_artifact: {exc} source={status['source']} revision={status['revision']}"
            ) from exc

    def fetch(
        self, coordinate: str | Coordinate, *, roles: list[str] | None = None
    ) -> dict[str, Path]:
        """Retrieve an artifact's files, verified, and return them by role.

        Each download must be nonempty and match the manifest's size and
        digest whenever supplied. Cache hits require no network access.

        Args:
            coordinate: Full or shorthand coordinate.
            roles: Restrict to these roles; ``None`` fetches every one.

        Returns:
            Mapping of role to the local path holding that file's bytes.

        Raises:
            UnknownArtifact: If the registry has no such coordinate.
            KeyError: If a requested role is not declared by the manifest.
            AllLocatorsFailed: If no locator for some file yielded a usable
                transfer.
        """
        manifest = self.resolve(coordinate)
        wanted = list(manifest.artifacts) if roles is None else roles
        fetched = {}
        for role in wanted:
            artifact = manifest.artifact(role)
            fetched[role] = self._fetcher.fetch(
                artifact.locators,
                f"{manifest.coordinate.cache_path()}/{role}",
                digest=artifact.digest,
                offline=self.offline,
                size=artifact.size,
            )
        return fetched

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
        return self.registry.search(
            kind=kind,
            query=query,
            namespace=namespace,
            license=license,
            source=source,
            format=format,
            inspectable=inspectable,
            target=target,
            scope=scope,
            versions=versions,
        )

    def __len__(self) -> int:
        return len(self.registry)

    def __repr__(self) -> str:
        if self.snapshots.remote:
            return "Molhub(explicit URL)"
        return f"Molhub({len(self.registry)} artifacts)"
