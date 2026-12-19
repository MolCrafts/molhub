"""DESRES dimer interaction-energy sets: DES370K and DES5M.

Reference:
    Donchev, A. G. et al. "Quantum chemical benchmark databases of gold-standard
    dimer interaction energies." Sci. Data **8**, 55 (2021).
    https://doi.org/10.1038/s41597-021-00833-x

Each set is one zip holding a CSV (one row per dimer geometry: the two monomer
SMILES, the atomic symbols and Cartesian coordinates in angstrom, and the
interaction energies in kcal/mol) plus per-system ``.mol`` files.

* DES370K: 370,959 geometries of 3,691 dimer types; CCSD(T)/CBS interaction
  energies, with the SAPT0/aug-cc-pVDZ decomposition (electrostatics,
  exchange, induction, dispersion).
* DES5M: 4,955,341 geometries of the same dimer types; SNS-MP2 interaction
  energies with the SAPT0 decomposition. The Zenodo file is named
  ``DESS5M.zip``.

The SAPT0 terms are the open analogue of the ALMO-EDA terms ByteFF-Pol trains
its nonbonded heads on (that set is not published). No reader here: the
derivation that consumes them reads the CSV inside the zip.
"""

from __future__ import annotations

from molhub.coordinate import Coordinate
from molhub.manifest import Artifact, Manifest, TargetDeclaration
from molhub.sources import Digest, Locator

__all__ = ["MANIFESTS"]

_CITE = (
    " Donchev et al., Sci. Data 8, 55 (2021). Redistribution keeps the DESRES copyright"
    " notice and may not use the D. E. Shaw Research name to endorse derived products."
)

MANIFESTS = (
    Manifest(
        coordinate=Coordinate.parse("dataset:desres/des370k@1"),
        title="DES370K -- CCSD(T)/CBS dimer interaction energies",
        description=(
            "370,959 dimer geometries of 3,691 dimer types of small molecules and ions, "
            "with CCSD(T)/CBS interaction energies and the SAPT0/aug-cc-pVDZ decomposition "
            "(electrostatics, exchange, induction, dispersion), kcal/mol; coordinates in "
            "angstrom." + _CITE
        ),
        license="CC-BY-4.0",
        doi="10.5281/zenodo.5676266",
        artifacts={
            "main": Artifact(
                role="main",
                filename="DES370K.zip",
                format="zip",
                media_type="application/zip",
                locators=(Locator.parse("zenodo://5676266/DES370K.zip"),),
                digest=Digest.parse("md5:b2b2bf8bc0dd436cfc1ab159d86421fd"),
                size=262_493_084,
            )
        },
        targets=TargetDeclaration(graph_level=("interaction_energy",)),
    ),
    Manifest(
        coordinate=Coordinate.parse("dataset:desres/des5m@1"),
        title="DES5M -- SNS-MP2 dimer interaction energies with SAPT0 terms",
        description=(
            "4,955,341 dimer geometries of the DES370K dimer types, with SNS-MP2 "
            "interaction energies and the SAPT0 decomposition (electrostatics, exchange, "
            "induction, dispersion), kcal/mol; coordinates in angstrom." + _CITE
        ),
        license="CC-BY-4.0",
        doi="10.5281/zenodo.5706002",
        artifacts={
            "main": Artifact(
                role="main",
                filename="DESS5M.zip",
                format="zip",
                media_type="application/zip",
                locators=(Locator.parse("zenodo://5706002/DESS5M.zip"),),
                digest=Digest.parse("md5:50d11239119f787c8137a78973c932e6"),
                size=3_825_454_761,
            )
        },
        targets=TargetDeclaration(graph_level=("interaction_energy",)),
    ),
)
