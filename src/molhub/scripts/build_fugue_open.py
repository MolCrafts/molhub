"""Write the open Fugue training derivation under this molhub home.

    python -m molhub.scripts.build_fugue_open [--workers 24]

Every eligible molecule of the inputs, no caps. Inputs (MolHub coordinates and
roles): ``dataset:molcrafts/spice@2.0.1`` ``main`` — every subset except the
solvated one, the filter of :mod:`molhub.dataset.fugue_pretrial` deciding which
records qualify (single connected, neutral, closed-shell molecules) — and
``dataset:themol/torsion-scan@1`` ``shard-042`` (internal) and ``shard-046``
(external holdout). Output ``<home>/derived/molcrafts/fugue-open/1/``:
``train.npz``, ``dev.npz``, ``holdout.npz`` (scaffold-disjoint, 90 / 5 / 5 of
the internal molecules), ``holdout-themol-046.npz`` (identity-disjoint from
every internal molecule, at most :data:`EXTERNAL_CAP` molecules), the molecule
and exclusion tables and ``metadata.json`` with every output's SHA-256. The
npz layout, units and conformer checks are the pre-trial's
(:data:`molhub.scripts.build_fugue_pretrial.NPZ_LAYOUT`).

Re-running with the same inputs and seed writes byte-identical outputs.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from molhub.config import config
from molhub.conveyor.tier import DerivedLayout
from molhub.dataset.fugue_pretrial import (
    ConformerSet,
    FractionSplit,
    GraphRejected,
    MappedGraph,
    sort_key,
)
from molhub.molhub import Molhub
from molhub.scripts.build_fugue_pretrial import (
    MIN_CONFORMERS,
    NPZ_LAYOUT,
    _force_sign_check,
    _read_molecule,
    _text,
    _write_csv,
    _write_npz,
)
from molhub.sources.digest import Digest

MODULE = "molhub.scripts.build_fugue_open"
COORDINATE = "dataset:molcrafts/fugue-open@1"
SPICE = ("dataset:molcrafts/spice@2.0.1", "main")
THEMOL_042 = ("dataset:themol/torsion-scan@1", "shard-042")
THEMOL_046 = ("dataset:themol/torsion-scan@1", "shard-046")
SEED = "20261219"
RULE_VERSION = "fugue-open-split/1"
FRACTIONS = {"holdout": 0.05, "dev": 0.05}
EXTERNAL_CAP = 5000
INTERNAL = ("pubchem", "dipeptides", "spice-other", "themol-042")
SPLITS = ("train", "dev", "holdout", "holdout-themol-046")


def _source_of_subset(subset: str) -> str | None:
    """SPICE subset → source; the solvated subset is out (a solute among waters)."""
    if "Solvated" in subset:
        return None
    if "PubChem" in subset:
        return "pubchem"
    if "Dipeptide" in subset:
        return "dipeptides"
    return "spice-other"


def _scan_chunk(args: tuple[str, str, list[str]]) -> list[tuple]:
    """Pass 1 over some records: ``(key, source, identity | None, scaffold | reason)``."""
    import h5py

    path, kind, keys = args
    out = []
    with h5py.File(path, "r") as f:
        for key in keys:
            group = f[key]
            if kind == "spice":
                source = _source_of_subset(_text(group["subset"][()]))
                if source is None:
                    continue
                smiles = _text(group["smiles"][()])
            else:
                source = kind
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
    parser.add_argument("--molhub-home", type=Path, default=None)
    parser.add_argument("--workers", type=int, default=24)
    args = parser.parse_args(argv)
    if args.molhub_home is not None:
        config.home_dir = Path(args.molhub_home).expanduser()
    home = Path(config.home_dir)
    hub = Molhub()

    inputs = {"spice": SPICE, "themol-042": THEMOL_042, "themol-046": THEMOL_046}
    paths: dict[str, str] = {}
    digests: dict[str, str] = {}
    for name, (coordinate, role) in inputs.items():
        artifact = hub.resolve(coordinate).artifact(role)
        digests[name] = f"{coordinate}#{role} {artifact.digest}"
        paths[name] = str(hub.fetch(coordinate, roles=[role])[role])

    import h5py

    t0 = time.time()
    jobs = []
    for name, path in paths.items():
        with h5py.File(path, "r") as f:
            keys = sorted(f.keys())
        kind = "spice" if name == "spice" else name
        step = max(1, len(keys) // (args.workers * 8))
        jobs += [(path, kind, keys[i : i + step]) for i in range(0, len(keys), step)]
    print(f"pass 1: {len(jobs)} chunks", flush=True)
    rows: list[tuple] = []
    with ProcessPoolExecutor(args.workers) as pool:
        for chunk in pool.map(_scan_chunk, jobs):
            rows += chunk
    print(f"pass 1 done in {time.time() - t0:.0f} s: {len(rows)} records", flush=True)

    exclusions: list[tuple[str, str, str, str]] = []
    records: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
    scaffold_of: dict[str, str] = {}
    for key, source, identity, info in rows:
        if identity is None:
            exclusions.append((source, key, "", info))
            continue
        kind = source if source.startswith("themol") else "spice"
        path = paths[source] if source.startswith("themol") else paths["spice"]
        records[(source, identity)].append((path, kind, key))
        scaffold_of[identity] = info
    internal = [(i, scaffold_of[i], s) for (s, i) in records if s in INTERNAL]
    external = [(i, scaffold_of[i], s) for (s, i) in records if s == "themol-046"]
    split = FractionSplit(
        internal, external, fractions=FRACTIONS, external_cap=EXTERNAL_CAP, seed=SEED
    )
    for (source, identity), reason in split.dropped.items():
        for _, _, key in records[(source, identity)]:
            exclusions.append((source, key, "", reason))
    print(f"split: {json.dumps(split.counts())}", flush=True)

    layout = DerivedLayout(home, subdir="derived")
    out_dir = layout.artifact_dir("molcrafts", "fugue-open", "1")
    tasks = sorted(
        (
            (identity, source, name, sorted(records[(source, identity)]))
            for (source, identity), name in split.assignment.items()
        ),
        key=lambda t: (t[2], sort_key(t[0], SEED), t[1]),
    )
    t1 = time.time()
    per_split: dict[str, list[tuple]] = defaultdict(list)
    sign_parts: list[ConformerSet] = []
    with ProcessPoolExecutor(args.workers) as pool:
        for identity, source, name, graph, parts, excluded in pool.map(
            _read_molecule, tasks, chunksize=16
        ):
            exclusions += [(source, k, c, r) for k, c, r in excluded]
            n_conf = sum(len(p.energy) for p in parts)
            if n_conf < MIN_CONFORMERS:
                exclusions.append((source, parts[0].record, "", "too_few_conformers"))
                continue
            if source == "themol-042" and len(sign_parts) < 400:
                sign_parts += parts
            per_split[name].append((identity, source, graph, parts))
    print(f"pass 2 done in {time.time() - t1:.0f} s", flush=True)
    themol_sign = _force_sign_check(sign_parts)

    molecule_rows: list[tuple] = []
    counts: dict[str, dict[str, int]] = {}
    conformer_counts: dict[str, int] = {}
    outputs: list[str] = []
    for name in SPLITS:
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
    metadata = {
        "coordinate": COORDINATE,
        "seed": int(SEED),
        "ratios": (
            f"scaffold-disjoint holdout / dev / train = {FRACTIONS['holdout']} / "
            f"{FRACTIONS['dev']} / rest of the internal molecules; external holdout "
            f"identity-disjoint, first {EXTERNAL_CAP} by SHA-256(identity || seed)"
        ),
        "rule": RULE_VERSION,
        "internal_sources": list(INTERNAL),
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
    layout.write_metadata(out_dir, metadata)
    print(json.dumps({k: v for k, v in metadata.items() if k != "output_sha256"}, indent=2))
    print(f"outputs -> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
