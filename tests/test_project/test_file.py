"""Interrupt publication at either side of the atomic operation."""

import os

import pytest

from molhub.project.file import ProjectFile
from molhub.project.manifest import ProjectError, ProjectManifest


class TestProjectFile:
    @pytest.mark.parametrize("after", [True, False])
    @pytest.mark.parametrize("create", [True, False])
    def test_interruption(self, tmp_path, monkeypatch, after, create):
        project = ProjectFile(tmp_path)
        if not create:
            project.path.write_text("old")
        operation = "link" if create else "replace"
        publish = getattr(os, operation)

        def interrupt(source, destination):
            if after:
                publish(source, destination)
            raise OSError("interrupted")

        monkeypatch.setattr(os, operation, interrupt)
        with pytest.raises(ProjectError, match="project_io_error"):
            if create:
                project.init()
            else:
                project.write(ProjectManifest(), "old")
        if create and not after:
            assert not list(tmp_path.iterdir())
        else:
            assert list(tmp_path.iterdir()) == [project.path]
            assert project.read() == ("schema_version = 1\n" if after else "old")

    def test_invalid_utf8(self, tmp_path):
        project = ProjectFile(tmp_path)
        project.path.write_bytes(b"\xff")
        with pytest.raises(ProjectError, match="invalid_project"):
            project.read()
