"""LocalRelease — register one version of an artifact this machine produced.

A trained model is an artifact like any dataset: a coordinate
(``model:molcrafts/fugue@0.0.1-pretrial``), a manifest and files by role. A
local release writes both halves where the ordinary client already looks:

* the manifest as YAML into a registry overlay directory
  (``<kind>/<namespace>/<name>/<version>.yaml``, :class:`RegistrySource`), so
  ``Molhub(registry=that_directory).resolve(coordinate)`` finds it;
* the bytes into the shared cache under ``<coordinate.cache_path()>/<role>``,
  the key :meth:`Molhub.fetch` reads first, so fetching the coordinate returns
  them without any network access.

Each artifact records its SHA-256 and size. Its locator names where the bytes
would be hosted (``molhub://<kind>/<namespace>/<name>/<version>/<filename>``);
nothing is uploaded — publishing remotely is a separate, consented act.

A version is immutable: releasing a coordinate whose manifest or cached bytes
already exist is refused, never overwritten.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path

import yaml

from molhub.coordinate import Coordinate
from molhub.manifest import Artifact, Manifest
from molhub.registry import RegistrySource
from molhub.sources.blobs import BlobStore
from molhub.sources.digest import Digest
from molhub.sources.locator import Locator

__all__ = ["LocalRelease"]


class LocalRelease:
    """Writes a local version's manifest into an overlay and its bytes into the cache.

    Args:
        registry: The overlay directory manifests are written to (the one a
            client then loads with ``Molhub(registry=...)``).
        blobs: The cache the bytes go to. Defaults to the shared cache under
            ``config.home_dir``, the one :class:`~molhub.molhub.Molhub` fetches from.
    """

    def __init__(self, registry: RegistrySource | str | Path, blobs: BlobStore | None = None):
        self._registry = (
            registry if isinstance(registry, RegistrySource) else RegistrySource(registry)
        )
        self._blobs = blobs or BlobStore()

    def publish(
        self,
        coordinate: str | Coordinate,
        files: Mapping[str, Path],
        *,
        title: str,
        description: str = "",
        formats: Mapping[str, str] | None = None,
        license: str | None = None,
    ) -> Manifest:
        """Register *files* as one immutable local version of *coordinate*.

        Args:
            coordinate: Full coordinate of the new version.
            files: Role → local file. The source files are copied, not moved.
            title: Manifest title.
            description: Manifest description.
            formats: Role → stable format identifier (manifest ``format``).
            license: SPDX identifier, if any.

        Returns:
            The manifest as written, re-read from disk.

        Raises:
            FileExistsError: The version's manifest or any of its cached files
                already exists.
            FileNotFoundError: A source file is missing or empty.
        """
        coord = Coordinate.coerce(coordinate)
        target = self._registry.path_for(coord)
        if target.exists():
            raise FileExistsError(f"{coord.canonical} is already registered at {target}")
        formats = formats or {}
        artifacts: dict[str, Artifact] = {}
        digests: dict[str, Digest] = {}
        for role, source in files.items():
            source = Path(source)
            if not source.is_file() or source.stat().st_size == 0:
                raise FileNotFoundError(f"{role}: {source} is missing or empty")
            key = self._key(coord, role)
            if self._blobs.path_for(key).exists():
                raise FileExistsError(f"{coord.canonical} {role} is already cached")
            digests[role] = Digest.of_file(source, algorithm="sha256")
            artifacts[role] = Artifact(
                role=role,
                filename=source.name,
                locators=(
                    Locator.parse(
                        f"molhub://{coord.kind}/{coord.namespace}/{coord.name}/"
                        f"{coord.version}/{source.name}"
                    ),
                ),
                format=formats.get(role),
                digest=digests[role],
                size=source.stat().st_size,
            )
        manifest = Manifest(
            coordinate=coord,
            title=title,
            artifacts=artifacts,
            description=description,
            license=license,
        )
        for role, source in files.items():
            key = self._key(coord, role)
            scratch = self._blobs.temp_path(key)
            scratch.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, scratch)
            if not Digest.of_file(scratch, algorithm="sha256").matches(digests[role]):
                scratch.unlink()
                raise OSError(f"{role}: the cached copy of {source} does not match its digest")
            self._blobs.put(scratch, key)
        target.parent.mkdir(parents=True, exist_ok=True)
        scratch = target.with_suffix(".yaml.part")
        scratch.write_text(yaml.safe_dump(manifest.to_mapping(), sort_keys=False), "utf-8")
        scratch.replace(target)
        return Manifest.from_path(target)

    @staticmethod
    def _key(coordinate: Coordinate, role: str) -> str:
        """The cache key :meth:`Molhub.fetch` reads for this role."""
        return f"{coordinate.cache_path()}/{role}"
