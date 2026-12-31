"""Filesystem confinement and verified publication of independent project copies."""

import shutil
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from molhub.project.manifest import ProjectError
from molhub.sources import Digest, Fetcher


class Destination:
    """Check every component without following even dangling symlinks."""

    @staticmethod
    def check(path: Path, *, directory: bool = False) -> None:
        try:
            path = path.absolute()
            for component in (*reversed(path.parents), path):
                try:
                    mode = component.lstat().st_mode
                except FileNotFoundError:
                    return
                if stat.S_ISLNK(mode):
                    raise ProjectError("unsafe_destination")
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
