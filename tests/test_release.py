"""LocalRelease: a local version resolves and fetches by coordinate, offline, once."""

from __future__ import annotations

import pytest

from molhub.molhub import Molhub
from molhub.release import LocalRelease
from molhub.sources.blobs import BlobStore
from molhub.sources.digest import Digest
from molhub.sources.fetcher import Fetcher

COORD = "model:molcrafts/fugue@0.0.1-pretrial"


@pytest.fixture
def files(tmp_path):
    weights = tmp_path / "out" / "fugue.pt"
    card = tmp_path / "out" / "card.json"
    weights.parent.mkdir()
    weights.write_bytes(b"\x00weights" * 100)
    card.write_text('{"step": 1}')
    return {"weights": weights, "card": card}


class TestLocalRelease:
    def test_fetch_by_coordinate_returns_the_bytes_offline(self, tmp_path, files):
        blobs = BlobStore(tmp_path / "home")
        manifest = LocalRelease(tmp_path / "registry", blobs).publish(
            COORD, files, title="Fugue pre-trial", formats={"weights": "torch-state-dict"}
        )
        assert manifest.artifact("weights").digest.matches(Digest.of_file(files["weights"]))
        hub = Molhub(tmp_path / "registry", fetcher=Fetcher(blobs=blobs))
        fetched = hub.fetch(COORD)
        assert fetched["weights"].read_bytes() == files["weights"].read_bytes()
        assert fetched["card"].read_text() == '{"step": 1}'
        assert files["weights"].exists()  # copied, not moved

    def test_a_version_is_never_overwritten(self, tmp_path, files):
        release = LocalRelease(tmp_path / "registry", BlobStore(tmp_path / "home"))
        release.publish(COORD, files, title="first")
        with pytest.raises(FileExistsError):
            release.publish(COORD, files, title="second")

    def test_empty_file_refused(self, tmp_path, files):
        files["card"].write_text("")
        with pytest.raises(FileNotFoundError):
            LocalRelease(tmp_path / "registry", BlobStore(tmp_path / "home")).publish(
                COORD, files, title="x"
            )
