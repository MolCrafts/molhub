"""Derive the Fugue dimer set: DESRES dimers with their two monomers, for interaction energies.

Recipes (:data:`RECIPES`):

* ``fugue-dimer@1`` — DES370K (``dataset:desres/des370k@1``): every geometry
  of the neutral dimer systems whose two monomers pass the Fugue graph filter,
  with the CCSD(T)/CBS interaction energy and its SAPT0/aug-cc-pVDZ
  decomposition.

A *system* (DES ``system_id``) is one pair of monomer topologies with all its
geometries. Its atom order is the dataset's: monomer 0's atoms, then monomer
1's; the connectivity and bond orders come from the system's ``.mol`` file and
the topology from :meth:`MappedGraph.from_smiles` on each monomer, so a monomer
passes exactly the filter a THEMol molecule passes. Monomer geometries are the
dimer's (the DES interaction energy is ``E(AB) − E(A) − E(B)`` at the dimer's
geometry), so a model's interaction energy is three graph energies of the
same coordinates.

Outputs under ``$MOLHUB_HOME/derived/molcrafts/fugue-dimer/<version>/``, per
split ``train`` / ``dev`` / ``holdout``, three aligned files in
:data:`~molhub.scripts.build_fugue_pretrial.NPZ_LAYOUT`:

* ``<split>.npz`` — each system as a two-component graph; ``energy`` is the
  interaction energy, and per-conformer extras ``sapt_es`` (electrostatics),
  ``sapt_ex`` (exchange), ``sapt_ind`` (induction + exchange-induction + δHF),
  ``sapt_disp`` (dispersion + exchange-dispersion), ``sapt_total``, all
  kcal/mol (NaN on the 6 % of DES370K geometries without SAPT), and
  ``group_id``, ``k_index`` (DES series and its point);
* ``<split>-mono0.npz``, ``<split>-mono1.npz`` — monomer 0 and monomer 1 of the
  same systems, same molecule and conformer order, ``energy`` 0.

No forces (DES has none): ``forces`` is zero and ``metadata.json`` says so.
Split: by the system's pair identity (sorted canonical SMILES of the two
monomers), ordered by ``SHA-256(identity ‖ seed)``, holdout then dev up to 5 %
of the pair identities each, the rest train. A holdout pair is new as a pair;
its monomers may occur in other pairs of other splits.

Re-running with the same input and seed writes byte-identical files.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
import zipfile
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from molhub.config import config
from molhub.conveyor.tier import DerivedLayout
from molhub.dataset.fugue_pretrial import (
    ELEMENTS,
    ConformerSet,
    GraphRejected,
    MappedGraph,
    sort_key,
)
from molhub.molhub import Molhub
from molhub.scripts.build_fugue_pretrial import (
    MIN_CONFORMERS,
    NPZ_LAYOUT,
    _resolve_inputs,
    _write_csv,
    _write_npz,
)
from molhub.sources.digest import Digest

MODULE = "molhub.scripts.build_fugue_dimer"
FRACTIONS = {"holdout": 0.05, "dev": 0.05}
SPLITS = ("train", "dev", "holdout")

#: The SAPT0 terms each extra column sums (kcal/mol).
SAPT_TERMS: dict[str, tuple[str, ...]] = {
    "sapt_es": ("sapt_es",),
    "sapt_ex": ("sapt_ex",),
    "sapt_ind": ("sapt_ind", "sapt_exind", "sapt_delta_HF"),
    "sapt_disp": ("sapt_disp", "sapt_exdisp_os", "sapt_exdisp_ss"),
    "sapt_total": ("sapt_all",),
}


@dataclass(frozen=True)
class DimerRecipe:
    """One dimer derivation.

    Attributes:
        coordinate: The output dataset coordinate.
        source: The DESRES input coordinate.
        prefix: Prefix of the input's member names (``DES370K``).
        total: Column of the interaction energy that is ``energy``.
        seed: Split seed.
        level: Level of theory of ``energy`` and of the SAPT terms.
    """

    coordinate: str
    source: str
    prefix: str
    total: str
    seed: int
    level: str


RECIPES: dict[str, DimerRecipe] = {
    "fugue-dimer@1": DimerRecipe(
        coordinate="dataset:molcrafts/fugue-dimer@1",
        source="dataset:desres/des370k@1",
        prefix="DES370K",
        total="cbs_CCSD(T)_all",
        seed=20261219,
        level="CCSD(T)/CBS interaction energy; SAPT0/aug-cc-pVDZ terms",
    ),
}


@dataclass(frozen=True)
class MolBlock:
    """The atoms and bonds of one V2000 ``.mol`` record.

    Attributes:
        symbols: Element symbols in file order.
        bonds: ``(i, j, order)`` 0-based; order 1–3, 4 aromatic.
        charges: Formal charge per atom (``M  CHG`` lines).
    """

    symbols: tuple[str, ...]
    bonds: tuple[tuple[int, int, int], ...]
    charges: tuple[int, ...]

    @classmethod
    def parse(cls, text: str) -> MolBlock:
        lines = text.splitlines()
        n_atoms, n_bonds = int(lines[3][0:3]), int(lines[3][3:6])
        symbols = tuple(lines[4 + k].split()[3] for k in range(n_atoms))
        bonds = tuple(
            (int(line[0:3]) - 1, int(line[3:6]) - 1, int(line[6:9]))
            for line in lines[4 + n_atoms : 4 + n_atoms + n_bonds]
        )
        charges = [0] * n_atoms
        for line in lines[4 + n_atoms + n_bonds :]:
            if line.startswith("M  CHG"):
                fields = line.split()[3:]
                for k in range(0, len(fields), 2):
                    charges[int(fields[k]) - 1] = int(fields[k + 1])
        return cls(symbols, bonds, tuple(charges))

    def monomer_smiles(self, start: int, stop: int) -> str:
        """The mapped, explicit-hydrogen SMILES of atoms ``start … stop − 1`` (maps 1…n).

        Raises:
            GraphRejected: A bond joins the range to an atom outside it.
        """
        import molpy as mp

        mol = mp.Atomistic()
        atoms = [
            mol.add_atom(
                atomic_number=mp.Element.by_symbol(self.symbols[k]).z,
                atom_map=k - start + 1,
                h_count=0,
                formal_charge=self.charges[k],
            )
            for k in range(start, stop)
        ]
        for i, j, order in self.bonds:
            inside = (start <= i < stop, start <= j < stop)
            if inside == (True, True):
                mol.add_bond(atoms[i - start], atoms[j - start], bond_type=order)
            elif any(inside):
                raise GraphRejected("intermolecular_bond")
        return mp.io.smiles.write_smiles(mol, hydrogens="explicit_all")


def _read_systems(archive: zipfile.ZipFile, prefix: str) -> dict[int, list[dict[str, str]]]:
    """The CSV's rows by ``system_id``, each system's rows in ``geom_id`` order."""
    systems: dict[int, list[dict[str, str]]] = defaultdict(list)
    with archive.open(f"{prefix}.csv") as raw:
        for row in csv.DictReader(io.TextIOWrapper(raw)):
            systems[int(row["system_id"])].append(row)
    for rows in systems.values():
        rows.sort(key=lambda row: int(row["geom_id"]))
    return dict(sorted(systems.items()))


def _system(
    archive: zipfile.ZipFile, prefix: str, system_id: int, rows: list[dict[str, str]], total: str
) -> tuple[tuple[MappedGraph, MappedGraph], tuple[ConformerSet, ...], dict[str, np.ndarray]]:
    """One system's monomer graphs, its three conformer sets (dimer, monomer 0, 1) and extras.

    Raises:
        GraphRejected: The system fails a filter (``reason`` names it).
    """
    first = rows[0]
    if int(first["charge0"]) or int(first["charge1"]):
        raise GraphRejected("formal_charge")
    n0, n1 = int(first["natoms0"]), int(first["natoms1"])
    symbols = first["elements"].split()
    if len(symbols) != n0 + n1:
        raise GraphRejected("atom_count", f"{len(symbols)} != {n0} + {n1}")
    import molpy as mp

    numbers = [mp.Element.by_symbol(s).z for s in symbols]
    if not set(numbers) <= ELEMENTS:
        raise GraphRejected("element")
    block = MolBlock.parse(
        archive.read(f"geometries/{system_id}/{prefix}_{first['geom_id']}.mol").decode()
    )
    if list(block.symbols) != symbols:
        raise GraphRejected("mol_order", "the .mol atoms differ from the CSV elements")
    graphs = (
        MappedGraph.from_smiles(block.monomer_smiles(0, n0)),
        MappedGraph.from_smiles(block.monomer_smiles(n0, n0 + n1)),
    )
    if list(graphs[0].numbers) + list(graphs[1].numbers) != numbers:
        raise GraphRejected("mol_order", "the graph's atoms differ from the CSV elements")
    positions = np.asarray(
        [np.asarray(row["xyz"].split(), dtype=np.float64) for row in rows]
    ).reshape(len(rows), n0 + n1, 3)
    if not np.all(np.isfinite(positions)):
        raise GraphRejected("non_finite")
    energy = np.asarray([float(row[total]) for row in rows])
    zeros = np.zeros(len(rows))
    record = str(system_id)

    def part(xyz: np.ndarray, e: np.ndarray) -> ConformerSet:
        return ConformerSet(
            mapped_smiles="",
            positions=xyz,
            energy=e,
            forces=np.zeros_like(xyz),
            record=record,
            dipole=np.full((len(rows), 3), np.nan),
        )

    parts = (
        part(positions, energy),
        part(positions[:, :n0], zeros),
        part(positions[:, n0:], zeros),
    )
    extras: dict[str, np.ndarray] = {
        name: np.asarray([sum(float(row[c] or "nan") for c in columns) for row in rows])
        for name, columns in SAPT_TERMS.items()
    }
    extras["group_id"] = np.asarray([int(row["group_id"]) for row in rows], dtype=np.int64)
    extras["k_index"] = np.asarray([int(row["k_index"]) for row in rows], dtype=np.int64)
    return graphs, parts, extras


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}", description=__doc__)
    parser.add_argument("--recipe", required=True, choices=sorted(RECIPES))
    parser.add_argument("--molhub-home", type=Path, default=None)
    parser.add_argument(
        "--fetch", action="store_true", help="Authorise downloading an input not cached here."
    )
    args = parser.parse_args(argv)
    recipe = RECIPES[args.recipe]
    if args.molhub_home is not None:
        config.home_dir = Path(args.molhub_home).expanduser()
    home = Path(config.home_dir)
    resolved = _resolve_inputs(Molhub(), home, {"des": (recipe.source, "main")}, fetch=args.fetch)
    if resolved is None:
        return 1
    paths, digests = resolved

    t0 = time.time()
    archive = zipfile.ZipFile(paths["des"])
    systems = _read_systems(archive, recipe.prefix)
    print(f"read {sum(map(len, systems.values()))} rows, {len(systems)} systems", flush=True)
    exclusions: list[tuple[str, str, str, str]] = []
    kept: dict[int, tuple] = {}
    for system_id, rows in systems.items():
        try:
            if len(rows) < MIN_CONFORMERS:
                raise GraphRejected("too_few_conformers")
            kept[system_id] = _system(archive, recipe.prefix, system_id, rows, recipe.total)
        except GraphRejected as rejected:
            exclusions.append((recipe.prefix, str(system_id), "", rejected.reason))
    print(f"systems kept {len(kept)} in {time.time() - t0:.0f} s", flush=True)

    by_identity: dict[str, list[int]] = defaultdict(list)
    for system_id, (graphs, _, _) in kept.items():
        by_identity[MappedGraph.combine(*graphs).identity].append(system_id)
    order = sorted(by_identity, key=lambda identity: sort_key(identity, str(recipe.seed)))
    quota = {name: int(round(frac * len(order))) for name, frac in FRACTIONS.items()}
    split_of: dict[str, str] = {}
    for identity in order:
        name = next((n for n in ("holdout", "dev") if quota[n] > 0), "train")
        if name != "train":
            quota[name] -= 1
        split_of[identity] = name

    name_version = recipe.coordinate.removeprefix("dataset:molcrafts/")
    ds_name, version = name_version.split("@")
    layout = DerivedLayout(home, subdir="derived")
    out_dir = layout.artifact_dir("molcrafts", ds_name, version)
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[str] = []
    molecule_rows: list[tuple] = []
    counts: dict[str, int] = {}
    conformer_counts: dict[str, int] = {}
    for name in SPLITS:
        members = [
            system_id
            for system_id, (graphs, _, _) in kept.items()
            if split_of[MappedGraph.combine(*graphs).identity] == name
        ]
        dimers, mono0, mono1 = [], [], []
        extras: dict[str, list[np.ndarray]] = defaultdict(list)
        for system_id in members:
            graphs, parts, extra = kept[system_id]
            pair = MappedGraph.combine(*graphs)
            dimers.append((pair.identity, recipe.prefix, pair, [parts[0]]))
            mono0.append((graphs[0].identity, recipe.prefix, graphs[0], [parts[1]]))
            mono1.append((graphs[1].identity, recipe.prefix, graphs[1], [parts[2]]))
            for column, values in extra.items():
                extras[column].append(values)
            molecule_rows.append(
                (
                    system_id,
                    pair.identity,
                    graphs[0].identity,
                    graphs[1].identity,
                    name,
                    pair.n_atoms,
                    len(parts[0].energy),
                )
            )
        extra_arrays = {
            column: np.concatenate(values) if values else np.zeros(0)
            for column, values in sorted(extras.items())
        }
        for suffix, molecules, extra_arg in (
            ("", dimers, extra_arrays),
            ("-mono0", mono0, None),
            ("-mono1", mono1, None),
        ):
            filename = f"{name}{suffix}.npz"
            _write_npz(out_dir / filename, molecules, extra_arg)
            outputs.append(filename)
        counts[name] = len(members)
        conformer_counts[name] = int(sum(len(kept[s][1][0].energy) for s in members))
    _write_csv(
        out_dir / "molecules.csv.gz",
        ("system_id", "identity", "monomer0", "monomer1", "split", "atoms", "conformers"),
        molecule_rows,
    )
    _write_csv(
        out_dir / "exclusions.csv.gz",
        ("source", "record", "conformer", "reason"),
        sorted(exclusions),
    )
    outputs += ["molecules.csv.gz", "exclusions.csv.gz"]
    reasons: dict[str, int] = defaultdict(int)
    for *_, reason in exclusions:
        reasons[reason] += 1
    metadata = {
        "coordinate": recipe.coordinate,
        "seed": int(recipe.seed),
        "ratios": (
            f"pair-identity-disjoint holdout / dev / train = {FRACTIONS['holdout']} / "
            f"{FRACTIONS['dev']} / rest, of the pair identities, in SHA-256(identity || seed) order"
        ),
        "filters": (
            "neutral monomers, each passing the Fugue graph filter (connected, closed shell, "
            "formal charge 0 on every atom, 2-80 atoms, elements H B C N O F Si P S Cl Br I); "
            f">= {MIN_CONFORMERS} geometries"
        ),
        "levels_of_theory": {"energy": recipe.level},
        "units": {
            "positions": "angstrom",
            "energy": "kcal/mol (interaction energy; monomer files 0)",
            "sapt": "kcal/mol",
        },
        "forces": "none (zero arrays)",
        "npz_layout": NPZ_LAYOUT,
        "extra_arrays": {name: "+".join(cols) for name, cols in SAPT_TERMS.items()},
        "molecule_counts": {name: {recipe.prefix: n} for name, n in counts.items()},
        "conformer_counts": conformer_counts,
        "exclusion_counts": dict(sorted(reasons.items())),
        "inputs": digests,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "generator": MODULE,
        "output_sha256": {
            name: Digest.of_file(out_dir / name, algorithm="sha256").hexdigest for name in outputs
        },
    }
    layout.write_metadata(out_dir, metadata)
    print(json.dumps({k: v for k, v in metadata.items() if k != "output_sha256"}, indent=2))
    print(f"outputs -> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
