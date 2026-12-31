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

    def test_tagged_integer_uses_decimal(self):
        assert yaml.load("!!int 012", Loader=ManifestLoader) == 12

    def test_reusing_an_overridden_alias_keeps_explicit_keys_distinct(self):
        text = """
        a: &a {value: 1, inherited: yes}
        b: &b {<<: *a, value: 2}
        c: {<<: *b, value: 3}
        d: {<<: *b}
        """
        data = yaml.load(text, Loader=ManifestLoader)
        assert [item["value"] for item in data.values()] == [1, 2, 3, 2]
        assert all(item["inherited"] == "yes" for item in data.values())

    def test_duplicate_override_is_rejected(self):
        with pytest.raises(yaml.YAMLError, match="duplicate key 'role'"):
            yaml.load("a: &a {role: a}\nb: {<<: *a, role: b, role: c}", Loader=ManifestLoader)

    def test_overflowing_integer_is_not_a_label(self):
        with pytest.raises(yaml.YAMLError, match="overflow"):
            yaml.load("9" * 400, Loader=ManifestLoader)
