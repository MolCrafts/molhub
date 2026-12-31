"""RemoteFile — one downloadable file, as a driver reports it."""

from __future__ import annotations

from dataclasses import dataclass

from molhub.sources.errors import SourceError

__all__ = ["RemoteFile"]


@dataclass(frozen=True)
class RemoteFile:
    """A single file a driver resolved from a locator.

    Attributes:
        url: Direct URL the transfer will read.
        filename: Name the file has upstream, for progress output and logs.
        size: Byte count when upstream publishes one, else ``None``.
        upstream_digest: The digest upstream publishes, in ``algorithm:hex``
            form, when it publishes one. molhub verifies against the digest in
            the manifest, not this — this is kept for reconciling with upstream
            and is often a weaker algorithm (Zenodo and Figshare publish md5).
    """

    url: str
    filename: str
    size: int | None = None
    upstream_digest: str | None = None

    @staticmethod
    def require_size(value: object) -> int:
        """Return a declared byte count without coercing malformed evidence."""
        # JSON Schema treats 4.0 as an integer. Match Number.isSafeInteger
        # across SDKs and convert only after ruling out a fractional part.
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2**53:
            raise SourceError("Published size must be a positive integer below 2**53.")
        return value
