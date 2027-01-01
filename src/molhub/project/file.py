"""Atomic publication of project files and intent editing."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from molhub.project.manifest import ProjectError, ProjectManifest


class ProjectFile:
    """Read and publish intent in one project directory."""

    def __init__(self, directory: Path = Path(".")) -> None:
        self.path = directory / "molhub.toml"

    def read(self) -> str:
        """Read the original UTF-8 text, preserving line endings."""
        try:
            return self.path.read_bytes().decode("utf-8")
        except FileNotFoundError as error:
            raise ProjectError("project_missing", str(self.path)) from error
        except UnicodeError as error:
            raise ProjectError("invalid_project", "Expected UTF-8.") from error
        except OSError as error:
            raise ProjectError("project_io_error", str(error)) from error

    def init(self) -> None:
        """Create an empty document without replacing any existing path."""
        AtomicFile(self.path).publish(ProjectManifest().to_toml(), create=True)

    def write(self, manifest: ProjectManifest, original: str) -> None:
        """Replace a changed document with validated intent."""
        text = manifest.to_toml()
        if text != original:
            AtomicFile(self.path).publish(text, create=False)


class AtomicFile:
    """Publish a complete project document in the destination directory."""

    def __init__(self, path: Path):
        self.path = path

    def publish(self, text: str, *, create: bool) -> None:
        try:
            temp = NamedTemporaryFile(dir=self.path.parent, delete=False)
            try:
                with temp:
                    temp.write(text.encode("utf-8"))
                    temp.flush()
                    os.fsync(temp.fileno())
                if create:
                    try:
                        os.link(temp.name, self.path)
                    except FileExistsError as error:
                        raise ProjectError("project_exists", str(self.path)) from error
                else:
                    os.replace(temp.name, self.path)
            finally:
                Path(temp.name).unlink(missing_ok=True)
        except OSError as error:
            raise ProjectError("project_io_error", str(error)) from error
