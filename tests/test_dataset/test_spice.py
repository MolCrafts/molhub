"""SPICE 2.0.1 manifest: resolved offline from the built-in catalog, source pinned."""

from __future__ import annotations

from molhub.dataset.spice import COORDINATE, MANIFEST
from molhub.registry import Registry
from molhub.sources import Digest, Locator


class TestSpiceManifest:
    def test_the_builtin_catalog_resolves_it_without_a_network(self):
        assert Registry.builtin().get(COORDINATE) == MANIFEST

    def test_the_main_role_is_the_published_2_0_1_file(self):
        main = MANIFEST.artifact("main")
        assert main.filename == "SPICE-2.0.1.hdf5"
        assert main.locators == (Locator.parse("zenodo://10975225/SPICE-2.0.1.hdf5"),)

    def test_bytes_are_pinned_by_the_platform_digest_and_size(self):
        main = MANIFEST.artifact("main")
        assert main.digest == Digest.parse("md5:bfba2224b6540e1390a579569b475510")
        assert main.size == 37_479_271_148

    def test_provenance_is_the_versioned_record(self):
        assert (MANIFEST.doi, MANIFEST.license) == ("10.5281/zenodo.10975225", "CC0-1.0")

    def test_targets_are_energy_and_gradient(self):
        assert MANIFEST.targets.graph_level == ("energy",)
        assert MANIFEST.targets.atom_level == ("gradient",)
