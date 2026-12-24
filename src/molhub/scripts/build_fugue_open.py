"""Write an open Fugue training derivation under this molhub home.

    python -m molhub.scripts.build_fugue_open --recipe fugue-themol@1 [--fetch] [--workers 24]

Every eligible molecule of the recipe's inputs, no caps on the internal
sources. A recipe (:data:`RECIPES`) names the internal sources, split
scaffold-disjoint 90 / 5 / 5 into ``train`` / ``dev`` / ``holdout``, and the
external ones, each identity-disjoint from every internal molecule and kept up
to its cap as ``holdout-<source>``:

* ``fugue-open@1`` — internal: every SPICE 2.0.1 subset but the solvated one,
  THEMol torsion-scan shard 042; external: THEMol shard 046. Two levels of
  theory (SPICE ωB97M-D3(BJ)/def2-TZVPPD, THEMol B3LYP-D3(BJ)/DZVP).
* ``fugue-themol@1`` — one training level of theory, THEMol's
  B3LYP-D3(BJ)/DZVP (the data ByteFF-26 is trained on): internal THEMol
  torsion-scan shards 040–045 and 047–049; external THEMol shard 046 and, as
  off-equilibrium tests at SPICE's level of theory, SPICE PubChem, DES monomers
  and dipeptides (the off-equilibrium benchmark sets of the ByteFF paper).
* ``fugue-themol@2`` — ``@1`` with every molecule's records on one energy zero:
  ``@1`` merged THEMol records of one iodine molecule whose absolute energies
  differ by a constant ~40,960 kcal/mol (a different iodine basis or core
  treatment), so its relative energies mixed two references.
* ``fugue-mix@1`` — ``fugue-themol@2``'s THEMol internal shards together with
  every SPICE 2.0.1 subset but the solvated one as internal sources (PubChem,
  DES monomers, dipeptides, the rest as ``spice-other``), split
  scaffold-disjoint as one pool; external THEMol shard 046. Near-equilibrium
  torsion scans (B3LYP-D3(BJ)/DZVP) beside high-temperature, off-equilibrium
  conformers (ωB97M-D3(BJ)/def2-TZVPPD); each molecule keeps its own source and
  level, so a trainer can mix the sources in fixed ratios. Anchored on
  ``fugue-themol@2``: a scaffold that derivation placed keeps its split, so a
  model warm-started from ``@2`` training meets none of its training scaffolds
  in this ``dev`` or ``holdout``.
* ``fugue-mix@2`` — ``fugue-mix@1`` without the conformers whose chemistry
  changed in SPICE's high-temperature sampling, which ``@1`` kept: a hydrogen
  within 1.2 × the covalent radii sum of an atom it is not bonded to (a proton
  transfer to an atom two or three bonds away, which the pre-trial's clash test
  does not read), and a conformer more than 150 kcal/mol from its molecule's
  median energy (an SCF solution on another state; ``@1`` had SPICE PubChem
  molecules spanning 900 kcal/mol). Same anchor; no THEMol conformer is
  affected.
* ``fugue-mix@3`` — ``fugue-mix@2`` with THEMol Hessian shards 000–002 as the
  internal source ``themol-hessian`` (B3LYP-D3(BJ)/DZVP, the torsion scans'
  level): each minimum and 16 thermal normal-mode displacements at kT = 0.1
  kcal/mol with harmonic energies and forces (:class:`HarmonicSampler`), the
  Hessian supervision of ByteFF's training as energy and force labels.
  Anchored on ``fugue-mix@2``, so every ``@2`` molecule keeps its split; a
  Hessian molecule whose identity is an external holdout candidate is
  dropped (``identity_in_external``) so ``holdout-themol-046`` stays ``@2``'s.

Output ``<home>/derived/molcrafts/<name>/<version>/``: one ``<split>.npz`` per
split, the molecule and exclusion tables and ``metadata.json`` with every
output's SHA-256. The npz layout, units, filters and conformer checks are the
pre-trial's (:data:`molhub.scripts.build_fugue_pretrial.NPZ_LAYOUT`).

Re-running a recipe with the same inputs writes byte-identical outputs.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import sys
import time
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from molhub.config import config
from molhub.conveyor.tier import DerivedLayout
from molhub.dataset.fugue_pretrial import (
    ConformerSet,
    FractionSplit,
    GraphRejected,
    HarmonicSampler,
    MappedGraph,
    sort_key,
)
from molhub.molhub import Molhub
from molhub.scripts.build_fugue_pretrial import (
    MIN_CONFORMERS,
    NPZ_LAYOUT,
    _force_sign_check,
    _read_molecule,
    _resolve_inputs,
    _text,
    _write_csv,
    _write_npz,
)
from molhub.sources.digest import Digest

MODULE = "molhub.scripts.build_fugue_open"
SPICE = "dataset:molcrafts/spice@2.0.1"
THEMOL = "dataset:themol/torsion-scan@1"
THEMOL_HESSIAN = "dataset:themol/hessian@1"
FRACTIONS = {"holdout": 0.05, "dev": 0.05}


@dataclass(frozen=True)
class Recipe:
    """What one open derivation reads and how it splits.

    Attributes:
        coordinate: The derivation's MolHub coordinate.
        seed: Text appended before every hash.
        rule: The split rule's versioned name.
        spice: ``(subset substring, source)`` in match order; a SPICE record
            whose subset matches none, or matches a ``None`` source, is skipped.
            Empty: SPICE is not read.
        themol: THEMol torsion-scan shard role → source.
        internal: The sources split into train / dev / holdout.
        external_caps: External source → molecules kept.
        levels: Source → level of theory, recorded in the metadata.
        energy_reference_tolerance: kcal/mol; when set, a molecule's records
            must share one energy zero (:meth:`ConformerSet.shared_reference`)
            and the others are excluded (``energy_reference_mismatch``).
        anchor: An earlier derivation's coordinate under this home; its
            scaffolds keep their ``train`` / ``dev`` / ``holdout`` split
            (:class:`FractionSplit` ``anchor``).
        hydrogen_contact_limit: Multiple of the covalent radii sum; when set,
            a conformer with a hydrogen this close to an atom it is not bonded
            to is excluded (``hydrogen_transfer``,
            :meth:`MappedGraph.hydrogen_contacts`).
        energy_outlier_limit: kcal/mol; when set, a conformer this far from
            its molecule's median energy is excluded (``energy_outlier``,
            :meth:`ConformerSet.energy_outliers`).
        hessian: THEMol Hessian shard role → source; each record becomes
            *harmonic*'s conformers. Such a source must be internal, and its
            molecules never take an external holdout candidate's identity.
        harmonic: The sampler of the Hessian records (required with *hessian*).
    """

    coordinate: str
    seed: str
    rule: str
    spice: tuple[tuple[str, str | None], ...]
    themol: dict[str, str]
    internal: tuple[str, ...]
    external_caps: dict[str, int]
    levels: dict[str, str] = field(default_factory=dict)
    energy_reference_tolerance: float | None = None
    anchor: str | None = None
    hydrogen_contact_limit: float | None = None
    energy_outlier_limit: float | None = None
    hessian: dict[str, str] = field(default_factory=dict)
    harmonic: HarmonicSampler | None = None

    @property
    def anchor_scaffolds(self) -> dict[str, str]:
        """Scaffold → split of :attr:`anchor`'s internal molecules (empty without one)."""
        if self.anchor is None:
            return {}
        name, version = self.anchor.removeprefix("dataset:molcrafts/").split("@")
        layout = DerivedLayout(Path(config.home_dir), subdir="derived")
        path = layout.artifact_dir("molcrafts", name, version) / "molecules.csv.gz"
        out: dict[str, str] = {}
        with gzip.open(path, "rt") as handle:
            for row in csv.DictReader(handle):
                if row["split"] in ("train", "dev", "holdout"):
                    if out.setdefault(row["scaffold"], row["split"]) != row["split"]:
                        raise ValueError(f"{self.anchor}: scaffold in two splits")
        return out

    @property
    def splits(self) -> tuple[str, ...]:
        """Every split the recipe writes, ``train`` / ``dev`` / ``holdout`` first."""
        return ("train", "dev", "holdout", *(f"holdout-{s}" for s in self.external_caps))

    def spice_source(self, subset: str) -> str | None:
        """The source of a SPICE record of *subset*, ``None`` if it is not read."""
        for needle, source in self.spice:
            if needle in subset:
                return source
        return None


_SPICE_LEVEL = "wB97M-D3(BJ)/def2-TZVPPD"
_THEMOL_LEVEL = "B3LYP-D3(BJ)/DZVP"
RECIPES: dict[str, Recipe] = {
    "fugue-open@1": Recipe(
        coordinate="dataset:molcrafts/fugue-open@1",
        seed="20261219",
        rule="fugue-open-split/1",
        spice=(
            ("Solvated", None),
            ("PubChem", "pubchem"),
            ("Dipeptide", "dipeptides"),
            ("", "spice-other"),
        ),
        themol={"shard-042": "themol-042", "shard-046": "themol-046"},
        internal=("pubchem", "dipeptides", "spice-other", "themol-042"),
        external_caps={"themol-046": 5000},
    ),
    "fugue-themol@1": Recipe(
        coordinate="dataset:molcrafts/fugue-themol@1",
        seed="20261219",
        rule="fugue-open-split/1",
        spice=(
            ("Solvated", None),
            ("PubChem", "spice-pubchem"),
            ("DES Monomers", "spice-des-monomers"),
            ("Dipeptide", "spice-dipeptides"),
        ),
        themol={
            **{f"shard-0{n}": "themol" for n in (40, 41, 42, 43, 44, 45, 47, 48, 49)},
            "shard-046": "themol-046",
        },
        internal=("themol",),
        external_caps={
            "themol-046": 5000,
            "spice-pubchem": 2000,
            "spice-des-monomers": 1_000_000,
            "spice-dipeptides": 1_000_000,
        },
        levels={
            "themol": _THEMOL_LEVEL,
            "themol-046": _THEMOL_LEVEL,
            "spice-pubchem": _SPICE_LEVEL,
            "spice-des-monomers": _SPICE_LEVEL,
            "spice-dipeptides": _SPICE_LEVEL,
        },
    ),
    "fugue-themol@2": Recipe(
        coordinate="dataset:molcrafts/fugue-themol@2",
        seed="20261219",
        rule="fugue-open-split/1",
        spice=(
            ("Solvated", None),
            ("PubChem", "spice-pubchem"),
            ("DES Monomers", "spice-des-monomers"),
            ("Dipeptide", "spice-dipeptides"),
        ),
        themol={
            **{f"shard-0{n}": "themol" for n in (40, 41, 42, 43, 44, 45, 47, 48, 49)},
            "shard-046": "themol-046",
        },
        internal=("themol",),
        external_caps={
            "themol-046": 5000,
            "spice-pubchem": 2000,
            "spice-des-monomers": 1_000_000,
            "spice-dipeptides": 1_000_000,
        },
        levels={
            "themol": _THEMOL_LEVEL,
            "themol-046": _THEMOL_LEVEL,
            "spice-pubchem": _SPICE_LEVEL,
            "spice-des-monomers": _SPICE_LEVEL,
            "spice-dipeptides": _SPICE_LEVEL,
        },
        energy_reference_tolerance=200.0,
    ),
    "fugue-mix@1": Recipe(
        coordinate="dataset:molcrafts/fugue-mix@1",
        seed="20261220",
        rule="fugue-open-split/1",
        spice=(
            ("Solvated", None),
            ("PubChem", "spice-pubchem"),
            ("DES Monomers", "spice-des-monomers"),
            ("Dipeptide", "spice-dipeptides"),
            ("", "spice-other"),
        ),
        themol={
            **{f"shard-0{n}": "themol" for n in (40, 41, 42, 43, 44, 45, 47, 48, 49)},
            "shard-046": "themol-046",
        },
        internal=(
            "themol",
            "spice-pubchem",
            "spice-des-monomers",
            "spice-dipeptides",
            "spice-other",
        ),
        external_caps={"themol-046": 5000},
        levels={
            "themol": _THEMOL_LEVEL,
            "themol-046": _THEMOL_LEVEL,
            "spice-pubchem": _SPICE_LEVEL,
            "spice-des-monomers": _SPICE_LEVEL,
            "spice-dipeptides": _SPICE_LEVEL,
            "spice-other": _SPICE_LEVEL,
        },
        energy_reference_tolerance=200.0,
        anchor="dataset:molcrafts/fugue-themol@2",
    ),
    "fugue-mix@2": Recipe(
        coordinate="dataset:molcrafts/fugue-mix@2",
        seed="20261220",
        rule="fugue-open-split/1",
        spice=(
            ("Solvated", None),
            ("PubChem", "spice-pubchem"),
            ("DES Monomers", "spice-des-monomers"),
            ("Dipeptide", "spice-dipeptides"),
            ("", "spice-other"),
        ),
        themol={
            **{f"shard-0{n}": "themol" for n in (40, 41, 42, 43, 44, 45, 47, 48, 49)},
            "shard-046": "themol-046",
        },
        internal=(
            "themol",
            "spice-pubchem",
            "spice-des-monomers",
            "spice-dipeptides",
            "spice-other",
        ),
        external_caps={"themol-046": 5000},
        levels={
            "themol": _THEMOL_LEVEL,
            "themol-046": _THEMOL_LEVEL,
            "spice-pubchem": _SPICE_LEVEL,
            "spice-des-monomers": _SPICE_LEVEL,
            "spice-dipeptides": _SPICE_LEVEL,
            "spice-other": _SPICE_LEVEL,
        },
        energy_reference_tolerance=200.0,
        anchor="dataset:molcrafts/fugue-themol@2",
        hydrogen_contact_limit=1.2,
        energy_outlier_limit=150.0,
    ),
    "fugue-mix@3": Recipe(
        coordinate="dataset:molcrafts/fugue-mix@3",
        seed="20261220",
        rule="fugue-open-split/1",
        spice=(
            ("Solvated", None),
            ("PubChem", "spice-pubchem"),
            ("DES Monomers", "spice-des-monomers"),
            ("Dipeptide", "spice-dipeptides"),
            ("", "spice-other"),
        ),
        themol={
            **{f"shard-0{n}": "themol" for n in (40, 41, 42, 43, 44, 45, 47, 48, 49)},
            "shard-046": "themol-046",
        },
        internal=(
            "themol",
            "themol-hessian",
            "spice-pubchem",
            "spice-des-monomers",
            "spice-dipeptides",
            "spice-other",
        ),
        external_caps={"themol-046": 5000},
        levels={
            "themol": _THEMOL_LEVEL,
            "themol-hessian": _THEMOL_LEVEL,
            "themol-046": _THEMOL_LEVEL,
            "spice-pubchem": _SPICE_LEVEL,
            "spice-des-monomers": _SPICE_LEVEL,
            "spice-dipeptides": _SPICE_LEVEL,
            "spice-other": _SPICE_LEVEL,
        },
        energy_reference_tolerance=200.0,
        anchor="dataset:molcrafts/fugue-mix@2",
        hydrogen_contact_limit=1.2,
        energy_outlier_limit=150.0,
        hessian={f"shard-00{n}": "themol-hessian" for n in (0, 1, 2)},
        # Small displacements keep the labels on the harmonic surface (atoms
        # move 0.05 Å RMS, at most ~0.2 Å, on 40 shard-000 records): kT 0.1
        # kcal/mol (~50 K) keeps equipartition's weighting of the modes at a
        # sixth of room temperature's energy; a mode moving an atom by more
        # than 0.06 Å RMS (~10 % of the modal energy, hindered rotors and ring
        # puckers) is left to the torsion scans.
        harmonic=HarmonicSampler(conformers=16, kT=0.1, cap=0.06),
    ),
}


def _scan_chunk(args: tuple[str, str, str, list[str]]) -> list[tuple]:
    """Pass 1 over some records: ``(key, source, identity | None, scaffold | reason)``.

    The third argument is the recipe name for a SPICE file (each record's
    source comes from its subset) and the source itself for a THEMol shard.
    """
    import h5py

    path, kind, tag, keys = args
    out = []
    with h5py.File(path, "r") as f:
        for key in keys:
            group = f[key]
            if kind == "spice":
                source = RECIPES[tag].spice_source(_text(group["subset"][()]))
                if source is None:
                    continue
                smiles = _text(group["smiles"][()])
            else:  # a THEMol torsion-scan or Hessian shard
                source = tag
                smiles = _text(group["mapped_isomeric_smiles"][()])
            try:
                graph = MappedGraph.from_smiles(smiles)
                stored = np.asarray(group["atomic_numbers"][()]).reshape(-1)
                if not np.array_equal(graph.numbers, stored):
                    raise GraphRejected("atom_order_mismatch")
            except GraphRejected as error:
                out.append((key, source, None, error.reason))
                continue
            out.append((key, source, graph.identity, graph.scaffold))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}", description=__doc__)
    parser.add_argument("--recipe", required=True, choices=sorted(RECIPES))
    parser.add_argument("--molhub-home", type=Path, default=None)
    parser.add_argument(
        "--fetch", action="store_true", help="Authorise downloading an input not cached here."
    )
    parser.add_argument("--workers", type=int, default=24)
    args = parser.parse_args(argv)
    recipe = RECIPES[args.recipe]
    if args.molhub_home is not None:
        config.home_dir = Path(args.molhub_home).expanduser()
    home = Path(config.home_dir)
    hub = Molhub()

    inputs: dict[str, tuple[str, str]] = {}
    if recipe.spice:
        inputs["spice"] = (SPICE, "main")
    for role in recipe.themol:
        inputs[f"themol-{role.removeprefix('shard-')}"] = (THEMOL, role)
    for role in recipe.hessian:
        inputs[f"hessian-{role.removeprefix('shard-')}"] = (THEMOL_HESSIAN, role)
    resolved = _resolve_inputs(hub, home, inputs, fetch=args.fetch)
    if resolved is None:
        return 1
    paths, digests = resolved

    import h5py

    t0 = time.time()
    jobs = []
    for name, path in paths.items():
        with h5py.File(path, "r") as f:
            keys = sorted(f.keys())
        if name == "spice":
            kind, tag = "spice", args.recipe
        elif name.startswith("hessian-"):
            kind, tag = "hessian", recipe.hessian[inputs[name][1]]
        else:
            kind, tag = "themol", recipe.themol[inputs[name][1]]
        step = max(1, len(keys) // (args.workers * 8))
        jobs += [(path, kind, tag, keys[i : i + step]) for i in range(0, len(keys), step)]
    print(f"pass 1: {len(jobs)} chunks", flush=True)
    exclusions: list[tuple[str, str, str, str]] = []
    records: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
    scaffold_of: dict[str, str] = {}
    n_rows = 0
    with ProcessPoolExecutor(args.workers) as pool:
        for (path, kind, _, _), chunk in zip(jobs, pool.map(_scan_chunk, jobs)):
            n_rows += len(chunk)
            for key, source, identity, info in chunk:
                if identity is None:
                    exclusions.append((source, key, "", info))
                    continue
                records[(source, identity)].append((path, kind, key))
                scaffold_of[identity] = info
    print(f"pass 1 done in {time.time() - t0:.0f} s: {n_rows} records", flush=True)

    external = [(i, scaffold_of[i], s) for (s, i) in records if s in recipe.external_caps]
    candidates = {i for i, _, _ in external}
    hessian_sources = set(recipe.hessian.values())
    for source, identity in [k for k in records if k[0] in hessian_sources]:
        if identity in candidates:
            for _, _, key in records.pop((source, identity)):
                exclusions.append((source, key, "", "identity_in_external"))
    internal = [(i, scaffold_of[i], s) for (s, i) in records if s in recipe.internal]
    split = FractionSplit(
        internal,
        external,
        fractions=FRACTIONS,
        external_caps=recipe.external_caps,
        seed=recipe.seed,
        anchor=recipe.anchor_scaffolds,
    )
    for (source, identity), reason in split.dropped.items():
        for _, _, key in records[(source, identity)]:
            exclusions.append((source, key, "", reason))
    print(f"split: {json.dumps(split.counts())}", flush=True)

    name_version = recipe.coordinate.removeprefix("dataset:molcrafts/")
    ds_name, version = name_version.split("@")
    layout = DerivedLayout(home, subdir="derived")
    out_dir = layout.artifact_dir("molcrafts", ds_name, version)
    tasks = sorted(
        (
            (
                identity,
                source,
                name,
                sorted(records[(source, identity)]),
                recipe.hydrogen_contact_limit,
                recipe.harmonic,
                recipe.seed,
            )
            for (source, identity), name in split.assignment.items()
        ),
        key=lambda t: (t[2], sort_key(t[0], recipe.seed), t[1]),
    )
    t1 = time.time()
    per_split: dict[str, list[tuple]] = defaultdict(list)
    sign_parts: list[ConformerSet] = []
    with ProcessPoolExecutor(args.workers) as pool:
        for done, (identity, source, name, graph, parts, excluded) in enumerate(
            pool.map(_read_molecule, tasks, chunksize=16), 1
        ):
            if done % 50_000 == 0:
                print(f"pass 2: {done} / {len(tasks)} in {time.time() - t1:.0f} s", flush=True)
            exclusions += [(source, k, c, r) for k, c, r in excluded]
            if recipe.energy_reference_tolerance is not None:
                parts, mismatched = ConformerSet.shared_reference(
                    parts, tolerance=recipe.energy_reference_tolerance
                )
                exclusions += [
                    (source, p.record, "", "energy_reference_mismatch") for p in mismatched
                ]
            if recipe.energy_outlier_limit is not None:
                parts, outliers = ConformerSet.energy_outliers(
                    parts, limit=recipe.energy_outlier_limit
                )
                exclusions += [(source, k, str(c), "energy_outlier") for k, c in outliers]
            n_conf = sum(len(p.energy) for p in parts)
            if n_conf < MIN_CONFORMERS:
                exclusions.append((source, parts[0].record, "", "too_few_conformers"))
                continue
            if source == "themol" and len(sign_parts) < 400:
                sign_parts += parts
            per_split[name].append((identity, source, graph, parts))
    print(f"pass 2 done in {time.time() - t1:.0f} s", flush=True)
    themol_sign = _force_sign_check(sign_parts)

    molecule_rows: list[tuple] = []
    counts: dict[str, dict[str, int]] = {}
    conformer_counts: dict[str, int] = {}
    outputs: list[str] = []
    for name in recipe.splits:
        molecules = per_split.get(name, [])
        filename = f"{name}.npz"
        _write_npz(out_dir / filename, molecules)
        outputs.append(filename)
        tally: dict[str, int] = defaultdict(int)
        n_conf = 0
        for identity, source, graph, parts in molecules:
            c = sum(len(p.energy) for p in parts)
            tally[source] += 1
            n_conf += c
            molecule_rows.append((identity, graph.scaffold, source, name, graph.n_atoms, c))
        counts[name] = dict(tally)
        conformer_counts[name] = n_conf
    _write_csv(
        out_dir / "molecules.csv.gz",
        ("identity", "scaffold", "source", "split", "atoms", "conformers"),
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
    caps = ", ".join(f"{s} {c}" for s, c in recipe.external_caps.items())
    metadata = {
        "coordinate": recipe.coordinate,
        "seed": int(recipe.seed),
        "ratios": (
            f"scaffold-disjoint holdout / dev / train = {FRACTIONS['holdout']} / "
            f"{FRACTIONS['dev']} / rest of the internal molecules; external holdouts "
            f"identity-disjoint, first N by SHA-256(identity || seed): {caps}"
        ),
        "rule": recipe.rule,
        "internal_sources": list(recipe.internal),
        "filters": (
            "connected, neutral, closed shell, formal charge 0 on every atom, no isotope, "
            "2-80 atoms with H, degree <= 4, elements H B C N O F Si P S Cl Br I; conformers "
            "finite, no bond > 1.25 x covalent radii sum, no 1-4+ pair < 1.0 x radii sum; "
            f">= {MIN_CONFORMERS} conformers; SPICE solvated subset excluded"
        ),
        "units": {
            "positions": "angstrom",
            "energy": "kcal/mol",
            "forces": "kcal/mol/angstrom",
            "dipole": "e*angstrom",
        },
        "npz_layout": NPZ_LAYOUT,
        "molecule_counts": counts,
        "conformer_counts": conformer_counts,
        "exclusion_counts": dict(sorted(reasons.items())),
        "themol_force_sign_check": {
            "corr(dE, -mean(F).dx)": themol_sign[0],
            "segments": themol_sign[1],
        },
        "inputs": digests,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "generator": MODULE,
        "output_sha256": {
            name: Digest.of_file(out_dir / name, algorithm="sha256").hexdigest for name in outputs
        },
    }
    if recipe.levels:
        metadata["levels_of_theory"] = recipe.levels
    if recipe.anchor is not None:
        metadata["split_anchor"] = recipe.anchor
    if recipe.energy_reference_tolerance is not None:
        metadata["energy_reference_tolerance_kcal_mol"] = recipe.energy_reference_tolerance
    if recipe.hydrogen_contact_limit is not None:
        metadata["hydrogen_contact_limit_x_radii_sum"] = recipe.hydrogen_contact_limit
    if recipe.energy_outlier_limit is not None:
        metadata["energy_outlier_limit_kcal_mol_from_median"] = recipe.energy_outlier_limit
    if recipe.harmonic is not None:
        metadata["harmonic"] = {
            "sources": sorted(hessian_sources),
            "conformers_per_minimum": recipe.harmonic.conformers,
            "kT_kcal_mol": recipe.harmonic.kT,
            "mode_cap_angstrom_rms": recipe.harmonic.cap,
            "labels": "minimum first (E = 0, F = 0), then E = d.H.d/2, F = -H.d with "
            "translations and rotations projected out of H",
        }
    layout.write_metadata(out_dir, metadata)
    print(json.dumps({k: v for k, v in metadata.items() if k != "output_sha256"}, indent=2))
    print(f"outputs -> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
