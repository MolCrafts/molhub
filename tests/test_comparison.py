"""Compare evidence without treating whitespace as absence."""

from molhub.comparison import MetadataChange, VersionComparison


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
