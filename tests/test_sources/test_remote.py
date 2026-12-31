"""Published byte counts on resolved files."""

import pytest

from molhub.sources.errors import SourceError
from molhub.sources.remote import RemoteFile


class TestRemoteFile:
    def test_positive_size_is_preserved(self):
        assert RemoteFile.require_size(4) == 4

    @pytest.mark.parametrize("value", [True, 4.9, "4", None, 0, -1])
    def test_invalid_count_is_not_coerced(self, value):
        with pytest.raises(SourceError, match="positive integer"):
            RemoteFile.require_size(value)
