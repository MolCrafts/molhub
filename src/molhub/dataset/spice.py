"""SPICE 2.0.1: DFT energies and gradients of drug-like small molecules and peptides.

Reference:
    Eastman P., Behara P. K., Dotson D. L., et al., "SPICE, A Dataset of
    Drug-like Molecules and Peptides for Training Machine Learning Potentials",
    Sci. Data **10**, 11 (2023). https://doi.org/10.1038/s41597-022-01882-6

One HDF5 file. Each top-level group is one molecule (one fixed topology) with
all its conformations: ``smiles`` (mapped, explicit hydrogens), ``subset``
(the QCArchive dataset the molecule came from, e.g. the PubChem sets or the
dipeptides), ``atomic_numbers`` ``(N,)``, ``conformations`` ``(M, N, 3)`` in
Bohr, ``dft_total_energy`` ``(M,)`` in Hartree and ``dft_total_gradient``
``(M, N, 3)`` in Hartree/Bohr, at ωB97M-D3(BJ)/def2-TZVPPD. Forces are the
**negative** gradient.

The manifest pins what Zenodo publishes for the file (its md5) plus the byte
size. The file's SHA-256 is
``33a2cb88ca286f2a492bc0111db9b34bdff4baf044f6ea62893b6abe525f54c7``.
"""

from __future__ import annotations

from molhub.coordinate import Coordinate
from molhub.manifest import Artifact, Manifest, TargetDeclaration
from molhub.sources import Digest, Locator

COORDINATE = "dataset:molcrafts/spice@2.0.1"

MANIFEST = Manifest(
    coordinate=Coordinate.parse(COORDINATE),
    title="SPICE 2.0.1 — drug-like molecules and peptides for machine-learning potentials",
    description=(
        "About two million conformations of small molecules, dipeptides, solvated amino "
        "acids, water clusters and ion pairs, each with the ωB97M-D3(BJ)/def2-TZVPPD total "
        "energy and gradient. One group per molecule: mapped SMILES, subset, atomic "
        "numbers, conformations (Bohr), energies (Hartree), gradients (Hartree/Bohr)."
    ),
    license="CC0-1.0",
    doi="10.5281/zenodo.10975225",
    artifacts={
        "main": Artifact(
            role="main",
            filename="SPICE-2.0.1.hdf5",
            format="hdf5",
            media_type="application/x-hdf5",
            # 10975225 is the published 2.0.1 record, not the concept DOI.
            locators=(Locator.parse("zenodo://10975225/SPICE-2.0.1.hdf5"),),
            digest=Digest.parse("md5:bfba2224b6540e1390a579569b475510"),
            size=37_479_271_148,
        )
    },
    targets=TargetDeclaration(graph_level=("energy",), atom_level=("gradient",)),
)
