"""Transport layer — resolve a locator, fetch its bytes, file them on disk.

Drivers check response status and stream to a temporary file. Before atomic
rename, the fetcher checks that the download is nonempty, matches every
declared byte count and passes any published digest check.

This package knows about bytes and nothing else: it does not parse content, does
not build :class:`molpy.Frame` objects, and does not understand molhub
coordinates. Datasets, models, and plugins are indistinguishable here.

Supporting a new hosting platform means implementing
:class:`~molhub.sources.source.Source` and registering it — no molhub source
file changes::

    from molhub.sources import Digest, Drivers, Fetcher

    fetcher = Fetcher(drivers=Drivers.discover().with_driver(MySource()))
    path = fetcher.fetch(
        ["zenodo://14980914/data.csv", "https://mirror.example.org/data.csv"],
        "dataset/molcrafts/polymer-tg@v1/main",
        digest=Digest.parse("md5:ce2c7b2a879450cbbfff4d7ccea648f9"),
    )

The second argument is the cache key: where the bytes are filed once they
arrive. Supply ``size`` and ``digest`` when published. Both are optional.
"""

from molhub.sources.blobs import BlobStore
from molhub.sources.digest import Digest, Sha256Stream
from molhub.sources.drivers import (
    Drivers,
    FigshareSource,
    HttpsSource,
    HuggingFaceSource,
    MolHubSource,
    ZenodoSource,
)
from molhub.sources.errors import (
    AllLocatorsFailed,
    BadStatus,
    DigestMismatch,
    InvalidDigest,
    InvalidLocator,
    SourceError,
    UnknownScheme,
)
from molhub.sources.fetcher import Fetcher
from molhub.sources.locator import Locator
from molhub.sources.publication import Publication
from molhub.sources.remote import RemoteFile
from molhub.sources.source import FileTransfer, PublishingSource, Source

__all__ = [
    "Locator",
    "Digest",
    "Sha256Stream",
    "RemoteFile",
    "FileTransfer",
    "Source",
    "PublishingSource",
    "Publication",
    "Drivers",
    "BlobStore",
    "Fetcher",
    "HttpsSource",
    "ZenodoSource",
    "FigshareSource",
    "HuggingFaceSource",
    "MolHubSource",
    "SourceError",
    "InvalidLocator",
    "InvalidDigest",
    "UnknownScheme",
    "BadStatus",
    "DigestMismatch",
    "AllLocatorsFailed",
]
