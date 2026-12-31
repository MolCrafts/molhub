"""Unavailable local metadata differs from an observed missing pin."""

from types import SimpleNamespace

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
