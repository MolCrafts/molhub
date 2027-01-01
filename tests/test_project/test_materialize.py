"""An interrupted or invalid copy never replaces a previous result."""

import pytest

from molhub.project.materialize import Destination


class TestDestination:
    def test_blocked_parent_and_symlink_are_distinct(self, tmp_path):
        from molhub.project.manifest import ProjectError

        (tmp_path / "stale").write_bytes(b"prior")
        (tmp_path / "cache").symlink_to(tmp_path / "outside")
        assert not Destination.check(tmp_path / "stale/file")
        with pytest.raises(ProjectError, match="unsafe_destination"):
            Destination.check(tmp_path / "new/../cache/file")
        assert (tmp_path / "stale").read_bytes() == b"prior"
        assert not (tmp_path / "outside").exists()

    def test_interrupted(self, tmp_path, monkeypatch):
        source = tmp_path / "input"
        source.write_bytes(b"new")
        target = tmp_path / "old"
        target.write_bytes(b"old")

        def interrupt(stream, out):
            out.write(stream.read(1))
            raise KeyboardInterrupt

        monkeypatch.setattr("shutil.copyfileobj", interrupt)
        with pytest.raises(KeyboardInterrupt):
            Destination.copy(source, target, None, 3)
        assert target.read_bytes() == b"old"
        assert set(tmp_path.iterdir()) == {source, target}

    def test_invalid(self, tmp_path):
        source = tmp_path / "input"
        source.write_bytes(b"new")
        target = tmp_path / "old"
        target.write_bytes(b"old")
        assert Destination.copy(source, target, None, 4) == "size_mismatch"
        assert target.read_bytes() == b"old"
        assert set(tmp_path.iterdir()) == {source, target}
