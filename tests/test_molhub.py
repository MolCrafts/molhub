"""Tests for the Molhub facade.

The point of most of these is that Molhub *composes* — it must not resolve or
verify anything itself, or the digest guarantee would exist twice.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from molhub import Molhub
from molhub.coordinate import InvalidCoordinate
from molhub.registry import Registry, UnknownArtifact
from molhub.sources import AllLocatorsFailed, BlobStore, Drivers, Fetcher

from .conftest import MAIN_BODY, MAIN_MD5, SIDE_BODY
from .test_sources.conftest import FakeSource


@pytest.fixture
def hub(registry_dir, bodies, tmp_path):
    fake = FakeSource(bodies=bodies)
    fetcher = Fetcher(drivers=Drivers.of(fake), blobs=BlobStore(root=tmp_path / "home"))
    hub = Molhub(registry_dir, fetcher=fetcher)
    hub.source_stub = fake  # type: ignore[attr-defined]
    return hub


class TestResolve:
    def test_full_coordinate(self, hub):
        assert hub.resolve("dataset:molcrafts/qm9@v2").title.startswith("QM9")

    def test_shorthand(self, hub):
        assert hub.resolve("qm9@v2").coordinate.canonical == "dataset:molcrafts/qm9@v2"

    def test_malformed_coordinate(self, hub):
        with pytest.raises(InvalidCoordinate):
            hub.resolve("qm9")

    def test_unknown_coordinate(self, hub):
        with pytest.raises(UnknownArtifact):
            hub.resolve("qm9@v9")

    def test_resolve_does_not_download(self, hub):
        hub.resolve("qm9@v2")
        assert hub.source_stub.network_calls == 0


class TestFetch:
    def test_returns_every_role(self, hub):
        assert set(hub.fetch("qm9@v2")) == {"main", "exclude"}

    def test_contents_are_correct(self, hub):
        paths = hub.fetch("qm9@v2")
        assert paths["main"].read_bytes() == MAIN_BODY
        assert paths["exclude"].read_bytes() == SIDE_BODY

    def test_roles_can_be_narrowed(self, hub):
        assert set(hub.fetch("qm9@v2", roles=["main"])) == {"main"}

    def test_narrowing_avoids_the_other_transfer(self, hub):
        hub.fetch("qm9@v2", roles=["main"])
        assert hub.source_stub.network_calls == 1

    def test_unknown_role(self, hub):
        with pytest.raises(KeyError, match="nope"):
            hub.fetch("qm9@v2", roles=["nope"])

    def test_second_fetch_uses_the_cache(self, hub):
        first = hub.fetch("qm9@v2")
        calls = hub.source_stub.network_calls
        assert hub.fetch("qm9@v2") == first
        assert hub.source_stub.network_calls == calls

    def test_files_land_under_their_coordinate(self, hub, tmp_path):
        # The exact relative path, not a substring. CLAUDE.md freezes this
        # layout because the TypeScript client reads the same directory on the
        # same machine; a substring check passed happily while kind and
        # namespace were collapsed into one `dataset_molcrafts` segment.
        path = hub.fetch("qm9@v2")["main"]
        relative = path.relative_to(tmp_path / "home")
        assert relative == Path("files/dataset/molcrafts/qm9@v2/main")


class TestFetchDelegatesVerification:
    """If Molhub checked digests itself, the rule would have two homes."""

    def test_passes_role_metadata_to_fetcher(self, registry_dir, tmp_path):
        from unittest.mock import Mock

        fetcher = Mock(spec=Fetcher)
        fetcher.blobs.root = tmp_path
        fetcher.fetch.return_value = tmp_path / "main"
        hub = Molhub(registry_dir, fetcher=fetcher)
        hub.fetch("qm9@v2", roles=["main"])
        artifact = hub.resolve("qm9@v2").artifact("main")
        fetcher.fetch.assert_called_once_with(
            artifact.locators,
            "dataset/molcrafts/qm9@v2/main",
            digest=artifact.digest,
            size=19,
            offline=False,
        )

    def test_wrong_bytes_are_rejected(self, registry_dir, tmp_path):
        fake = FakeSource(bodies={"main": b"tampered", "main-backup": b"still wrong"})
        hub = Molhub(
            registry_dir,
            fetcher=Fetcher(drivers=Drivers.of(fake), blobs=BlobStore(root=tmp_path / "home")),
        )
        with pytest.raises(AllLocatorsFailed):
            hub.fetch("qm9@v2", roles=["main"])

    def test_wrong_bytes_are_not_stored(self, registry_dir, tmp_path):
        home = tmp_path / "home"
        fake = FakeSource(bodies={"main": b"tampered", "main-backup": b"still wrong"})
        hub = Molhub(
            registry_dir, fetcher=Fetcher(drivers=Drivers.of(fake), blobs=BlobStore(root=home))
        )
        with pytest.raises(AllLocatorsFailed):
            hub.fetch("qm9@v2", roles=["main"])
        assert [p for p in home.rglob("*") if p.is_file()] == []

    def test_falls_through_to_the_backup_locator(self, registry_dir, tmp_path):
        fake = FakeSource(bodies={"main": b"tampered", "main-backup": MAIN_BODY})
        hub = Molhub(
            registry_dir,
            fetcher=Fetcher(drivers=Drivers.of(fake), blobs=BlobStore(root=tmp_path / "home")),
        )
        assert hub.fetch("qm9@v2", roles=["main"])["main"].read_bytes() == MAIN_BODY


class TestSearch:
    def test_finds_by_query(self, hub):
        assert hub.search(query="qm9")

    def test_filters_by_kind(self, hub):
        assert hub.search(kind="model") == []

    def test_len_reports_the_registry_size(self, hub):
        assert len(hub) == 1

    def test_repr_is_informative(self, hub):
        assert "1 artifacts" in repr(hub)


class TestExtensibility:
    def test_a_new_manifest_needs_no_source_change(self, bodies, tmp_path):
        """A caller can hand a Registry extra Manifests without editing the package."""
        from molhub.coordinate import Coordinate
        from molhub.dataset.qm9 import MANIFEST as QM9
        from molhub.manifest import Artifact, Manifest
        from molhub.registry import Registry
        from molhub.sources import Digest, Locator

        extra = Manifest(
            coordinate=Coordinate.parse("dataset:someone-else/mydata@1"),
            title="extra",
            artifacts={
                "main": Artifact(
                    role="main",
                    filename="extra.bin",
                    locators=(Locator.parse("fake://main"), Locator.parse("fake://main-backup")),
                    digest=Digest.parse(f"md5:{MAIN_MD5}"),
                    size=len(MAIN_BODY),
                )
            },
        )
        registry = Registry(
            {
                QM9.coordinate.canonical: QM9,
                extra.coordinate.canonical: extra,
            }
        )
        fake = FakeSource(bodies=bodies)
        hub = Molhub(
            registry,
            fetcher=Fetcher(drivers=Drivers.of(fake), blobs=BlobStore(root=tmp_path / "home")),
        )
        assert hub.resolve("dataset:someone-else/mydata@1").coordinate.name == "mydata"
        assert hub.fetch("dataset:someone-else/mydata@1", roles=["main"])["main"].exists()


class TestFamilyNavigation:
    def test_access_exposes_the_injected_registry_without_fetching(self, tmp_path):
        registry = Mock(spec=Registry)
        fetcher = Mock()
        fetcher.blobs.root = tmp_path
        hub = Molhub(registry, fetcher=fetcher)
        assert hub.registry is registry
        fetcher.fetch.assert_not_called()
