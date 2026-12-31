"""Unavailable local metadata differs from an observed missing pin."""

from types import SimpleNamespace

import pytest

from molhub.project import ProjectError
from molhub.project.status import ProjectStatus


class TestProjectStatus:
    def test_unresolved(self):
        status = ProjectStatus(None)
        pin = "dataset:acme/a@1"
        intent = SimpleNamespace(selections={pin: None})
        unknown = status.compare(intent, None, None, None)
        assert unknown["unresolved"] == [pin] and unknown["missing"] == []
        assert unknown["added"] == [pin] and not unknown["lock_present"]
        local = status.compare(intent, None, lambda _: None, None)
        assert local["registry_available"] and local["missing"] == [pin]

    def test_invalid_lookup(self):
        intent = SimpleNamespace(selections={"dataset:acme/a@1": None})
        with pytest.raises(ProjectError, match="invalid_lock"):
            ProjectStatus(None).compare(intent, None, lambda _: {}, None)

    def test_stat_only_ignores_absence(self, tmp_path):
        from unittest.mock import Mock

        cache = Mock(root=tmp_path)
        target = tmp_path / "files" / "main"
        cache.path_for.return_value = target
        row = dict(
            coordinate="dataset:acme/a@1",
            selected_roles=["main"],
            manifest=dict(artifacts=[dict(role="main", size=3)]),
        )
        lock = SimpleNamespace(document={"registry": {"source_revision": None}, "artifacts": [row]})
        status = ProjectStatus(cache)
        assert status.compare(None, lock, None, None)["cache"] == [
            {"path": "files/main", "state": "missing"}
        ]
        target.parent.touch()
        with pytest.raises(ProjectError, match="project_io_error"):
            status.compare(None, lock, None, None)
