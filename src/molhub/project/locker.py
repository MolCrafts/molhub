"""Select and atomically publish a project lock."""

from pathlib import Path
from typing import Any

from molhub.project.file import AtomicFile, ProjectFile
from molhub.project.manifest import ProjectError, ProjectManifest
from molhub.project.status import ProjectStatus
from molhub.project_lock import ProjectLock
from molhub.snapshots import Snapshots
from molhub.sources import BlobStore


class ProjectLocker:
    """Operate on molhub.toml and molhub.lock in one directory."""

    def __init__(self, directory: Path = Path(".")):
        self.intent = ProjectFile(directory)
        self.path = directory / "molhub.lock"

    def read(self) -> ProjectLock | None:
        """Admit an existing lock before any registry access."""
        try:
            return ProjectLock.parse(self.path.read_bytes())
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ProjectError("project_io_error", str(exc)) from exc

    def lock(self, snapshots: Snapshots, *, refresh: bool = False) -> ProjectLock:
        """Publish only a validated change. Return the effective lock."""
        intent = ProjectManifest.parse(self.intent.read())
        old = self.read()
        selected = snapshots.selected
        candidate = ProjectLock.resolve(intent, selected.registry.evidence, selected.revision)
        if old and not candidate.replaces(old, refresh=refresh):
            return old
        AtomicFile(self.path).publish(candidate.to_json(), create=old is None)
        return candidate

    def status(self, snapshots: Snapshots, store: BlobStore) -> dict[str, Any]:
        """Compare local evidence without loading a remote registry."""
        try:
            intent = ProjectManifest.parse(self.intent.read())
        except ProjectError as exc:
            if exc.code != "project_missing":
                raise
            intent = None
        lock = self.read()
        selected = snapshots.local
        lookup = selected.registry.evidence if selected else None
        return ProjectStatus(store).compare(
            intent, lock, lookup, selected.revision if selected else None
        )
