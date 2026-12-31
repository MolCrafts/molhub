"""An interrupted or invalid copy never replaces a previous result."""

import pytest

from molhub.project.materialize import Destination


class TestDestination:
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
