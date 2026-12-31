"""Tests for closed manifest objects and their field diagnostics."""

import pytest

from molhub.manifest_fields import InvalidManifest, _Fields


class TestFields:
    def test_unknown_field_names_the_object(self):
        with pytest.raises(InvalidManifest, match="demo has unsupported field 'extra'") as error:
            _Fields({"extra": True}, {"title"}, "demo")
        assert error.value.code == "invalid_manifest"

    def test_empty_text_requires_explicit_permission(self):
        fields = _Fields({"title": ""}, {"title"}, "demo")
        with pytest.raises(InvalidManifest, match="demo has an empty 'title'"):
            fields.text("title")
        assert fields.text("title", allow_empty=True) == ""

    def test_missing_text_is_required_even_when_empty_is_allowed(self):
        with pytest.raises(InvalidManifest, match="demo is missing required field 'title'"):
            _Fields({}, {"title"}, "demo").text("title", allow_empty=True)

    def test_missing_list_defaults_to_empty(self):
        assert _Fields({}, {"names"}, "demo").strings("names") == []

    @pytest.mark.parametrize("names", ["gap", [False], ["gap", "\ud800"]])
    def test_invalid_string_list(self, names):
        with pytest.raises(InvalidManifest, match="demo expects 'names' to be a list of strings"):
            _Fields({"names": names}, {"names"}, "demo").strings("names")
