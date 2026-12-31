"""Only a complete admitted project document may appear at the destination."""

import os
from unittest.mock import Mock

import pytest

from molhub.project import ProjectError, ProjectLocker


class TestProjectLocker:
    @pytest.mark.parametrize("existing", [True, False])
    def test_sync_failure(self, tmp_path, monkeypatch, existing):
        locker = ProjectLocker(tmp_path)
        locker.intent.init()
        snapshots = Mock()
        snapshots.status.return_value = {"revision": None}
        if existing:
            locker.lock(snapshots)
            snapshots.status.return_value = {"revision": "a" * 40}
        before = {p: p.read_bytes() for p in tmp_path.iterdir()}
        monkeypatch.setattr(os, "fsync", Mock(side_effect=OSError("disk full")))
        with pytest.raises(ProjectError, match="project_io_error"):
            locker.lock(snapshots, refresh=True)
        assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before

    def test_bad_lock_before_lookup(self, tmp_path):
        locker = ProjectLocker(tmp_path)
        locker.intent.init()
        locker.path.write_bytes(b"\xff")
        with pytest.raises(ProjectError, match="invalid_lock"):
            locker.lock(object())
        assert locker.path.read_bytes() == b"\xff"

    def test_interrupted_partial_write(self, tmp_path, monkeypatch):
        from tempfile import NamedTemporaryFile

        locker = ProjectLocker(tmp_path)
        locker.intent.init()
        snapshots = Mock()
        snapshots.status.return_value = {"revision": None}
        original = locker.lock(snapshots).to_json()
        snapshots.status.return_value = {"revision": "b" * 40}

        def partial(**kwargs):
            temp = NamedTemporaryFile(**kwargs)

            def interrupt(data):
                temp.file.write(data[:5])
                raise OSError("disk full")

            temp.write = interrupt
            return temp

        monkeypatch.setattr("molhub.project.file.NamedTemporaryFile", partial)
        with pytest.raises(ProjectError, match="project_io_error"):
            locker.lock(snapshots, refresh=True)
        assert locker.path.read_text() == original
        assert set(tmp_path.iterdir()) == {locker.path, locker.intent.path}
