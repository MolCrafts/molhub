"""Ordered fallback with size and optional published-digest checks.

Each driver owns transport framing and status checks. The fetcher validates
the completed temporary file against published metadata before promotion.
A failed check discards that transfer and moves on to the next mirror.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from stat import S_ISREG

from molhub.snapshot_errors import SnapshotError
from molhub.sources.blobs import BlobStore
from molhub.sources.digest import Digest
from molhub.sources.drivers import Drivers
from molhub.sources.errors import AllLocatorsFailed, DigestMismatch, InvalidDigest, SourceError
from molhub.sources.locator import Locator
from molhub.sources.remote import RemoteFile

__all__ = ["Fetcher"]


class Fetcher:
    """Retrieves artifact bytes into the local cache.

    Args:
        drivers: Drivers to resolve locators with. Defaults to
            :meth:`Drivers.discover`.
        blobs: Where fetched bytes land. Defaults to :class:`BlobStore`,
            rooted at ``config.home_dir``.
    """

    def __init__(
        self,
        *,
        drivers: Drivers | None = None,
        blobs: BlobStore | None = None,
    ) -> None:
        self._drivers = drivers or Drivers.discover()
        self._blobs = blobs or BlobStore()

    @property
    def blobs(self) -> BlobStore:
        """The store fetched bytes are written to."""
        return self._blobs

    def fetch(
        self,
        locators: Sequence[str | Locator],
        key: str,
        *,
        digest: Digest | str | None = None,
        offline: bool = False,
        size: int | float | None = None,
    ) -> Path:
        """Return a local path holding the artifact's bytes.

        Tries each locator in order and returns as soon as one succeeds. A file
        already in the cache matching the evidence needs no network
        access.

        Args:
            offline: Refuse misses before resolving any source. MOLHUB_OFFLINE=1 also applies.
            locators: Candidate sources, most-preferred first. Resolution trims
                outer whitespace. Failures retain the original spelling.
            key: Cache key identifying this file — in practice a coordinate
                plus a role, so re-fetching the same manifest entry is free.
            digest: The platform's published digest for this file, if it
                publishes one. When given, transferred bytes must match it;
                when omitted, no digest check happens.
            size: Published integral byte count, if known. A download must be nonempty
                and match both this count and any size reported by the driver.

        Returns:
            Path to the cached file.

        Raises:
            SourceError: If a supplied size or digest is malformed.
            AllLocatorsFailed: If no locator produced a usable file. The
                message carries every locator with its own reason.
        """
        if size is not None:
            size = RemoteFile.require_size(size)
        if digest is not None and not isinstance(digest, (Digest, str)):
            raise InvalidDigest("Expected a digest or an algorithm:hex string.")
        expected = Digest.parse(digest) if isinstance(digest, str) else digest
        cached = self._blobs.path_for(key)
        if self.verify(cached, expected, size) == "verified":
            return cached
        if offline or os.getenv("MOLHUB_OFFLINE") == "1":
            raise SnapshotError("offline_artifact", key)

        reasons: list[tuple[str, BaseException]] = []
        for candidate in locators:
            try:
                locator = Locator.parse(str(candidate).strip())
                return self._fetch_one(locator, key, expected, size)
            except (SourceError, OSError) as error:
                reasons.append((str(candidate), error))
        raise AllLocatorsFailed(reasons)

    @staticmethod
    def verify(path: Path, digest: Digest | None, size: int | None) -> str:
        """Check a regular file against every supplied fact without contacting a source."""
        try:
            info = path.stat()
            if not S_ISREG(info.st_mode):
                raise OSError("Expected a regular file")
            received = info.st_size
            if not received or size is not None and received != size:
                return "size_mismatch"
            if digest and not Digest.of_file(path, algorithm=digest.algorithm).matches(digest):
                return "digest_mismatch"
        except FileNotFoundError:
            return "missing"
        return "verified"

    def _fetch_one(
        self, locator: Locator, key: str, expected: Digest | None, size: int | None = None
    ) -> Path:
        """Resolve, transfer, optionally verify, and store one locator's bytes."""
        driver = self._drivers.for_scheme(locator.scheme)
        remotes = driver.resolve(locator)
        if not remotes:
            raise SourceError(f"{locator} resolved to no files.")

        remote = remotes[0]
        if remote.size is not None:
            RemoteFile.require_size(remote.size)
        partial = self._blobs.temp_path(key)
        partial.parent.mkdir(parents=True, exist_ok=True)
        try:
            driver.fetch(remote, partial)
            received = partial.stat().st_size
            if received == 0:
                raise SourceError("Empty download.")
            for declared in (size, remote.size):
                if declared is not None and received != declared:
                    raise SourceError(f"Received {received} bytes, expected {declared}.")
            if expected is not None:
                actual = Digest.of_file(partial, algorithm=expected.algorithm)
                if not actual.matches(expected):
                    raise DigestMismatch(
                        f"{locator} served a file whose {expected.algorithm} is "
                        f"{actual.hexdigest}, but the manifest names the version with "
                        f"{expected.hexdigest}. Upstream changed — update the manifest "
                        "rather than this mirror."
                    )
            return self._blobs.put(partial, key)
        finally:
            partial.unlink(missing_ok=True)
