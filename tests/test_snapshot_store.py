"""The active pointer is the only commit point."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from molhub.snapshot_errors import SnapshotError
from molhub.snapshot_store import Metadata, SnapshotStore

RAW = json.dumps(
    yaml.safe_load(
        (Path(__file__).parents[1] / "spec/conformance/vectors/registry.yaml").read_text()
    )["registry"]
).encode()
A = Metadata(
    "a" * 40,
    "https://fixture.test/a",
    "2026-01-01",
    None,
    None,
    None,
    None,
    "https://molcrafts.org/schema/molhub/registry/1",
)
B = Metadata(
    "b" * 40,
    "https://fixture.test/b",
    "2026-01-02",
    None,
    None,
    None,
    None,
    "https://molcrafts.org/schema/molhub/registry/1",
)


class TestSnapshotStore:
    @pytest.mark.parametrize("after", [False, True])
    @pytest.mark.parametrize("first", [False, True])
    def test_interruption(self, tmp_path, monkeypatch, after, first):
        store = SnapshotStore(tmp_path)
        if not first:
            store.publish(RAW, A)
        replace = os.replace

        def interrupt(src, dst):
            if after:
                replace(src, dst)
            raise OSError("crash")

        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", interrupt)
            with pytest.raises(SnapshotError, match="registry_store_error"):
                store.publish(RAW, B)
        current = store.current()
        if after:
            assert current.metadata == B
            store.publish(RAW, A)
            assert store.rollback(B.revision).metadata == B
        else:
            assert current is None if first else current.metadata == A
            with pytest.raises(SnapshotError, match="revision_not_found"):
                store.rollback(B.revision)

    def test_concurrent_and_conflicting_bytes(self, tmp_path):
        store = SnapshotStore(tmp_path)
        with ThreadPoolExecutor(3) as pool:
            assert [s.metadata for s in pool.map(lambda m: store.publish(RAW, m), [A, B, A])] == [
                A,
                B,
                A,
            ]
        assert store.current().metadata in (A, B)
        for meta in (A, B):
            assert store.rollback(meta.revision).metadata == meta
        with pytest.raises(SnapshotError, match="revision_mismatch"):
            store.publish(RAW + b" ", A)
        assert store.current().metadata == B
        (tmp_path / "current.json").write_bytes(b"broken")
        assert store.rollback(A.revision).metadata == A
