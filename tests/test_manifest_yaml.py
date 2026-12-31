"""Raw scalar interpretation at the manifest boundary."""

import pytest
import yaml

from molhub.manifest_yaml import ManifestLoader


class TestManifestLoader:
    def test_core_spellings(self):
        values = yaml.load(
            '[on, yes, NO, true, false, 012, 0o12, 1e-3, 2026-01-01, "1", 1:20, 1_000]',
            Loader=ManifestLoader,
        )
        assert values == [
            "on",
            "yes",
            "NO",
            True,
            False,
            12,
            10,
            0.001,
            "2026-01-01",
            "1",
            "1:20",
            "1_000",
        ]

    def test_duplicate_cannot_replace_invalid_profile(self):
        with pytest.raises(yaml.YAMLError, match="duplicate key 'profile'"):
            yaml.load("profile: null\nprofile: {}", Loader=ManifestLoader)

    def test_explicit_string_tag_and_merge_override(self):
        text = "base: &base {a: 0}\nvalues: {<<: *base, a: !!str 01}"
        assert yaml.load(text, Loader=ManifestLoader)["values"] == {"a": "01"}
