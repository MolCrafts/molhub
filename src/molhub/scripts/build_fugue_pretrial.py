"""Write the Fugue pre-trial derivation under this molhub home.

    python -m molhub.scripts.build_fugue_pretrial [--fetch] [--workers 16]

Inputs (MolHub coordinates and roles): ``dataset:molcrafts/spice@2.0.1``
``main`` (the PubChem sets for train / dev / holdout, the dipeptides for an
external holdout) and ``dataset:themol/torsion-scan@1`` ``shard-042`` (train /
dev) and ``shard-046`` (external holdout). Output:
``<home>/derived/molcrafts/fugue-pretrial/1/``:

* ``<split>.npz`` — one per split, the molecules' topology and conformers in
  CSR form (layout: :data:`NPZ_LAYOUT`), Å, kcal/mol, kcal/(mol·Å);
* ``molecules.csv.gz`` — identity, scaffold, source, split, atoms, conformers;
* ``exclusions.csv.gz`` — every excluded record or conformer, with its reason;
* ``metadata.json`` — coordinate, seed, rule, caps, counts, input digests,
  generator and the SHA-256 of every output (checked by
  :class:`molhub.conveyor.splits.SplitProvenance`).

The rule and the keys are :mod:`molhub.dataset.fugue_pretrial`. Re-running
with the same inputs and seed writes byte-identical tables.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import sys
import time
import zipfile
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from molhub.config import config
from molhub.conveyor.tier import DerivedLayout
from molhub.dataset.fugue_pretrial import (
    ConformerSet,
    GraphRejected,
    MappedGraph,
    PretrialSplit,
    sort_key,
)
from molhub.molhub import Molhub
from molhub.sources.blobs import BlobStore
from molhub.sources.digest import Digest

MODULE = "molhub.scripts.build_fugue_pretrial"
COORDINATE = "dataset:molcrafts/fugue-pretrial@1"
SPICE = ("dataset:molcrafts/spice@2.0.1", "main")
THEMOL_042 = ("dataset:themol/torsion-scan@1", "shard-042")
THEMOL_046 = ("dataset:themol/torsion-scan@1", "shard-046")
SEED = "20261218"
RULE_VERSION = "fugue-pretrial-split/1"
CAPS: dict[str, dict[str, int]] = {
    "train": {"pubchem": 380, "themol-042": 373},
    "dev": {"pubchem": 256, "themol-042": 252},
    "holdout-pubchem": {"pubchem": 351},
    "holdout-themol-046": {"themol-046": 236},
    "holdout-dipeptides": {"dipeptides": 206},
}
SPLITS = tuple(CAPS)
#: Fewer live conformers than this and a molecule carries no relative energy.
MIN_CONFORMERS = 2
NPZ_LAYOUT = (
    "identity, scaffold, source (n_mol,) str; atom_ptr (n_mol+1,); numbers, formal_charge, "
    "ring_connectivity, min_ring_size, equi_index (n_atoms,) local; bond_ptr; bonds (n_bonds, 2) "
    "local; bond_type; in_ring; angle_ptr; angles (n, 3); proper_ptr; propers (n, 4); "
    "proper_linear; improper_ptr; impropers (n, 4) centre first; conf_ptr (n_mol+1,) into "
    "energy; energy (n_conf,) kcal/mol; position_ptr (n_mol+1,) into positions rows; positions, "
    "forces (sum C_m N_m, 3) Å and kcal/(mol·Å), conformer-major within a molecule; dipole "
    "(n_conf, 3) e·Å, the SCF dipole (SPICE; NaN for THEMol), a diagnostic only"
)


def _source_of_subset(subset: str) -> str | None:
    if "PubChem" in subset and "Solvated" not in subset:
        return "pubchem"
    if "Dipeptide" in subset:
        return "dipeptides"
    return None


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


def _resolve_inputs(
    hub: Molhub, home: Path, inputs: dict[str, tuple[str, str]], *, fetch: bool
) -> tuple[dict[str, str], dict[str, str]] | None:
    """``(paths, digests)`` of the inputs by name, or ``None`` when one is missing.

    A cached input is read without network access. An input not under *home*
    is downloaded only with ``fetch``; without it the size is printed and
    nothing is fetched or written (the molhub generator convention).
    """
    blobs = BlobStore(home)
    absent = []
    for coordinate, role in inputs.values():
        manifest = hub.resolve(coordinate)
        if not blobs.has(f"{manifest.coordinate.cache_path()}/{role}"):
            absent.append((coordinate, role, manifest.artifact(role).size))
    if absent and not fetch:
        for coordinate, role, size in absent:
            known = f"{size} B" if size is not None else "size not recorded"
            print(f"{coordinate} {role} is not under {home} ({known}).", file=sys.stderr)
        print(
            "Re-run with --fetch to authorise the download; nothing was written.", file=sys.stderr
        )
        return None
    paths: dict[str, str] = {}
    digests: dict[str, str] = {}
    for name, (coordinate, role) in inputs.items():
        artifact = hub.resolve(coordinate).artifact(role)
        digests[name] = f"{coordinate}#{role} {artifact.digest}"
        paths[name] = str(hub.fetch(coordinate, roles=[role])[role])
    return paths, digests


def _text(value: object) -> str:
    array = np.asarray(value)
    item = array.reshape(-1)[0] if array.shape else array.item()
    return item.decode() if isinstance(item, bytes) else str(item)


#: This worker process's open input files, by path. Opening a fresh HDF5 shard
#: costs seconds on the shared file system (a 4.8 GB THEMol Hessian shard
#: ~2.5 s), so a worker opens each input once and reads every record from it.
_OPEN: dict[str, Any] = {}


def _h5(path: str) -> Any:
    """*path*, opened read-only once per worker process."""
    import h5py

    if path not in _OPEN:
        _OPEN[path] = h5py.File(path, "r")
    return _OPEN[path]


def _read_molecule(args: tuple) -> tuple:
    """Pass 2 for one molecule: its graph and the live conformers of all its records.

    ``args`` is ``(identity, source, split, records, hydrogen_contact_limit,
    harmonic, seed)``; with a limit, a conformer with a transferred hydrogen
    (:meth:`MappedGraph.hydrogen_contacts`) is excluded as ``hydrogen_transfer``.
    A record of kind ``hessian`` becomes *harmonic*'s conformers
    (:meth:`ConformerSet.from_themol_hessian`), its random stream seeded by
    ``SHA-256(record key ‖ seed)``.
    """
    identity, source, split, records, hydrogen_contact_limit, harmonic, seed = args
    graph: MappedGraph | None = None
    smiles = ""
    parts: list[ConformerSet] = []
    excluded: list[tuple[str, str, str]] = []
    for path, kind, key in records:
        group = _h5(path)[key]
        if kind == "spice":
            conformers = ConformerSet.from_spice(key, group)
        elif kind == "hessian":
            stream = int(sort_key(key, seed)[:16], 16)
            conformers = ConformerSet.from_themol_hessian(key, group, harmonic, stream)
        else:
            conformers = ConformerSet.from_themol_scan(key, group)
        g = MappedGraph.from_smiles(conformers.mapped_smiles)
        if g.identity != identity:
            raise RuntimeError(f"{key}: identity changed between passes")
        # Every record's atoms in the first record's order: the molecule keeps
        # one topology, so a later record's geometries are renumbered onto it.
        if graph is None:
            graph, smiles = g, conformers.mapped_smiles
        order = graph.correspondence(g)
        positions = conformers.positions[:, order]
        forces = conformers.forces[:, order]
        keep = conformers.finite()
        excluded += [(key, str(c), "non_finite") for c in np.flatnonzero(~keep)]
        broken = graph.conformer_violations(positions) & keep
        excluded += [(key, str(c), "topology_changed") for c in np.flatnonzero(broken)]
        keep &= ~broken
        if hydrogen_contact_limit is not None:
            moved = graph.hydrogen_contacts(positions, hydrogen_contact_limit) & keep
            excluded += [(key, str(c), "hydrogen_transfer") for c in np.flatnonzero(moved)]
            keep &= ~moved
        parts.append(
            ConformerSet(
                smiles,
                positions[keep],
                conformers.energy[keep],
                forces[keep],
                key,
                conformers.dipole[keep],
            )
        )
    return identity, source, split, graph, parts, excluded


def _force_sign_check(parts: Sequence[ConformerSet]) -> tuple[float, int]:
    """Correlation of ``ΔE`` with ``−½(F₁ + F₂)·Δx`` along consecutive scan points."""
    de, work = [], []
    for part in parts:
        for c in range(len(part.energy) - 1):
            dx = part.positions[c + 1] - part.positions[c]
            de.append(part.energy[c + 1] - part.energy[c])
            work.append(-0.5 * float(((part.forces[c] + part.forces[c + 1]) * dx).sum()))
    if len(de) < 3:
        return float("nan"), len(de)
    return float(np.corrcoef(de, work)[0, 1]), len(de)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}", description=__doc__)
    parser.add_argument("--molhub-home", type=Path, default=None)
    parser.add_argument(
        "--fetch", action="store_true", help="Authorise downloading an input not cached here."
    )
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args(argv)
    if args.molhub_home is not None:
        config.home_dir = Path(args.molhub_home).expanduser()
    home = Path(config.home_dir)
    hub = Molhub()

    inputs = {"spice": SPICE, "themol-042": THEMOL_042, "themol-046": THEMOL_046}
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
    path_of = {"pubchem": paths["spice"], "dipeptides": paths["spice"]}
    path_of |= {"themol-042": paths["themol-042"], "themol-046": paths["themol-046"]}
    for key, source, identity, info in rows:
        if identity is None:
            exclusions.append((source, key, "", info))
            continue
        kind = "spice" if source in ("pubchem", "dipeptides") else source
        records[(source, identity)].append((path_of[source], kind, key))
        scaffold_of[identity] = info
    internal = [(i, scaffold_of[i], s) for (s, i) in records if s in ("pubchem", "themol-042")]
    external = [(i, scaffold_of[i], s) for (s, i) in records if s in ("themol-046", "dipeptides")]
    split = PretrialSplit(internal, external, CAPS, seed=SEED)
    for (source, identity), reason in split.dropped.items():
        for _, _, key in records[(source, identity)]:
            exclusions.append((source, key, "", reason))

    layout = DerivedLayout(home, subdir="derived")
    out_dir = layout.artifact_dir("molcrafts", "fugue-pretrial", "1")
    tasks = sorted(
        (
            (identity, source, name, sorted(records[(source, identity)]), None, None, SEED)
            for (source, identity), name in split.assignment.items()
        ),
        key=lambda t: (t[2], sort_key(t[0], SEED), t[1]),
    )
    t1 = time.time()
    per_split: dict[str, list[tuple]] = defaultdict(list)
    sign_parts: list[ConformerSet] = []
    with ProcessPoolExecutor(args.workers) as pool:
        for identity, source, name, graph, parts, excluded in pool.map(
            _read_molecule, tasks, chunksize=4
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
            "capped molecule counts, scaffold-disjoint train/dev/holdout-pubchem, "
            "identity-disjoint external holdouts"
        ),
        "rule": RULE_VERSION,
        "caps": CAPS,
        "filters": (
            "connected, neutral, closed shell, formal charge 0 on every atom, no isotope, "
            "2-80 atoms with H, degree <= 4, elements H B C N O F Si P S Cl Br I; conformers "
            "finite, no bond > 1.25 x covalent radii sum, no 1-4+ pair < 1.0 x radii sum; "
            f">= {MIN_CONFORMERS} conformers"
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


def _write_csv(path: Path, header: Sequence[str], rows: Sequence[Sequence[object]]) -> None:
    """A gzip CSV whose bytes depend only on the rows (no timestamp in the header)."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as handle:
        handle.write(text.getvalue().encode())


def _write_npz(
    path: Path, molecules: Sequence[tuple], extra: dict[str, np.ndarray] | None = None
) -> None:
    """The split's molecules in CSR form (:data:`NPZ_LAYOUT`), deterministic bytes.

    *extra* adds arrays under their own names (per-conformer labels a recipe
    carries beyond the layout); a name of the layout is refused.
    """

    def ptr(sizes: Sequence[int]) -> np.ndarray:
        return np.concatenate([[0], np.cumsum(np.asarray(sizes, dtype=np.int64))]).astype(np.int64)

    def cat(items: Sequence[np.ndarray], width: int | None, dtype) -> np.ndarray:
        if items:
            return np.concatenate(items).astype(dtype)
        return np.zeros((0,) if width is None else (0, width), dtype=dtype)

    graphs = [m[2] for m in molecules]
    parts = [m[3] for m in molecules]
    arrays = {
        "identity": np.asarray([m[0] for m in molecules], dtype=str),
        "scaffold": np.asarray([g.scaffold for g in graphs], dtype=str),
        "source": np.asarray([m[1] for m in molecules], dtype=str),
        "atom_ptr": ptr([g.n_atoms for g in graphs]),
        "bond_ptr": ptr([len(g.bonds) for g in graphs]),
        "angle_ptr": ptr([len(g.angles) for g in graphs]),
        "proper_ptr": ptr([len(g.propers) for g in graphs]),
        "improper_ptr": ptr([len(g.impropers) for g in graphs]),
        "conf_ptr": ptr([sum(len(p.energy) for p in ps) for ps in parts]),
        "position_ptr": ptr(
            [sum(len(p.energy) for p in ps) * g.n_atoms for g, ps in zip(graphs, parts)]
        ),
    }
    for column in ("numbers", "formal_charge", "ring_connectivity", "min_ring_size", "equi_index"):
        arrays[column] = cat([getattr(g, column) for g in graphs], None, np.int64)
    arrays["bonds"] = cat([g.bonds for g in graphs], 2, np.int64)
    arrays["bond_type"] = cat([g.bond_type for g in graphs], None, np.int64)
    arrays["in_ring"] = cat([g.in_ring for g in graphs], None, np.int64)
    arrays["angles"] = cat([g.angles for g in graphs], 3, np.int64)
    arrays["propers"] = cat([g.propers for g in graphs], 4, np.int64)
    arrays["proper_linear"] = cat([g.proper_linear for g in graphs], None, bool)
    arrays["impropers"] = cat([g.impropers for g in graphs], 4, np.int64)
    arrays["energy"] = cat([p.energy for ps in parts for p in ps], None, np.float64)
    arrays["positions"] = cat(
        [p.positions.reshape(-1, 3) for ps in parts for p in ps], 3, np.float64
    )
    arrays["forces"] = cat([p.forces.reshape(-1, 3) for ps in parts for p in ps], 3, np.float64)
    arrays["dipole"] = cat([p.dipole for ps in parts for p in ps], 3, np.float64)
    for name, values in (extra or {}).items():
        if name in arrays:
            raise ValueError(f"extra array {name!r} would replace a layout array")
        arrays[name] = values
    # np.savez stamps the wall clock into every zip entry; fixed entries keep
    # the bytes a function of the arrays alone. np.load reads either.
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(arrays):
            payload = io.BytesIO()
            np.lib.format.write_array(
                payload, np.ascontiguousarray(arrays[name]), allow_pickle=False
            )
            archive.writestr(
                zipfile.ZipInfo(f"{name}.npy", date_time=(1980, 1, 1, 0, 0, 0)), payload.getvalue()
            )


if __name__ == "__main__":
    sys.exit(main())
