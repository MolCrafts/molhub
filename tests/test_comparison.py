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

    def test_nested_evidence_is_detached_and_boolean_is_not_a_number(self):
        entry = dict(
            coordinate="model:lab/a@1",
            title="A",
            license=None,
            description=None,
            doi=None,
            targets={"graph_level": [], "atom_level": []},
            artifacts=[],
        )
        left = {"hyperparameters": {"flag": False}, "inputs": [{"name": "old"}]}
        right = {"inputs": [{"name": "new"}], "hyperparameters": {"flag": 0}}
        flag, inputs = VersionComparison.between(
            dict(entry, profile=left), dict(entry, profile=right)
        ).changes
        assert flag.path == ["profile", "hyperparameters", "flag"]
        assert flag.before is False and type(flag.after) is int and flag.after == 0
        inputs.before[0]["name"] = inputs.after[0]["name"] = "mutation"
        assert left["inputs"][0]["name"] == "old"
        assert right["inputs"][0]["name"] == "new"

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
