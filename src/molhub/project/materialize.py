"""Filesystem confinement and verified publication of independent project copies."""

import os
import shutil
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile
from unicodedata import normalize

from molhub.project.manifest import ProjectError
from molhub.sources import Digest, Fetcher


class Destination:
    """Check every component without following even dangling symlinks."""

    @staticmethod
    def separate(root: Path, target: Path, *, directory: bool = False) -> None:
        """Reject aliases and file/directory conflicts even before either exists."""
        base = Path(normalize("NFC", os.path.abspath(root)).upper().lower())
        output = Path(normalize("NFC", os.path.abspath(target)).upper().lower())
        for reserved in (base / "files", base / "tmp"):
            if output.is_relative_to(reserved) or (
                not directory and reserved.is_relative_to(output)
            ):
                raise ProjectError("unsafe_destination")

    @staticmethod
    def check(path: Path, *, directory: bool = False, cache: bool = False) -> None:
        try:
            path = path.absolute()
            for component in (*reversed(path.parents), path):
                try:
                    mode = component.lstat().st_mode
                except FileNotFoundError:
                    return
                if stat.S_ISLNK(mode):
                    raise ProjectError("unsafe_destination")
                if component == path and cache:
                    # Report invalid cache entries per role, after confinement checks.
                    return
                expected = stat.S_ISDIR if directory or component != path else stat.S_ISREG
                if not expected(mode):
                    raise ProjectError("project_io_error")
        except OSError as exc:
            raise ProjectError("project_io_error") from exc

    @staticmethod
    def copy(source: Path, target: Path, digest: Digest | None, size: int | None) -> str:
        """Recheck the staged bytes before replacing any previous copy."""
        Destination.check(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = NamedTemporaryFile(dir=target.parent, delete=False)
        staged = Path(temp.name)
        try:
            with temp, source.open("rb") as stream:
                shutil.copyfileobj(stream, temp)
            state = Fetcher.verify(staged, digest, size)
            if state == "verified":
                staged.replace(target)
            return state
        finally:
            staged.unlink(missing_ok=True)
