"""Tests for graph and atom target declarations."""

import pytest

from molhub.manifest_fields import InvalidManifest
from molhub.manifest_targets import TargetDeclaration


class TestTargetDeclaration:
    @pytest.mark.parametrize("data", [None, [], {"graph_level": "gap"}, {"atom_level": [1]}])
    def test_rejects_invalid_targets(self, data):
        with pytest.raises(InvalidManifest, match="targets"):
            TargetDeclaration.from_mapping(data)

    def test_absent_levels_are_empty(self):
        assert TargetDeclaration.from_mapping({"atom_level": ["x"]}) == TargetDeclaration(
            graph_level=(), atom_level=("x",)
        )

    @pytest.mark.parametrize(
        "targets", [False, [], {"atom_level": "NO"}, {"graph_level": [False]}, {"atom_level": None}]
    )
    def test_targets_must_be_arrays_of_strings(self, targets):
        with pytest.raises(InvalidManifest, match="targets"):
            TargetDeclaration.from_mapping(targets)
