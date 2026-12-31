"""Bounded HTTP reads for registry documents and revision declarations."""

import os
import re
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter

from molhub.registry import JSON_LIMIT
from molhub.snapshot_errors import SnapshotError


@dataclass(frozen=True)
class Resource:
    """Bytes and validators belonging to a single resource."""

    body: bytes | None
    etag: str | None = None
    modified: str | None = None

    @staticmethod
    def revision(value: str) -> str:
        if not re.fullmatch("[a-f0-9]{40}", value):
            raise SnapshotError("invalid_revision")
        return value

    def commit(self) -> str:
        try:
            text = (self.body or b"").decode("ascii")
            return self.revision(re.sub(r"\r?\n\Z", "", text))
        except UnicodeError as exc:
            raise SnapshotError("invalid_revision") from exc


class SnapshotHTTP:
    """Read only successful responses, following up to three same-origin redirects."""

    def __init__(self, offline: bool = False, adapter: HTTPAdapter | None = None):
        self.offline = offline
        self.adapter = adapter or HTTPAdapter()

    def read(
        self,
        url: str,
        limit: int = JSON_LIMIT,
        *,
        etag: str | None = None,
        modified: str | None = None,
    ) -> Resource:
        if self.offline or os.getenv("MOLHUB_OFFLINE") == "1":
            raise SnapshotError("offline_registry")
        headers = {"Accept-Encoding": "identity"}
        if etag:
            headers["If-None-Match"] = etag
        elif modified:
            headers["If-Modified-Since"] = modified
        try:
            origin = urlsplit(url)
            if not origin.hostname or not (
                origin.scheme == "https"
                or (
                    origin.scheme == "http" and origin.hostname in {"127.0.0.1", "localhost", "::1"}
                )
            ):
                raise SnapshotError("registry_http_error", "Expected HTTPS or loopback HTTP")
            deadline = monotonic() + 30
            for hop in range(4):
                # Session.send consumes redirect bodies even with allow_redirects=False.
                request = requests.Request("GET", url, headers=headers).prepare()
                target = urlsplit(request.url)
                if target.username is not None or (target.scheme, target.hostname, target.port) != (
                    origin.scheme,
                    origin.hostname,
                    origin.port,
                ):
                    raise SnapshotError("registry_http_error", "Unsafe redirect")
                with self.adapter.send(request, stream=True, timeout=(5, 10)) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers["Location"])
                        headers = {"Accept-Encoding": "identity"}
                        continue
                    if response.status_code == 304 and hop == 0 and (etag or modified):
                        return Resource(None)
                    if response.status_code != 200:
                        raise SnapshotError("registry_http_error", f"HTTP {response.status_code}")
                    length = int(response.headers.get("Content-Length", -1))
                    if length > limit:
                        raise SnapshotError("registry_too_large")
                    data = bytearray()
                    for chunk in response.iter_content(min(limit + 1, 65536)):
                        if monotonic() > deadline:
                            raise SnapshotError("registry_timeout")
                        if len(data) + len(chunk) > limit:
                            raise SnapshotError("registry_too_large")
                        data.extend(chunk)
                    if (
                        length >= 0
                        and response.headers.get("Content-Encoding", "identity") == "identity"
                        and len(data) != length
                    ):
                        raise SnapshotError("registry_truncated")
                    return Resource(
                        bytes(data),
                        response.headers.get("ETag") if hop == 0 else None,
                        response.headers.get("Last-Modified") if hop == 0 else None,
                    )
        except requests.Timeout as exc:
            raise SnapshotError("registry_timeout") from exc
        except requests.ConnectionError as exc:
            if "timed out" in str(exc).lower():
                raise SnapshotError("registry_timeout") from exc
            raise SnapshotError("registry_http_error") from exc
        except requests.exceptions.ChunkedEncodingError as exc:
            raise SnapshotError("registry_truncated") from exc
        except (requests.RequestException, ValueError) as exc:
            raise SnapshotError("registry_http_error") from exc
        raise SnapshotError("registry_http_error", "Too many redirects")
