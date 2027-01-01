"""MolHub — name an artifact, fetch its bytes, or construct its type.

Primitive (a dataset is a class)::

    from molhub.dataset import QM9

    ds = QM9().load()
    frames = ds[0]                # Sequence[Frame]

Package verbs, distinguished only by the name you pass::

    import molhub as mh

    mh.search(query="themol")
    mh.fetch("qm9")
    mh.load("themol/mbis")
    mh.artifacts("qm9")
    mh.snapshot()

``load`` / ``fetch`` / ``search`` do not care whether the name is a
dataset, a model, or a plugin — the coordinate does. There is no
``load_dataset`` factory.

Splitting is :class:`~molhub.dataset.protocol.SubsetDataset`, like PyTorch.
"""

from pathlib import Path

from molhub._version import __version__
from molhub.comparison import FamilyMismatch, MetadataChange, VersionComparison
from molhub.coordinate import InvalidCoordinate
from molhub.dataset.definition import UnknownDataset
from molhub.dataset.protocol import SubsetDataset, assignment
from molhub.family import ArtifactFamily, FamilyVersion
from molhub.loader import (
    AllLocatorsFailed,
    AmbiguousRevision,
    SplitProvenanceMismatch,
    SplitTableUnavailable,
    UnknownRecordKey,
    UnknownSplit,
    UnroutableUnitError,
    UnsupportedRecordError,
    load,
    prepare,
)
from molhub.manifest import Artifact, Manifest
from molhub.molhub import Molhub
from molhub.profiles import (
    DatasetProfile,
    Evaluation,
    ModelDeclaration,
    ModelProfile,
    PluginProfile,
    Profile,
)
from molhub.project import ProjectError, ProjectFile, ProjectLock, ProjectLocker, ProjectManifest
from molhub.project.citation import ProjectCitation
from molhub.project.sync import SyncPlan
from molhub.registry import Registry, UnknownArtifact
from molhub.snapshot_errors import SnapshotError

__all__ = [
    "__version__",
    "load",
    "fetch",
    "search",
    "artifacts",
    "snapshot",
    "assignment",
    "SubsetDataset",
    "prepare",
    "Molhub",
    "UnknownDataset",
    "AllLocatorsFailed",
    "AmbiguousRevision",
    "SplitProvenanceMismatch",
    "SplitTableUnavailable",
    "UnknownRecordKey",
    "UnknownSplit",
    "UnroutableUnitError",
    "UnsupportedRecordError",
    "InvalidCoordinate",
    "UnknownArtifact",
    "SnapshotError",
    "Artifact",
    "Manifest",
    "DatasetProfile",
    "Evaluation",
    "ModelDeclaration",
    "ModelProfile",
    "PluginProfile",
    "Profile",
    "ProjectCitation",
    "ProjectError",
    "ProjectFile",
    "ProjectLock",
    "ProjectLocker",
    "SyncPlan",
    "ProjectManifest",
    "Registry",
    "ArtifactFamily",
    "FamilyVersion",
    "FamilyMismatch",
    "MetadataChange",
    "VersionComparison",
]


def fetch(
    name: str, *, roles: list[str] | None = None, registry: Registry | None = None
) -> dict[str, Path]:
    """Retrieve an artifact's files by name. Same verb for dataset, model, plugin."""
    return Molhub(registry).fetch(name, roles=roles)


def search(
    *,
    kind: str | None = None,
    query: str | None = None,
    registry: Registry | None = None,
    namespace: str | None = None,
    license: str | None = None,
    source: str | None = None,
    format: str | None = None,
    inspectable: str | None = None,
    target: str | None = None,
    scope: str | None = None,
    versions: str = "all",
) -> list[Manifest]:
    """Search all pins or family heads with the filters of :meth:`Molhub.search`."""
    return Molhub(registry).search(
        kind=kind,
        query=query,
        namespace=namespace,
        license=license,
        source=source,
        format=format,
        inspectable=inspectable,
        target=target,
        scope=scope,
        versions=versions,
    )


def artifacts(name: str | None = None) -> dict[str, Artifact] | dict[str, dict[str, Artifact]]:
    """Declared downloadable files from the Python catalog.

    The frontend and any other client that needs the file list calls this
    (or :func:`snapshot`) — there is no project YAML to read.

    Args:
        name: Coordinate or shorthand. ``None`` returns every catalog
            coordinate mapped to its artifacts.
    """
    registry = Registry.builtin()
    if name is None:
        return {
            manifest.coordinate.canonical: dict(manifest.artifacts)
            for manifest in registry.search()
        }
    return dict(registry.get(name).artifacts)


def snapshot() -> dict[str, object]:
    """Canonical entries-only registry accepted by Python, Node and the browser."""
    return Registry.builtin().snapshot()
