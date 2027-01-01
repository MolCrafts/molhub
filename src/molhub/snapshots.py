"""Selection and explicit lifecycle operations for one client."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from threading import Lock
from typing import Any

from molhub.registry import Registry, RegistrySource
from molhub.snapshot_errors import SnapshotError
from molhub.snapshot_http import Resource, SnapshotHTTP
from molhub.snapshot_store import Metadata, Snapshot, SnapshotStore

type Input = Registry | RegistrySource | dict[str, Any] | str | Path | None


@dataclass(frozen=True)
class Selection:
    """One generation, with no borrowed provenance for explicit inputs."""

    registry: Registry
    metadata: Metadata | None = None

    @property
    def revision(self) -> str | None:
        return self.metadata.revision if self.metadata else None


class Snapshots:
    """Keep a consistent selection until this client updates or rolls back."""

    def __init__(
        self,
        home: Path,
        source: Input = None,
        *,
        origin: str | None = None,
        offline: bool = False,
        http: SnapshotHTTP | None = None,
        store: SnapshotStore | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self.json_path = False
        if source is None:
            source = os.getenv("MOLHUB_REGISTRY") or None
            if source is None:
                if path := os.getenv("MOLHUB_REGISTRY_JSON"):
                    source = path
                    self.json_path = True
                else:
                    source = os.getenv("MOLHUB_REGISTRY_URL") or None
        self.input = source
        self._origin = (
            origin if origin is not None else os.getenv("MOLHUB_REGISTRY_ORIGIN", "")
        ).rstrip("/")
        self.store = store or SnapshotStore(home / "registry")
        self.http = http or SnapshotHTTP(offline)
        self.clock = partial(datetime.now, UTC) if clock is None else clock
        self.remote = source if isinstance(source, str) and "://" in source else None
        self._selection: Selection | None = None
        self._publication = Lock()

    def __getstate__(self) -> dict[str, Any]:
        # Worker processes own their synchronization primitives.
        return {k: v for k, v in vars(self).items() if k != "_publication"}

    def __setstate__(self, state: dict[str, Any]) -> None:
        vars(self).update(state)
        self._publication = Lock()

    @property
    def origin(self) -> str:
        if not self._origin:
            raise SnapshotError("registry_origin_missing")
        if "?" in self._origin or "#" in self._origin:
            raise SnapshotError("registry_http_error", "Origin requires a base URL")
        return self._origin

    @property
    def registry(self) -> Registry:
        return self.selected.registry

    @property
    def local(self) -> Selection | None:
        """Inspect the current generation without initiating a remote request."""
        return self._selection if self.remote else self.selected

    @property
    def selected(self) -> Selection:
        """Capture registry and metadata together, including during rollback."""
        if self._selection is not None:
            return self._selection
        if self.remote:
            loaded = Selection(Registry.from_bytes(self.http.read(self.remote).body or b""))
        elif self.input is not None:
            if isinstance(self.input, (str, Path, RegistrySource)):
                path = (
                    self.input.root if isinstance(self.input, RegistrySource) else Path(self.input)
                ).expanduser()
                if not path.is_file() and (self.json_path or not path.is_dir()):
                    raise SnapshotError("registry_source_missing", str(path))
            loaded = Selection(Registry.load(self.input))
        elif current := self.store.current():
            loaded = Selection(current.registry, current.metadata)
        else:
            loaded = Selection(Registry.builtin())
        # The store or HTTP read may have overlapped a completed switch.
        with self._publication:
            if self._selection is None:
                self._selection = loaded
            return self._selection

    def _alias(self, meta: Metadata | None) -> tuple[str, Resource]:
        url = self.origin + "/v1/SOURCE_REVISION"
        if meta and meta.alias == url:
            reply = self.http.read(url, 128, etag=meta.alias_etag, modified=meta.alias_modified)
            if reply.body is None:
                return meta.revision, reply
        else:
            reply = self.http.read(url, 128)
        return reply.commit(), reply

    def status(self, *, check: bool = False) -> dict[str, Any]:
        """Inspect the selected source. Only check contacts the current alias."""
        selected = self.local
        registry = selected.registry if selected else None
        meta = selected.metadata if selected else None
        remote_revision = self._alias(meta)[0] if check else None
        return {
            "source": "explicit" if self.input is not None else "cached" if meta else "bundled",
            "revision": meta.revision if meta else None,
            "entry_count": len(registry) if registry is not None else None,
            "schema": Registry.schema_id() if registry is not None else None,
            "fetched_at": meta.fetched_at if meta else None,
            "etag": meta.etag if meta else None,
            "current_revision": remote_revision,
            "update_available": meta.revision != remote_revision if meta and check else None,
        }

    def _select(self, snapshot: Snapshot) -> dict[str, Any]:
        if self.input is None:
            with self._publication:
                self._selection = Selection(snapshot.registry, snapshot.metadata)
        return self.status()

    def update(self, revision: str | None = None) -> dict[str, Any]:
        """Pin or revalidate the official snapshot, then refresh a default selection."""
        if revision is not None:
            Resource.revision(revision)
        if self.input is not None:
            self.status()
        alias = None
        if revision is None:
            current = self.store.current()
            revision, alias = self._alias(current.metadata if current else None)
            if (
                current
                and current.metadata.revision == revision
                and current.metadata.url == f"{self.origin}/snapshots/{revision}/registry.json"
            ):
                return self._select(
                    self.store.revalidate(current, self.origin + "/v1/SOURCE_REVISION", alias)
                )
        base = f"{self.origin}/snapshots/{revision}/"
        if self.http.read(base + "SOURCE_REVISION", 128).commit() != revision:
            raise SnapshotError("revision_mismatch")
        url = base + "registry.json"
        data = self.http.read(url)
        meta = Metadata(
            revision,
            url,
            self.clock().isoformat(),
            data.etag,
            self.origin + "/v1/SOURCE_REVISION" if alias else None,
            alias.etag if alias else None,
            alias.modified if alias else None,
            Registry.schema_id(),
        )
        return self._select(self.store.publish(data.body or b"", meta))

    def rollback(self, revision: str) -> dict[str, Any]:
        """Activate only a previously committed local generation."""
        if self.input is not None:
            self.status()
        return self._select(self.store.rollback(revision))
