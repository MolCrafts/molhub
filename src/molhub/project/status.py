"""Read-only project comparisons against locally available evidence."""

from collections.abc import Callable
from stat import S_ISREG
from typing import Any

from molhub.coordinate import Coordinate
from molhub.project.manifest import ProjectError, ProjectManifest
from molhub.project_lock import LockJson, ProjectLock
from molhub.sources import BlobStore


class ProjectStatus:
    """Inspect only selected cache paths. Never fetch files or verify digests."""

    def __init__(self, store: BlobStore):
        self.store = store

    def compare(
        self,
        intent: ProjectManifest | None,
        lock: ProjectLock | None,
        lookup: Callable[[str], dict[str, Any] | None] | None,
        revision: str | None,
    ) -> dict[str, Any]:
        doc = lock.document if lock else None
        locked = {row["coordinate"]: row for row in doc["artifacts"]} if doc else {}
        wanted = intent.selections if intent else {}
        changed, unresolved, missing, missing_roles, drift, cache = [], [], [], [], [], []
        for pin in sorted(locked.keys() | wanted.keys()):
            row = locked.get(pin)
            raw = lookup(pin) if lookup else None
            entry = ProjectLock.project(raw, pin) if raw is not None else None
            if lookup and entry is None:
                missing.append(pin)
            files = entry["artifacts"] if entry else []
            declared = [a["role"] for a in files]
            if entry and row and LockJson.render(entry) != LockJson.render(row["manifest"]):
                drift.append(pin)
            if pin in wanted:
                roles = wanted[pin]
                if roles is None:
                    roles = declared if entry else None
                if roles is None:
                    unresolved.append(pin)
                else:
                    if row and roles != row["selected_roles"]:
                        changed.append(pin)
                    if entry and set(roles) - set(declared):
                        missing_roles.append(pin)
            if row:
                selected = set(row["selected_roles"])
                for file in row["manifest"]["artifacts"]:
                    if file["role"] in selected:
                        cache.append(self._inspect(pin, file))
        return {
            "intent_present": intent is not None,
            "lock_present": lock is not None,
            "registry_available": lookup is not None,
            "locked_revision": doc["registry"]["source_revision"] if doc else None,
            "available_revision": revision,
            "revision_changed": doc["registry"]["source_revision"] != revision
            if doc and lookup
            else None,
            "added": sorted(wanted.keys() - locked.keys()),
            "removed": sorted(locked.keys() - wanted.keys()) if intent else [],
            "roles_changed": changed,
            "unresolved": unresolved,
            "missing": missing,
            "missing_roles": missing_roles,
            "drift": drift,
            "cache": cache,
        }

    def _inspect(self, pin: str, file: dict[str, Any]) -> dict[str, str]:
        key = Coordinate.parse(pin).cache_path() + "/" + file["role"]
        path = self.store.path_for(key)
        state = "missing"
        try:
            info = path.stat()
            if not S_ISREG(info.st_mode):
                raise ProjectError("project_io_error", f"Expected a regular cache file: {path}")
            size = info.st_size
            state = "size_mismatch" if not size or file["size"] not in (None, size) else "present"
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise ProjectError("project_io_error", str(exc)) from exc
        return {"path": path.relative_to(self.store.root).as_posix(), "state": state}
