"""Published byte counts on resolved files."""

import pytest

from molhub.sources.errors import SourceError
from molhub.sources.remote import RemoteFile


class TestRemoteFile:
    @pytest.mark.parametrize("value", [4, 4096.0, 2**53 - 1, float(2**53 - 1)])
    def test_positive_size_is_preserved(self, value):
        size = RemoteFile.require_size(value)
        assert type(size) is int
        assert size == value

    @pytest.mark.parametrize(
        "value",
        [
            True,
            4.9,
            "4",
            None,
            0,
            -1,
            float("inf"),
            float("-inf"),
            float("nan"),
            2**53,
            2**53 + 1,
            float(2**53),
        ],
    )
    def test_invalid_count_is_not_coerced(self, value):
        with pytest.raises(SourceError, match="positive integer"):
            RemoteFile.require_size(value)
