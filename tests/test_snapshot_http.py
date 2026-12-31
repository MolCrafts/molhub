"""Bounded HTTP response handling without sockets."""

from unittest.mock import Mock

import pytest
import requests

from molhub.snapshot_errors import SnapshotError
from molhub.snapshot_http import SnapshotHTTP


class TestSnapshotHTTP:
    @pytest.mark.parametrize(
        ("length", "body", "code"),
        [
            ("129", b"", "registry_too_large"),
            (None, b"x" * 129, "registry_too_large"),
            ("128", b"x", "registry_truncated"),
        ],
    )
    def test_limits(self, length, body, code):
        response = requests.Response()
        response.status_code = 200
        response._content = body
        response._content_consumed = True
        if length:
            response.headers["Content-Length"] = length
        adapter = Mock()
        adapter.send.return_value = response
        with pytest.raises(SnapshotError, match=code):
            SnapshotHTTP(adapter=adapter).read("https://fixture.test", 128)

    def test_origin_redirect_and_timeout(self):
        adapter = Mock()
        http = SnapshotHTTP(adapter=adapter)
        with pytest.raises(SnapshotError, match="registry_http_error"):
            http.read("http://fixture.test")
        adapter.send.assert_not_called()
        response = requests.Response()
        response.status_code = 302
        response.headers["Location"] = "https://other.test/"
        response._content_consumed = True
        adapter.send.return_value = response
        with pytest.raises(SnapshotError, match="registry_http_error"):
            http.read("https://fixture.test/")
        adapter.send.assert_called_once()
        adapter.send.side_effect = requests.Timeout()
        with pytest.raises(SnapshotError, match="registry_timeout"):
            http.read("https://fixture.test/")

    def test_redirect_drops_validator_and_unsolicited_304_fails(self):
        adapter = Mock()
        redirect = requests.Response()
        redirect.status_code = 302
        redirect.headers["Location"] = "/second"
        redirect._content_consumed = True
        unchanged = requests.Response()
        unchanged.status_code = 304
        unchanged._content_consumed = True
        adapter.send.side_effect = [redirect, unchanged]
        with pytest.raises(SnapshotError, match="registry_http_error"):
            SnapshotHTTP(adapter=adapter).read("https://fixture.test/", etag='"old"')
        assert adapter.send.call_args_list[0].args[0].headers["If-None-Match"] == '"old"'
        assert "If-None-Match" not in adapter.send.call_args_list[1].args[0].headers
