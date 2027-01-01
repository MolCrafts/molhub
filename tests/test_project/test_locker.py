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
        snapshots.selected.revision = None
        if existing:
            locker.lock(snapshots)
            snapshots.selected.revision = "a" * 40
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
        snapshots.selected.revision = None
        original = locker.lock(snapshots).to_json()
        snapshots.selected.revision = "b" * 40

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

    @pytest.mark.parametrize("operation", ["lock", "status"])
    def test_single_capture_during_rollback(self, tmp_path, operation):
        locker = ProjectLocker(tmp_path)
        locker.intent.init()
        locker.intent.path.write_text(
            'schema_version=1\n[[artifacts]]\ncoordinate="dataset:molcrafts/qm9@v2"\n'
        )
        file = dict(
            role="main",
            filename="data",
            format=None,
            media_type=None,
            locators=["zenodo://1/data"],
            size=1,
            digest=None,
        )
        first = Mock(revision="a" * 40)
        second = Mock(revision="b" * 40)
        second.registry.evidence.return_value = None

        class SwitchingSnapshots:
            calls = 0
            active = first

            @property
            def selected(self):
                captured = self.active
                self.active = second
                self.calls += 1
                return captured

            local = selected

        snapshots = SwitchingSnapshots()
        first.registry.evidence.side_effect = lambda pin: dict(
            coordinate=pin,
            kind="dataset",
            namespace="molcrafts",
            name="qm9",
            version="v2",
            title="First generation",
            description=None,
            doi=None,
            license=None,
            targets=dict(graph_level=[], atom_level=[]),
            artifacts=[file],
        )
        if operation == "lock":
            doc = locker.lock(snapshots).document
            assert doc["registry"]["source_revision"] == "a" * 40
            assert doc["artifacts"][0]["manifest"]["title"] == "First generation"
        else:
            report = locker.status(snapshots, Mock())
            assert report["available_revision"] == "a" * 40
            assert report["missing"] == []
        assert snapshots.calls == 1
        assert snapshots.active is second
        first.registry.evidence.assert_called_once()
        second.registry.evidence.assert_not_called()
