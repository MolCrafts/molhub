"""Tests for individual artifact declarations."""

from __future__ import annotations

import pytest

from molhub.manifest_artifact import Artifact
from molhub.manifest_fields import InvalidManifest

from .conftest import MAIN_MD5


class TestArtifactCrossCheck:
    """An artifact must record at least one thing to check a transfer against.

    Neither field is required on its own: a platform may publish no checksum,
    and molhub never computes one of its own. But an artifact carrying neither
    leaves a completed download with nothing at all to be compared to. A
    ``size`` comes from a HEAD request's content-length, so requiring one of
    the two never forces the registry to haul an artifact in order to list it.
    """

    def _artifact(self, **extra) -> Artifact:
        entry = {"role": "main", "filename": "qm9.tar.bz2", "locators": ["fake://main"]}
        return Artifact.from_mapping({**entry, **extra}, where="manifest")

    @pytest.mark.parametrize("role", [2, True, ["main"], "\ud800"])
    def test_invalid_role(self, role):
        with pytest.raises(InvalidManifest, match="role"):
            self._artifact(role=role, size=1)

    @pytest.mark.parametrize("size", ["6 KB", "6", True, 1.5, None])
    def test_invalid_size(self, size):
        with pytest.raises(InvalidManifest, match="size"):
            self._artifact(size=size, digest=f"md5:{MAIN_MD5}")

    def test_a_digest_alone_is_enough(self):
        artifact = self._artifact(digest=f"md5:{MAIN_MD5}")
        assert artifact.digest.hexdigest == MAIN_MD5
        assert artifact.size is None

    def test_a_size_alone_is_enough(self):
        """Platforms publishing no checksum stay describable; molhub does not
        invent one, and a HEAD request answers for size without downloading."""
        artifact = self._artifact(size=19)
        assert artifact.digest is None
        assert artifact.size == 19

    def test_both_together_are_accepted(self):
        artifact = self._artifact(digest=f"md5:{MAIN_MD5}", size=19)
        assert artifact.digest.hexdigest == MAIN_MD5
        assert artifact.size == 19

    def test_integral_float_is_normalized_to_int(self):
        size = self._artifact(size=4096.0).size
        assert type(size) is int
        assert size == 4096

    @pytest.mark.parametrize("size", [True, "4", 4.9, None, float("inf"), float("nan"), 2**53])
    def test_bad_size_is_not_coerced_or_ignored(self, size):
        with pytest.raises(InvalidManifest, match="size"):
            self._artifact(size=size, digest=f"md5:{MAIN_MD5}")

    @pytest.mark.parametrize("digest", ["", None, False, f"MD5:{MAIN_MD5}"])
    def test_invalid_digest_is_not_omission(self, digest):
        with pytest.raises(InvalidManifest, match="digest"):
            self._artifact(size=19, digest=digest)

    def test_a_zero_size_is_refused(self):
        """`size: 0` would satisfy the cross-check rule while checking nothing.

        This repo's own history is a 202 response with an empty body cached as
        a valid exclusion list. Since a size may be the only cross-check an
        artifact carries, `size: 0` would let that exact empty download verify
        as correct — the wire failure reintroduced through the registry.
        """
        with pytest.raises(InvalidManifest) as error:
            self._artifact(size=0)
        assert "failed transfer" in str(error.value)

    def test_a_zero_size_is_refused_even_alongside_a_digest(self):
        """The digest does not launder it: a declared size must still be real."""
        with pytest.raises(InvalidManifest):
            self._artifact(digest=f"md5:{MAIN_MD5}", size=0)

    def test_a_negative_size_is_refused(self):
        with pytest.raises(InvalidManifest):
            self._artifact(size=-1)

    def test_neither_is_refused(self):
        with pytest.raises(InvalidManifest, match="neither a digest nor a size"):
            self._artifact()

    def test_display_label_is_not_a_format_identifier(self):
        with pytest.raises(InvalidManifest, match="stable lowercase identifier"):
            self._artifact(size=19, format="Extended XYZ")

    def test_media_type_has_no_response_parameters(self):
        with pytest.raises(InvalidManifest, match="without response parameters"):
            self._artifact(size=19, media_type="text/csv; charset=utf-8")

    def test_the_refusal_names_the_artifact_and_the_way_out(self):
        """The message is the deliverable a contributor actually reads."""
        with pytest.raises(InvalidManifest) as caught:
            self._artifact()
        message = str(caught.value)
        assert "'main'" in message
        assert "HEAD" in message

    @pytest.mark.parametrize("key", ["filename", "role", "format", "media_type", "digest"])
    def test_non_string_artifact_fields(self, key):
        data = dict(role="main", filename="a", size=12, locators=["fake://a"])
        data[key] = 0
        with pytest.raises(InvalidManifest, match=key):
            Artifact.from_mapping(data, where="test")

    @pytest.mark.parametrize("size", [True, "12", 1.2])
    def test_size_must_be_integral_number(self, size):
        data = dict(role="main", filename="a", size=size, locators=["fake://a"])
        with pytest.raises(InvalidManifest, match="size"):
            Artifact.from_mapping(data, where="test")
