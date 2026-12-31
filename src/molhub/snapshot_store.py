"""POSIX publication protocol shared with the Node SDK."""

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from molhub.registry import JSON_LIMIT, Registry
from molhub.snapshot_errors import SnapshotError
from molhub.snapshot_http import Resource


@dataclass(frozen=True)
class Metadata:
    revision: str
    url: str
    fetched_at: str
    etag: str | None
    alias: str | None
    alias_etag: str | None
    alias_modified: str | None
    schema: str

    def __post_init__(self):
        if not all(
            isinstance(field, str)
            for field in (self.url, self.fetched_at, self.revision, self.schema)
        ) or any(
            field is not None and not isinstance(field, str)
            for field in (self.etag, self.alias, self.alias_etag, self.alias_modified)
        ):
            raise SnapshotError("registry_store_error", "Invalid metadata")


@dataclass(frozen=True)
class Snapshot:
    registry: Registry
    metadata: Metadata
    generation: str


class SnapshotStore:
    """Only active and history links confer eligibility. Staging is never scanned."""

    def __init__(self, root: Path):
        self.root = root

    def _pointer(self, name: str) -> str | None:
        try:
            target = os.readlink(self.root / name)
        except FileNotFoundError:
            return None
        if not re.fullmatch(r"g-[0-9a-f]{40}-[0-9a-f]{32}", target):
            raise SnapshotError("registry_store_error", "Invalid generation pointer")
        return target

    def _read(self, generation: str) -> Snapshot:
        directory = self.root / generation
        revision = generation[2:42]
        retained = self.root / "snapshots" / f"{revision}.json"
        document = directory / "current.json"
        if (
            directory.is_symlink()
            or document.is_symlink()
            or retained.is_symlink()
            or not document.samefile(retained)
        ):
            raise SnapshotError("registry_store_error", "Invalid retained snapshot")
        meta = Metadata(**json.loads((directory / "metadata.json").read_text("utf-8")))
        if (
            meta.revision != revision
            or (directory / "SOURCE_REVISION").read_bytes() != f"{revision}\n".encode()
        ):
            raise SnapshotError("revision_mismatch")
        with document.open("rb") as stream:
            registry = Registry.from_bytes(stream.read(JSON_LIMIT + 1), official=True)
        return Snapshot(registry, meta, generation)

    def current(self) -> Snapshot | None:
        try:
            generation = self._pointer("active")
            return self._read(generation) if generation else None
        except (OSError, ValueError, TypeError) as exc:
            raise SnapshotError("registry_store_error") from exc

    def revalidate(self, current: Snapshot, alias: str, reply: Resource) -> Snapshot:
        """Refresh only validators on the captured generation, never switch active."""
        meta = replace(
            current.metadata, alias=alias, alias_etag=reply.etag, alias_modified=reply.modified
        )
        if meta == current.metadata:
            return current
        directory = self.root / current.generation
        try:
            temp = directory / uuid4().hex
            with temp.open("x", encoding="utf-8") as stream:
                json.dump(vars(meta), stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, directory / "metadata.json")
        except OSError as exc:
            raise SnapshotError("registry_store_error") from exc
        return replace(current, metadata=meta)

    def _history(self, revision: str) -> list[str]:
        history = self.root / f"committed-{revision}"
        if history.is_symlink():
            raise SnapshotError("registry_store_error", "Invalid history directory")
        try:
            candidates = sorted(history.iterdir())
        except FileNotFoundError:
            return []
        committed = []
        for entry in candidates:
            if (
                not re.fullmatch(f"g-{revision}-[0-9a-f]{{32}}", entry.name)
                or os.readlink(entry) != "../" + entry.name
            ):
                raise SnapshotError("registry_store_error", "Invalid history link")
            # A history link is indexed only after pending exists. Its removal
            # and switching active are the same rename, even with racing writers.
            try:
                (self.root / entry.name / "pending").lstat()
            except FileNotFoundError:
                committed.append(entry.name)
        return committed

    def _activate(self, generation: str, *, fresh: bool = False) -> None:
        for filename in ("current.json", "metadata.json", "SOURCE_REVISION"):
            link = self.root / filename
            try:
                link.symlink_to("active/" + filename)
            except FileExistsError:
                if os.readlink(link) != "active/" + filename:
                    raise SnapshotError("registry_store_error", "Invalid alias")
        if fresh:
            history = self.root / ("committed-" + generation[2:42])
            history.mkdir(exist_ok=True)
            if history.is_symlink():
                raise SnapshotError("registry_store_error", "Invalid history directory")
            temp = self.root / generation / "pending"
            temp.symlink_to(generation)
            (history / generation).symlink_to("../" + generation)
        else:
            temp = self.root / ("pending-" + uuid4().hex)
            temp.symlink_to(generation)
        os.replace(temp, self.root / "active")

    def publish(self, raw: bytes, meta: Metadata) -> Snapshot:
        revision = Resource.revision(meta.revision)
        registry = Registry.from_bytes(raw, official=True)
        try:
            retained = self.root / "snapshots" / f"{revision}.json"
            retained.parent.mkdir(parents=True, exist_ok=True)
            committed = self._history(revision)
            if committed and meta.alias is None:
                with retained.open("rb") as stream:
                    if stream.read(len(raw) + 1) != raw:
                        raise SnapshotError("revision_mismatch", "Conflicting immutable bytes")
                for generation in committed:
                    previous = self._read(generation)
                    if previous.metadata.url == meta.url and previous.metadata.etag == meta.etag:
                        self._activate(generation)
                        return previous
            directory = self.root / f"g-{revision}-{uuid4().hex}"
            directory.mkdir()
            staged = directory / "current.json"
            for path, data in (
                (staged, raw),
                (directory / "metadata.json", json.dumps(vars(meta)).encode()),
                (directory / "SOURCE_REVISION", f"{revision}\n".encode()),
            ):
                with path.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            try:
                os.link(staged, retained)
            except FileExistsError:
                if retained.is_symlink():
                    raise SnapshotError("registry_store_error")
                with retained.open("rb") as stream:
                    if stream.read(len(raw) + 1) != raw:
                        raise SnapshotError("revision_mismatch", "Conflicting immutable bytes")
                staged.unlink()
                os.link(retained, staged)
            self._activate(directory.name, fresh=True)
            return Snapshot(registry, meta, directory.name)
        except (OSError, ValueError, TypeError) as exc:
            raise SnapshotError(
                "registry_store_error", "POSIX links and atomic rename required"
            ) from exc

    def rollback(self, revision: str) -> Snapshot:
        Resource.revision(revision)
        try:
            committed = self._history(revision)
            if not committed:
                raise SnapshotError("revision_not_found")
            target = committed[0]
            snapshot = self._read(target)
            self._activate(target)
            return snapshot
        except (OSError, ValueError, TypeError) as exc:
            raise SnapshotError("registry_store_error") from exc
