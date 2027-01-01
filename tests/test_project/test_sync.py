"""Preflight and progress need no source driver or registry."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from molhub.project.manifest import ProjectError
from molhub.project.sync import SyncPlan
from molhub.sources.errors import AllLocatorsFailed


class TestSyncPlan:
    @pytest.fixture
    def selection(self, tmp_path):
        store = Mock(root=tmp_path)
        store.path_for.side_effect = lambda key: tmp_path / "files" / key
        files = [dict(role=r, size=4, locators=["dummy://" + r]) for r in ("a", "b", "unused")]
        row = dict(
            coordinate="dataset:org/demo@1",
            selected_roles=["a", "b"],
            manifest=dict(artifacts=files),
        )
        return SyncPlan(SimpleNamespace(document={"artifacts": [row]}), store), Mock(blobs=store)

    def test_progress_survives_failure(self, selection):
        plan, fetcher = selection

        def transfer(locators, key, **kwargs):
            if key.endswith("/a"):
                raise AllLocatorsFailed([])

        fetcher.fetch.side_effect = transfer
        done = []
        rows = plan.sync(fetcher=fetcher, progress=done.append)
        assert [r["state"] for r in rows] == ["all_locators_failed", "verified"]
        assert sorted(done, key=lambda r: r["role"]) == rows
        assert fetcher.fetch.call_count == 2

    @pytest.mark.parametrize("cold", [None, b"short"])
    def test_blocked_staging_reuses_only_verified_roles(self, selection, tmp_path, cold):
        plan, fetcher = selection
        staging = tmp_path / "tmp"
        staging.write_bytes(b"stale")
        warm, other = [tmp_path / row["path"] for row in plan.plan()]
        warm.parent.mkdir(parents=True)
        warm.write_bytes(b"warm")
        if cold is not None:
            other.write_bytes(cold)
        done = []
        target = tmp_path / "out"
        rows = plan.sync(fetcher=fetcher, into=target, progress=done.append)
        assert [row["state"] for row in rows] == ["verified", "project_io_error"]
        assert sorted(done, key=lambda row: row["role"]) == rows
        fetcher.fetch.assert_not_called()
        assert (target / "dataset/org/demo@1/a").read_bytes() == b"warm"
        assert not (target / "dataset/org/demo@1/b").exists()
        assert staging.read_bytes() == b"stale"
        expected = "missing" if cold is None else "size_mismatch"
        assert [row["state"] for row in plan.verify()] == ["verified", expected]
        assert plan.sync(offline=True) == plan.verify()

    def test_preflight_last_target(self, selection, tmp_path):
        plan, fetcher = selection
        target = tmp_path / "out/dataset/org/demo@1/b"
        target.parent.mkdir(parents=True)
        target.with_name("a").mkdir()
        target.symlink_to(tmp_path / "absent")
        with pytest.raises(ProjectError, match="unsafe_destination"):
            plan.sync(fetcher=fetcher, into=tmp_path / "out")
        fetcher.fetch.assert_not_called()
        assert not (tmp_path / "files").exists()
