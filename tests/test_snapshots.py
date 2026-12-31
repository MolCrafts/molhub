"""Selection and validator scope with a fake distribution."""

import pickle
from datetime import UTC
from unittest.mock import Mock

import pytest

from molhub.snapshot_errors import SnapshotError
from molhub.snapshot_http import Resource
from molhub.snapshots import Snapshots


class TestSnapshots:
    def test_default_clock_survives_worker_serialization(self, tmp_path):
        snapshots = Snapshots(tmp_path, {"entries": []}, offline=True)
        restored = pickle.loads(pickle.dumps(snapshots))
        assert restored.clock().tzinfo is UTC
        assert restored.http.offline is True

    def test_precedence(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MOLHUB_REGISTRY_URL", "https://example.test/registry")
        monkeypatch.setenv("MOLHUB_REGISTRY_JSON", str(tmp_path / "missing.json"))
        path = tmp_path / "empty.json"
        path.write_text('{"entries":[]}')
        monkeypatch.setenv("MOLHUB_REGISTRY", str(path))
        assert Snapshots(tmp_path).status()["entry_count"] == 0
        monkeypatch.delenv("MOLHUB_REGISTRY")
        assert Snapshots(tmp_path, {"entries": []}).status()["source"] == "explicit"
        with pytest.raises(SnapshotError, match="registry_source_missing"):
            Snapshots(tmp_path).status()
        monkeypatch.delenv("MOLHUB_REGISTRY_JSON")
        http = Mock()
        http.read.return_value = Resource(path.read_bytes())
        snapshots = Snapshots(tmp_path, http=http)
        assert snapshots.status()["entry_count"] is None
        http.read.assert_not_called()
        assert len(snapshots.registry) == 0
        http.read.assert_called_once_with("https://example.test/registry")

    def test_origin_and_pin(self, tmp_path, monkeypatch):
        monkeypatch.setenv("MOLHUB_REGISTRY_ORIGIN", "https://env.test")
        http = Mock()
        http.read.return_value = Resource(b"b" * 40)
        snapshots = Snapshots(tmp_path, origin="https://sdk.test", http=http)
        with pytest.raises(SnapshotError, match="invalid_revision"):
            snapshots.update("../bad")
        http.read.assert_not_called()
        with pytest.raises(SnapshotError, match="revision_mismatch"):
            snapshots.update("a" * 40)
        http.read.assert_called_once_with(
            "https://sdk.test/snapshots/" + "a" * 40 + "/SOURCE_REVISION", 128
        )

    def test_failed_lazy_url_is_not_selected(self, tmp_path):
        http = Mock()
        http.read.side_effect = [SnapshotError("registry_http_error"), Resource(b'{"entries":[]}')]
        snapshots = Snapshots(tmp_path, "https://fixture.test/catalog", http=http)
        with pytest.raises(SnapshotError, match="registry_http_error"):
            len(snapshots.registry)
        assert snapshots.status()["entry_count"] is None
        assert http.read.call_count == 1
        assert len(snapshots.registry) == 0
        assert http.read.call_count == 2
