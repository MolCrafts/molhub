"""Plan and execute a lock selection independently of project intent and registries."""

from __future__ import annotations

import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from molhub.coordinate import Coordinate
from molhub.project.manifest import ProjectError
from molhub.project.materialize import Destination
from molhub.project_lock import ProjectLock
from molhub.sources import AllLocatorsFailed, BlobStore, Digest, Fetcher


@dataclass(frozen=True)
class _Role:
    coordinate: str
    role: str
    key: str
    locators: tuple[str, ...]
    digest: Digest | None
    size: int | None

    def report(self, state: str) -> dict[str, str]:
        return dict(
            coordinate=self.coordinate, role=self.role, path="files/" + self.key, state=state
        )


class SyncPlan:
    """A detached, ordered selection. No filesystem changes until sync."""

    def __init__(self, lock: ProjectLock, store: BlobStore):
        self._store = store
        self._roles: list[_Role] = []
        for row in lock.document["artifacts"]:
            pin = row["coordinate"]
            prefix = Coordinate.parse(pin).cache_path()
            files = {file["role"]: file for file in row["manifest"]["artifacts"]}
            for name in row["selected_roles"]:
                file = files[name]
                self._roles.append(
                    _Role(
                        pin,
                        name,
                        prefix + "/" + name,
                        tuple(file["locators"]),
                        Digest.parse(file["digest"]) if "digest" in file else None,
                        file["size"],
                    )
                )

    def plan(self) -> list[dict[str, str]]:
        """List selected roles and portable paths without reading the cache."""
        return [role.report("planned") for role in self._roles]

    def _preflight(self, into: Path | None, online: bool) -> tuple[set[str], bool]:
        blocked: set[str] = set()
        root = self._store.root
        Destination.check(root, directory=True)
        staging = online and Destination.check(root / "tmp", directory=True)
        if into is not None:
            if ".." in into.parts:
                raise ProjectError("unsafe_destination")
            Destination.check(into, directory=True)
            Destination.separate(root, into, directory=True)
        for role in self._roles:
            path = self._store.path_for(role.key)
            if path != root / "files" / role.key:
                raise ProjectError("unsafe_destination")
            if not Destination.check(path):
                blocked.add(role.key)
            if into is not None:
                Destination.separate(root, into / role.key)
                if not Destination.check(into / role.key):
                    blocked.add(role.key)
        return blocked, staging

    def verify(self) -> list[dict[str, str]]:
        """Inspect all selected roles offline, without writing anything."""
        return self._execute(None, None, None)

    def sync(
        self,
        *,
        offline: bool = False,
        into: Path | None = None,
        fetcher: Fetcher | None = None,
        progress: Callable[[dict[str, str]], None] | None = None,
    ) -> list[dict[str, str]]:
        """Populate the cache and optionally copy verified roles. Progress runs on workers."""
        if offline or os.getenv("MOLHUB_OFFLINE") == "1":
            fetcher = None
        elif fetcher is None:
            fetcher = Fetcher(blobs=self._store)
        elif fetcher.blobs.root != self._store.root:
            raise ProjectError("unsafe_destination")
        return self._execute(fetcher, into, progress)

    def _execute(
        self,
        fetcher: Fetcher | None,
        into: Path | None,
        progress: Callable[[dict[str, str]], None] | None,
    ) -> list[dict[str, str]]:
        if into is not None:
            into = into.absolute()
        blocked, staging = self._preflight(into, fetcher is not None)

        def process(role: _Role) -> dict[str, str]:
            path = self._store.path_for(role.key)
            try:
                if role.key in blocked:
                    state = "project_io_error"
                elif fetcher is None or not staging:
                    state = Fetcher.verify(path, role.digest, role.size)
                    if fetcher is not None and state != "verified":
                        state = "project_io_error"
                else:
                    fetcher.fetch(role.locators, role.key, digest=role.digest, size=role.size)
                    state = "verified"
                if state == "verified" and into is not None:
                    state = Destination.copy(path, into / role.key, role.digest, role.size)
            except AllLocatorsFailed:
                state = "all_locators_failed"
            except OSError:
                state = "project_io_error"
            if progress:
                progress(role.report(state))
            return role.report(state)

        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(process, self._roles))
