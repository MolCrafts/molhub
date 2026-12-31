"""Ordering uses decimal components without converting to machine integers."""

from molhub.family import ArtifactFamily


class TestArtifactFamily:
    def test_prefix_and_equivalent_spellings(self):
        huge = "9" * 5000
        group = ArtifactFamily.from_labels(
            "model:lab/a", ["v0.0", "0", "00", "V1", huge, "0" + huge]
        )
        assert [v.label for v in group.versions] == ["V1", "0", "00", "v0.0", "0" + huge, huge]
        assert [v.superseded for v in group.versions] == [False, True, True, True, False, False]
        assert group.head == huge
