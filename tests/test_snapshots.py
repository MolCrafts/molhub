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

    @pytest.mark.parametrize("operation", ["update", "rollback"])
    def test_selection_survives_switch(self, tmp_path, operation):
        store = Mock()
        http = Mock()
        first = Mock(registry={"a": 1}, metadata=Mock(revision="a" * 40))
        second = Mock(registry={"b": 2}, metadata=Mock(revision="b" * 40))
        store.current.return_value = first
        store.rollback.return_value = second
        store.publish.return_value = second
        http.read.side_effect = [Resource(b"b" * 40), Resource(b"{}")]
        snapshots = Snapshots(tmp_path, origin="https://example.test", store=store, http=http)
        captured = snapshots.selected
        getattr(snapshots, operation)("b" * 40)
        assert captured.registry is first.registry
        assert captured.revision == "a" * 40
        assert snapshots.local.registry is second.registry
        assert snapshots.local.revision == "b" * 40
        with pytest.raises(AttributeError):
            captured.registry = second.registry

    def test_missing_extensionless_path(self, tmp_path):
        with pytest.raises(SnapshotError, match="registry_source_missing"):
            Snapshots(tmp_path, tmp_path / "absent").status()

    @pytest.mark.parametrize("operation", ["update", "rollback"])
    def test_first_load_cannot_replace_published_generation(self, tmp_path, operation, monkeypatch):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event, Lock
        from unittest.mock import MagicMock

        ready, resume = Event(), Event()
        mutex = Lock()
        publication = MagicMock()
        publication.__enter__.side_effect = mutex.acquire
        publication.__exit__.side_effect = lambda *_: mutex.release()
        monkeypatch.setattr("molhub.snapshots.Lock", lambda: publication)

        def read_old():
            ready.set()
            assert resume.wait(5)
            return Mock(registry={"a": 1}, metadata=Mock(revision="a" * 40))

        store, http = Mock(), Mock()
        store.current.side_effect = read_old
        second = Mock(registry={"b": 2}, metadata=Mock(revision="b" * 40))
        store.rollback.return_value = store.publish.return_value = second
        http.read.side_effect = [Resource(b"b" * 40), Resource(b"{}")]
        snapshots = Snapshots(tmp_path, origin="https://example.test", store=store, http=http)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(lambda: snapshots.selected)
            try:
                assert ready.wait(5)
                assert getattr(snapshots, operation)("b" * 40)["revision"] == "b" * 40
                assert publication.__enter__.call_count == 1
            finally:
                resume.set()
            assert reader.result() is snapshots.local
        assert publication.__enter__.call_count == 2
        assert snapshots.selected.registry is second.registry
        assert snapshots.status()["revision"] == "b" * 40
        assert http.read.call_count == (2 if operation == "update" else 0)
