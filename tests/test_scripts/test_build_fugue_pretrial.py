"""``build_fugue_pretrial`` input gate: cached inputs need no ``--fetch``, absent ones do."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

from molhub.molhub import Molhub
from molhub.scripts.build_fugue_pretrial import _resolve_inputs
from molhub.sources.blobs import BlobStore


class _Hub:
    """Resolves any coordinate to a one-role manifest; fetch serves the blob path."""

    def __init__(self, blobs: BlobStore) -> None:
        self.blobs = blobs
        self.fetched: list[str] = []

    def resolve(self, coordinate: str):
        key = coordinate.replace(":", "/").replace("@", "/")
        artifact = SimpleNamespace(digest="sha256:00", size=123)
        return SimpleNamespace(
            coordinate=SimpleNamespace(cache_path=lambda: key),
            artifact=lambda role: artifact,
        )

    def fetch(self, coordinate: str, *, roles: list[str]) -> dict[str, Path]:
        self.fetched.append(coordinate)
        key = coordinate.replace(":", "/").replace("@", "/")
        return {roles[0]: self.blobs.path_for(f"{key}/{roles[0]}")}


def _cache(blobs: BlobStore, key: str) -> None:
    path = blobs.path_for(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")


class TestResolveInputs:
    def test_cached_inputs_resolve_without_fetch(self, tmp_path):
        blobs = BlobStore(tmp_path)
        _cache(blobs, "dataset/a/b/1/main")
        hub = _Hub(blobs)
        resolved = _resolve_inputs(
            cast(Molhub, hub), tmp_path, {"a": ("dataset:a/b@1", "main")}, fetch=False
        )
        assert resolved is not None
        paths, digests = resolved
        assert Path(paths["a"]).exists()
        assert digests["a"].startswith("dataset:a/b@1#main ")

    def test_absent_input_stops_without_fetch(self, tmp_path, capsys):
        hub = _Hub(BlobStore(tmp_path))
        assert (
            _resolve_inputs(
                cast(Molhub, hub), tmp_path, {"a": ("dataset:a/b@1", "main")}, fetch=False
            )
            is None
        )
        assert hub.fetched == []
        assert "--fetch" in capsys.readouterr().err

    def test_absent_input_is_fetched_with_fetch(self, tmp_path):
        hub = _Hub(BlobStore(tmp_path))
        assert _resolve_inputs(
            cast(Molhub, hub), tmp_path, {"a": ("dataset:a/b@1", "main")}, fetch=True
        )
        assert hub.fetched == ["dataset:a/b@1"]
