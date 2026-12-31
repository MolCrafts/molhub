"""Compare evidence without treating whitespace as absence."""

import pytest

from molhub.comparison import MetadataChange, VersionComparison
from molhub.manifest import InvalidManifest


class TestVersionComparison:
    def test_targets_keep_order_and_labels_keep_spaces(self):
        entry = {
            "coordinate": "dataset:lab/a@1",
            "title": "A",
            "license": "",
            "description": "",
            "doi": None,
            "targets": {"graph_level": ["a", "b"], "atom_level": []},
            "artifacts": [],
        }
        other = {
            **entry,
            "coordinate": "dataset:lab/a@2",
            "description": None,
            "license": " ",
            "targets": {"graph_level": ["b", "a"], "atom_level": []},
        }
        assert VersionComparison.between(entry, other).changes == [
            MetadataChange(["license"], "added", None, " "),
            MetadataChange(["targets", "graph_level"], "changed", ["a", "b"], ["b", "a"]),
        ]

    @pytest.mark.parametrize("side", [0, 1])
    def test_duplicate_roles_cannot_hide_a_change(self, side):
        entries = [
            dict(
                coordinate=f"model:lab/a@{i}",
                title="A",
                description=None,
                license=None,
                doi=None,
                targets={"graph_level": [], "atom_level": []},
                artifacts=[],
            )
            for i in range(2)
        ]
        entries[side]["artifacts"] = [{"role": "main", "filename": name} for name in ("a", "b")]
        with pytest.raises(InvalidManifest, match="main"):
            VersionComparison.between(*entries)
