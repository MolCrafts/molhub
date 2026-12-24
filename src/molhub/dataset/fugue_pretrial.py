"""The Fugue pre-trial derivation: filtered molecules, identity and scaffold keys, isolated splits.

Fugue (MolCrafts' learnable Class-I force field) trains on molecules, not on
conformers: one canonical molecular graph with every conformer the sources
hold for it. This module turns a source record — a SPICE group, a THEMol
torsion scan — into that unit and assigns it a split.

* :class:`MappedGraph` reads a mapped, explicit-hydrogen SMILES with molpy,
  applies the pre-trial's validity filter, and derives the identity key, the
  scaffold key and the topology a Class-I head reads (atom and bond features,
  angles, propers, impropers), all in atom-map order.
* :class:`HarmonicSampler` turns an equilibrium geometry and its Cartesian
  Hessian into thermally displaced conformers with harmonic energies and
  forces, so a Hessian enters training as ordinary energy and force labels.
* :class:`ConformerSet` is one source record's conformers in kcal/mol and Å
  (:meth:`ConformerSet.from_spice`, :meth:`ConformerSet.from_themol_scan`).
* :class:`PretrialSplit` is the split rule (brief §4.4): scaffold-disjoint
  train / dev / PubChem holdout, identity-disjoint external holdouts, groups
  taken in the order of ``SHA-256(scaffold ‖ seed)``.

Keys:

* **identity** — molpy canonical SMILES of the graph with aromaticity
  re-perceived, atom maps removed and no stereo.
* **scaffold** — for a molecule with a ring, the Bemis–Murcko ring-and-linker
  scaffold with elements and bond classes
  (:func:`molpy.perceive.perceive_scaffold_signature`); for an acyclic one, the
  generic chain: every heavy atom a carbon, every bond single, written as a
  canonical SMILES, so homologous chains of one shape share a group.

References:
    Bemis, G. W.; Murcko, M. A. "The properties of known drugs. 1. Molecular
    frameworks." J. Med. Chem. 1996, 39, 2887.
"""

from __future__ import annotations

import copy
import hashlib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

__all__ = [
    "FractionSplit",
    "ELEMENTS",
    "MAX_ATOMS",
    "SMALL_RING_MAX_ATOMS",
    "ConformerSet",
    "GraphRejected",
    "MappedGraph",
    "PretrialSplit",
]

#: Elements the pre-trial keeps, by atomic number: H B C N O F Si P S Cl Br I.
ELEMENTS: frozenset[int] = frozenset({1, 5, 6, 7, 8, 9, 14, 15, 16, 17, 35, 53})
#: Atom-count bounds, hydrogens included.
MIN_ATOMS = 2
MAX_ATOMS = 80
#: Largest atom degree kept.
MAX_DEGREE = 4
#: The largest ring the ring features count (ByteFF's ``MAX_RING_SIZE``).
SMALL_RING_MAX_ATOMS = 8
#: A bonded distance above this multiple of the covalent radii sum is a broken bond.
BOND_STRETCH_LIMIT = 1.25
#: A pair three or more bonds apart closer than this multiple of the radii sum is a clash.
CLASH_LIMIT = 1.0


class GraphRejected(ValueError):
    """The record fails the pre-trial filter; ``reason`` is a short stable code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


def _molpy():
    import molpy as mp

    return mp


@dataclass(frozen=True)
class MappedGraph:
    """One molecule's validated graph, keys and topology, in atom-map order.

    Build with :meth:`from_smiles`. Every array is numpy, indices 0-based in
    atom-map order (atom ``k`` is the atom mapped ``k + 1``).

    Attributes:
        identity: Canonical SMILES (no maps, no stereo, aromaticity re-perceived).
        scaffold: Scaffold key (see the module docstring).
        cyclic: Whether the molecule has a ring.
        numbers: ``(N,)`` atomic numbers.
        formal_charge: ``(N,)``.
        ring_connectivity: ``(N,)`` ring bonds at the atom (rings ≤ 8 atoms).
        min_ring_size: ``(N,)`` smallest ring ≤ 8 atoms through the atom, 0 outside.
        equi_index: ``(N,)`` topological symmetry class, named by its first member.
        bonds: ``(M, 2)``.
        bond_type: ``(M,)`` 1 single, 2 double, 3 triple, 4 aromatic.
        in_ring: ``(M,)`` 1 on a ring ≤ 8 atoms.
        angles: ``(Ma, 3)``, centre second.
        propers: ``(Mp, 4)``, second atom before the third.
        proper_linear: ``(Mp,)`` the torsion turns about a linear centre.
        impropers: ``(Mi, 4)``, centre first.
    """

    identity: str
    scaffold: str
    cyclic: bool
    numbers: np.ndarray
    formal_charge: np.ndarray
    ring_connectivity: np.ndarray
    min_ring_size: np.ndarray
    equi_index: np.ndarray
    bonds: np.ndarray
    bond_type: np.ndarray
    in_ring: np.ndarray
    angles: np.ndarray
    propers: np.ndarray
    proper_linear: np.ndarray
    impropers: np.ndarray
    covalent_radius: np.ndarray = field(repr=False)

    @property
    def n_atoms(self) -> int:
        return int(self.numbers.shape[0])

    @classmethod
    def from_smiles(cls, mapped: str) -> MappedGraph:
        """Read and validate a mapped, explicit-hydrogen SMILES.

        Raises:
            GraphRejected: The graph fails the filter (``reason`` names why).
        """
        mp = _molpy()
        try:
            mol = mp.io.smiles.read_smiles(mapped).to_atomistic()
        except Exception as error:  # molpy's SMILES errors are not one type
            raise GraphRejected("unreadable_smiles", str(error)) from error
        atoms = list(mol.atoms)
        n = len(atoms)
        if not MIN_ATOMS <= n <= MAX_ATOMS:
            raise GraphRejected("atom_count", str(n))
        if any("atom_map" not in atom for atom in atoms):
            raise GraphRejected("unmapped_atom")
        atom_map = np.asarray([int(atom["atom_map"]) for atom in atoms], dtype=np.int64)
        order = np.argsort(atom_map, kind="stable")
        if not np.array_equal(atom_map[order], np.arange(1, n + 1)):
            raise GraphRejected("atom_map_not_1_to_n")
        numbers = np.asarray([int(atom["atomic_number"]) for atom in atoms], dtype=np.int64)
        bad = sorted(set(numbers.tolist()) - ELEMENTS)
        if bad:
            raise GraphRejected("element", str(bad))
        if any(int(atom.get("isotope", 0) or 0) for atom in atoms):
            raise GraphRejected("isotope")
        charge = np.asarray([int(atom.get("formal_charge", 0) or 0) for atom in atoms])
        if np.any(charge != 0):
            raise GraphRejected("formal_charge")
        if any(int(atom.get("h_count", 0) or 0) for atom in atoms):
            raise GraphRejected("implicit_hydrogen")
        if any(int(atom.get("radical", 0) or 0) for atom in atoms):
            raise GraphRejected("radical")
        if mol.topology().n_components != 1:
            raise GraphRejected("disconnected")
        try:
            mp.perceive.assign_aromaticity(mol, reperceive=True)
        except Exception as error:
            raise GraphRejected("aromaticity", str(error)) from error
        if any(v != 0 for v in mp.perceive.perceive_valence_deficits(mol)):
            raise GraphRejected("open_shell_or_valence")
        mp.perceive.assign_small_rings(mol, SMALL_RING_MAX_ATOMS)
        frame = mol.to_frame()
        row_of = {atom: row for row, atom in enumerate(atoms)}
        new_row = atom_map - 1  # parse row -> atom-map row
        bonds_block = frame["bonds"] if "bonds" in frame else None
        if bonds_block is None:
            raise GraphRejected("no_bond")
        bi = np.asarray(bonds_block["atomi"], dtype=np.int64)
        bj = np.asarray(bonds_block["atomj"], dtype=np.int64)
        degree = np.bincount(np.concatenate([bi, bj]), minlength=n)
        if degree.max() > MAX_DEGREE:
            raise GraphRejected("degree", str(int(degree.max())))
        bond_type = np.asarray(bonds_block["bond_type"], dtype=np.int64)
        if not set(bond_type.tolist()) <= {1, 2, 3, 4}:
            raise GraphRejected("bond_type", str(sorted(set(bond_type.tolist()))))
        in_ring = (np.asarray(bonds_block["small_ring_size"], dtype=np.int64) > 0).astype(np.int64)
        ring_ends = np.concatenate([bi[in_ring == 1], bj[in_ring == 1]])
        ring_connectivity = np.bincount(ring_ends, minlength=n).astype(np.int64)
        min_ring_size = np.asarray(frame["atoms"]["small_ring_size"], dtype=np.int64)

        mp.perceive.assign_symmetry_classes(mol)
        parsed_class = np.asarray([atom["symmetry_class"] for atom in atoms], dtype=np.int64)[order]
        first: dict[int, int] = {}
        equi_index = np.asarray(
            [first.setdefault(int(c), k) for k, c in enumerate(parsed_class)], dtype=np.int64
        )

        linear = {
            tuple(row_of[atom] for atom in quad)
            for quad in mp.perceive.perceive_linear_dihedrals(mol)
        }
        linear |= {quad[::-1] for quad in linear}
        graph = copy.copy(mol)
        graph.generate_topology(gen_angle=True, gen_dihedral=True, gen_improper=True)
        topo = graph.to_frame()

        def rows(block: str, width: int) -> np.ndarray:
            columns = ("atomi", "atomj", "atomk", "atoml")[:width]
            if block not in topo:
                return np.zeros((0, width), dtype=np.int64)
            return np.stack(
                [np.asarray(topo[block][c], dtype=np.int64) for c in columns], axis=1
            ).reshape(-1, width)

        angles = rows("angles", 3)
        dihedrals = rows("dihedrals", 4)
        impropers = rows("impropers", 4)
        proper_linear = np.asarray(
            [tuple(int(a) for a in row) in linear for row in dihedrals], dtype=bool
        )
        propers = new_row[dihedrals] if len(dihedrals) else dihedrals
        flip = propers[:, 1] > propers[:, 2]
        propers[flip] = propers[flip][:, ::-1]

        identity, scaffold, cyclic = cls._keys(mol)
        radius = np.asarray(
            [float(mp.Element.by_number(int(z)).covalent) for z in numbers[order]], dtype=np.float64
        )
        return cls(
            identity=identity,
            scaffold=scaffold,
            cyclic=cyclic,
            numbers=numbers[order],
            formal_charge=charge[order].astype(np.int64),
            ring_connectivity=ring_connectivity[order],
            min_ring_size=min_ring_size[order],
            equi_index=equi_index,
            bonds=np.stack([new_row[bi], new_row[bj]], axis=1),
            bond_type=bond_type,
            in_ring=in_ring,
            angles=new_row[angles] if len(angles) else angles,
            propers=propers,
            proper_linear=proper_linear,
            impropers=new_row[impropers] if len(impropers) else impropers,
            covalent_radius=radius,
        )

    @classmethod
    def combine(cls, first: MappedGraph, second: MappedGraph) -> MappedGraph:
        """Two molecules as one graph of two components: *first*'s atoms, then *second*'s.

        The topology lists are the two molecules', with *second*'s indices
        shifted by ``first.n_atoms``; no term spans the two. The identity and
        scaffold join the two keys in sorted order with ``"."``, so a pair has
        one key whichever molecule comes first; ``cyclic`` is either's.
        """
        n = first.n_atoms

        def cat(name: str, shift: bool) -> np.ndarray:
            a, b = getattr(first, name), getattr(second, name)
            return np.concatenate([a, b + n if shift else b]).astype(a.dtype)

        return cls(
            identity=".".join(sorted((first.identity, second.identity))),
            scaffold=".".join(sorted((first.scaffold, second.scaffold))),
            cyclic=first.cyclic or second.cyclic,
            numbers=cat("numbers", False),
            formal_charge=cat("formal_charge", False),
            ring_connectivity=cat("ring_connectivity", False),
            min_ring_size=cat("min_ring_size", False),
            equi_index=cat("equi_index", True),
            bonds=cat("bonds", True),
            bond_type=cat("bond_type", False),
            in_ring=cat("in_ring", False),
            angles=cat("angles", True),
            propers=cat("propers", True),
            proper_linear=cat("proper_linear", False),
            impropers=cat("impropers", True),
            covalent_radius=cat("covalent_radius", False),
        )

    @staticmethod
    def _keys(mol) -> tuple[str, str, bool]:
        """``(identity, scaffold, cyclic)`` of an aromaticity-perceived graph."""
        mp = _molpy()
        bare = copy.copy(mol)
        for atom in bare.atoms:
            if "atom_map" in atom:
                del atom["atom_map"]
        identity = mp.io.smiles.write_smiles(bare, canonical=True, include_stereo=False)
        atoms, edges = mp.perceive.perceive_scaffold_signature(mol)
        if atoms:
            return identity, "ring:" + repr((tuple(atoms), tuple(edges))), True
        heavy, heavy_edges = mp.perceive.perceive_scaffold_signature(mol, acyclic_heavy=True)
        return identity, "chain:" + _generic_chain(len(heavy), heavy_edges), False

    def correspondence(self, other: MappedGraph) -> np.ndarray:
        """Atom ``i`` of this graph is atom ``order[i]`` of ``other``.

        Two records of one molecule (two THEMol scans, two SPICE groups) number
        its atoms by their own maps; their geometries enter one conformer set
        only after ``positions[:, order]``. Any isomorphism that keeps elements
        and bond types will do: two differ by an automorphism of the graph,
        under which every Class-I term is unchanged.

        Raises:
            GraphRejected: ``"isomorphism"`` when the graphs are not isomorphic
                (a different molecule under the same identity key).
        """
        import networkx as nx
        from networkx.algorithms.isomorphism import GraphMatcher

        def as_nx(g: MappedGraph) -> nx.Graph:
            h = nx.Graph()
            h.add_nodes_from((i, {"z": int(z)}) for i, z in enumerate(g.numbers))
            h.add_edges_from(
                (int(i), int(j), {"t": int(b)}) for (i, j), b in zip(g.bonds, g.bond_type)
            )
            return h

        matcher = GraphMatcher(
            as_nx(self),
            as_nx(other),
            node_match=lambda a, b: a["z"] == b["z"],
            edge_match=lambda a, b: a["t"] == b["t"],
        )
        mapping = next(matcher.isomorphisms_iter(), None)
        if mapping is None:
            raise GraphRejected("isomorphism")
        return np.asarray([mapping[i] for i in range(self.n_atoms)], dtype=np.int64)

    def topological_distance(self) -> np.ndarray:
        """``(N, N)`` bond-count distance (``N + 1`` where unreachable)."""
        n = self.n_atoms
        dist = np.full((n, n), n + 1, dtype=np.int64)
        np.fill_diagonal(dist, 0)
        neighbours: list[list[int]] = [[] for _ in range(n)]
        for i, j in self.bonds.tolist():
            neighbours[i].append(j)
            neighbours[j].append(i)
        for source in range(n):
            frontier = [source]
            depth = 0
            while frontier:
                depth += 1
                nxt = []
                for a in frontier:
                    for b in neighbours[a]:
                        if dist[source, b] > depth:
                            dist[source, b] = depth
                            nxt.append(b)
                frontier = nxt
        return dist

    def conformer_violations(self, positions: np.ndarray) -> np.ndarray:
        """``(C,)`` bool: the conformer breaks a bond or clashes (the topology is not fixed).

        A bond longer than :data:`BOND_STRETCH_LIMIT` times the covalent radii
        sum is broken; a pair three or more bonds apart closer than
        :data:`CLASH_LIMIT` times the sum is a clash.
        """
        positions = np.asarray(positions, dtype=np.float64)
        radii = self.covalent_radius
        i, j = self.bonds[:, 0], self.bonds[:, 1]
        r_bond = np.linalg.norm(positions[:, i] - positions[:, j], axis=-1)
        broken = (r_bond > BOND_STRETCH_LIMIT * (radii[i] + radii[j])).any(axis=1)
        far = np.argwhere(np.triu(self.topological_distance() >= 3, k=1))
        if len(far) == 0:
            return broken
        a, b = far[:, 0], far[:, 1]
        r_pair = np.linalg.norm(positions[:, a] - positions[:, b], axis=-1)
        clash = (r_pair < CLASH_LIMIT * (radii[a] + radii[b])).any(axis=1)
        return broken | clash

    def hydrogen_contacts(self, positions: np.ndarray, limit: float) -> np.ndarray:
        """``(C,)`` bool: a hydrogen sits on an atom it is not bonded to (a proton transfer).

        A hydrogen closer than *limit* times the covalent radii sum to any atom
        it is not bonded to has moved onto that atom. :meth:`conformer_violations`
        misses the transfer when the acceptor is two or three bonds away (its
        clash test reads only pairs three or more bonds apart, at the bonded
        distance itself) and the donor bond has not yet stretched past
        :data:`BOND_STRETCH_LIMIT`.
        """
        positions = np.asarray(positions, dtype=np.float64)
        radii = self.covalent_radius
        bonded = np.eye(self.n_atoms, dtype=bool)
        bonded[self.bonds[:, 0], self.bonds[:, 1]] = True
        bonded[self.bonds[:, 1], self.bonds[:, 0]] = True
        hydrogen = self.numbers == 1
        pairs = np.argwhere(np.triu((hydrogen[:, None] | hydrogen[None]) & ~bonded, k=1))
        if len(pairs) == 0:
            return np.zeros(len(positions), dtype=bool)
        a, b = pairs[:, 0], pairs[:, 1]
        r_pair = np.linalg.norm(positions[:, a] - positions[:, b], axis=-1)
        return (r_pair < limit * (radii[a] + radii[b])).any(axis=1)


def _generic_chain(n: int, edges: Sequence[tuple[int, int, int]]) -> str:
    """Canonical SMILES of an *n*-atom tree of carbons joined by single bonds."""
    mp = _molpy()
    if n == 0:
        return ""
    neighbours: list[list[int]] = [[] for _ in range(n)]
    for i, j, _ in edges:
        neighbours[int(i)].append(int(j))
        neighbours[int(j)].append(int(i))
    seen = [False] * n

    def walk(a: int) -> str:
        seen[a] = True
        children = [walk(b) for b in neighbours[a] if not seen[b]]
        if not children:
            return "C"
        return "C" + "".join(f"({c})" for c in children[:-1]) + children[-1]

    text = walk(0)
    if not all(seen):
        raise GraphRejected("disconnected_skeleton")
    return mp.io.smiles.write_smiles(
        mp.io.smiles.read_smiles(text).to_atomistic(), canonical=True, include_stereo=False
    )


@dataclass(frozen=True)
class HarmonicSampler:
    """Thermal normal-mode displacements about a minimum, labelled by its Hessian.

    For a geometry ``x0`` at a minimum with Cartesian Hessian ``H``, the
    harmonic surface is ``E(x0 + d) = ½ dᵀHd`` and ``F = −Hd``. Each sample
    draws every kept normal mode's mass-weighted amplitude from its classical
    Boltzmann distribution, ``q_i ~ N(0, kT / λ_i)``, so every mode carries
    ``kT / 2`` on average whatever its stiffness: fitting these forces fits the
    Hessian with the soft (angle, out-of-plane) modes weighed like the stiff
    stretches, the role of ByteFF's relative-error Hessian loss (Zheng et al.,
    Chem. Sci. 2025, doi:10.1039/D4SC06640E). ``x0`` itself is the first
    conformer, with zero energy and force: the minimum fixes the equilibrium
    lengths and angles, the samples the curvatures.

    Translations and rotations are projected out of the mass-weighted Hessian
    first (a stored Hessian at a not quite stationary geometry is not exactly
    invariant), so the labels carry no net force or torque. A mode is dropped
    when its thermal root-mean-square displacement of some atom exceeds *cap*:
    there the surface is anharmonic (hindered rotors, ring puckers), which the
    torsion scans cover.

    Attributes:
        conformers: Displaced samples per molecule (the minimum is added).
        kT: kcal/mol, the sampling temperature's energy.
        cap: Å, the largest thermal RMS atom displacement a kept mode may have.
    """

    conformers: int
    kT: float
    cap: float

    def sample(
        self, numbers: np.ndarray, positions: np.ndarray, hessian: np.ndarray, seed: int
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(positions (C, N, 3) Å, energy (C,) kcal/mol, forces (C, N, 3))``.

        ``C = conformers + 1``: the minimum, then the displaced samples.

        Args:
            numbers: ``(N,)`` atomic numbers.
            positions: ``(N, 3)`` Å, the minimum.
            hessian: ``(3N, 3N)`` kcal/(mol·Å²), Cartesian, atom-major.
            seed: The random stream's seed; one seed, one set of samples.
        """
        mp = _molpy()
        n = len(numbers)
        mass = np.asarray([mp.Element.by_number(int(z)).mass for z in numbers], dtype=np.float64)
        w = np.repeat(1.0 / np.sqrt(mass), 3)  # (3N,) mass-weighting
        h = 0.5 * (hessian + hessian.T)
        rigid = self._rigid_basis(mass, positions)
        projector = np.eye(3 * n) - rigid @ rigid.T
        hm = projector @ (w[:, None] * h * w[None, :]) @ projector
        lam, modes = np.linalg.eigh(hm)
        positive = lam > 1e-8 * max(float(np.abs(lam).max()), 1.0)
        amplitude = np.sqrt(self.kT / np.where(positive, lam, 1.0))  # (3N,) mass-weighted
        cart = (w[:, None] * modes).reshape(n, 3, 3 * n)  # Cartesian shape of each mode
        rms = amplitude * np.linalg.norm(cart, axis=1).max(axis=0)
        keep = positive & (rms <= self.cap)
        rng = np.random.default_rng(seed)
        q = rng.standard_normal((self.conformers, int(keep.sum()))) * amplitude[keep]
        d = (q @ modes[:, keep].T) * w  # (K, 3N) Cartesian
        hc = hm / (w[:, None] * w[None, :])  # the projected Hessian, Cartesian again
        energy = 0.5 * np.einsum("ki,ij,kj->k", d, hc, d)
        forces = -d @ hc
        zeros = np.zeros((1, n, 3))
        return (
            np.concatenate([positions[None], positions[None] + d.reshape(-1, n, 3)]),
            np.concatenate([[0.0], energy]),
            np.concatenate([zeros, forces.reshape(-1, n, 3)]),
        )

    @staticmethod
    def _rigid_basis(mass: np.ndarray, positions: np.ndarray) -> np.ndarray:
        """``(3N, r)`` orthonormal mass-weighted translations and rotations (``r`` 5 or 6)."""
        root = np.sqrt(mass)
        centred = positions - (mass[:, None] * positions).sum(0) / mass.sum()
        vectors = []
        for axis in np.eye(3):
            vectors.append((root[:, None] * axis[None, :]).reshape(-1))
            vectors.append((root[:, None] * np.cross(axis[None, :], centred)).reshape(-1))
        u, sigma, _ = np.linalg.svd(np.stack(vectors, axis=1), full_matrices=False)
        return u[:, sigma > 1e-8 * sigma.max()]


@dataclass(frozen=True)
class ConformerSet:
    """The conformers of one source record, in atom-map order.

    Attributes:
        mapped_smiles: The record's mapped SMILES.
        positions: ``(C, N, 3)`` Å.
        energy: ``(C,)`` kcal/mol.
        forces: ``(C, N, 3)`` kcal/(mol·Å).
        record: The source record's key.
        dipole: ``(C, 3)`` e·Å, the SCF dipole about the origin where the source
            has one (SPICE), else NaN. A diagnostic, never a training label.
    """

    mapped_smiles: str
    positions: np.ndarray
    energy: np.ndarray
    forces: np.ndarray
    record: str
    dipole: np.ndarray

    @staticmethod
    def shared_reference(
        parts: Sequence[ConformerSet], *, tolerance: float
    ) -> tuple[list[ConformerSet], list[ConformerSet]]:
        """Split one molecule's records into those on a common energy zero and the rest.

        Relative energies of a molecule are taken across all its records, which
        holds only if every record has the same absolute reference. Two records
        of one molecule computed with a different basis or core treatment for
        an element (THEMol iodine: a constant offset near 40,960 kcal/mol) do
        not. Records are grouped by their lowest energy, a record joining the
        first group whose lowest energy lies within *tolerance* kcal/mol of its
        own; the group with the most conformers is kept (the earlier on a tie).
        A record left with no conformers carries no energy and is kept.

        Args:
            parts: The molecule's records, in a fixed order.
            tolerance: kcal/mol; far above any physical spread between the
                minima of one molecule's scans, far below a reference offset.

        Returns:
            ``(kept, dropped)``, each in input order.
        """
        groups: list[list[int]] = []
        empty = {i for i, part in enumerate(parts) if len(part.energy) == 0}
        for i, part in enumerate(parts):
            if i in empty:
                continue
            low = float(part.energy.min())
            for group in groups:
                if abs(float(parts[group[0]].energy.min()) - low) <= tolerance:
                    group.append(i)
                    break
            else:
                groups.append([i])
        size = [sum(len(parts[i].energy) for i in g) for g in groups]
        keep = empty | (set(groups[size.index(max(size))]) if groups else set())
        return (
            [p for i, p in enumerate(parts) if i in keep],
            [p for i, p in enumerate(parts) if i not in keep],
        )

    @staticmethod
    def energy_outliers(
        parts: Sequence[ConformerSet], *, limit: float
    ) -> tuple[list[ConformerSet], list[tuple[str, int]]]:
        """Drop conformers more than *limit* kcal/mol from the molecule's median energy.

        The median is over every conformer of the molecule's records, which must
        share one energy zero (:meth:`shared_reference` first). A conformer whose
        geometry keeps the topology but whose energy lies hundreds of kcal/mol
        from the rest of a thermal sample is not on the molecule's ground-state
        surface (an SCF solution on another state).

        Args:
            parts: The molecule's records.
            limit: kcal/mol; far above the physical spread of one molecule's
                conformers.

        Returns:
            ``(kept, dropped)``: the records without their outliers, in input
            order, and ``(record, index)`` of each dropped conformer, the index
            counting the record's conformers as *parts* holds them.
        """
        if sum(len(part.energy) for part in parts) == 0:
            return list(parts), []
        median = float(np.median(np.concatenate([part.energy for part in parts])))
        kept: list[ConformerSet] = []
        dropped: list[tuple[str, int]] = []
        for part in parts:
            out = np.abs(part.energy - median) > limit
            dropped += [(part.record, int(c)) for c in np.flatnonzero(out)]
            kept.append(
                ConformerSet(
                    part.mapped_smiles,
                    part.positions[~out],
                    part.energy[~out],
                    part.forces[~out],
                    part.record,
                    part.dipole[~out],
                )
            )
        return kept, dropped

    @classmethod
    def from_spice(cls, key: str, group: Any) -> ConformerSet:
        """One SPICE group: Bohr → Å, Hartree → kcal/mol, forces = −gradient.

        Atom order: SPICE's ``atomic_numbers`` follow the SMILES atom maps
        (atom ``k`` is mapped ``k + 1``); :meth:`check_numbers` verifies it.
        """
        hartree, bohr = _spice_units()
        smiles = _text(group["smiles"])
        positions = np.asarray(group["conformations"], dtype=np.float64) * bohr
        energy = np.asarray(group["dft_total_energy"], dtype=np.float64).reshape(-1) * hartree
        gradient = np.asarray(group["dft_total_gradient"], dtype=np.float64)
        forces = -gradient * (hartree / bohr)
        # SPICE's scf_dipole is in e·Bohr (QCArchive atomic units).
        dipole = np.asarray(group["scf_dipole"], dtype=np.float64).reshape(-1, 3) * bohr
        return cls(smiles, positions, energy, forces, key, dipole)

    @classmethod
    def from_themol_scan(cls, key: str, group: Any) -> ConformerSet:
        """One THEMol torsion scan: already Å, kcal/mol and kcal/(mol·Å) forces."""
        smiles = _text(group["mapped_isomeric_smiles"])
        children = sorted(
            (name for name in group.keys() if str(name).startswith("constraint ")),
            key=lambda name: int(str(name).split(" ", 1)[1]),
        )
        positions = np.stack([np.asarray(group[c]["coords"], dtype=np.float64) for c in children])
        energy = np.asarray(
            [float(np.asarray(group[c]["energy"]).reshape(-1)[0]) for c in children]
        )
        forces = np.stack([np.asarray(group[c]["forces"], dtype=np.float64) for c in children])
        dipole = np.full((len(children), 3), np.nan)
        return cls(smiles, positions, energy, forces, key, dipole)

    @classmethod
    def from_themol_hessian(
        cls, key: str, group: Any, sampler: HarmonicSampler, seed: int
    ) -> ConformerSet:
        """One THEMol Hessian record: the minimum and *sampler*'s harmonic conformers.

        The energies are harmonic ones about the minimum (zero there), not
        absolute; the record is its own molecule entry, so they are only ever
        compared with each other.
        """
        smiles = _text(group["mapped_isomeric_smiles"])
        numbers = np.asarray(group["atomic_numbers"]).reshape(-1)
        positions, energy, forces = sampler.sample(
            numbers,
            np.asarray(group["coords"], dtype=np.float64),
            np.asarray(group["hessian"], dtype=np.float64),
            seed,
        )
        dipole = np.full((len(energy), 3), np.nan)
        return cls(smiles, positions, energy, forces, key, dipole)

    def check_numbers(self, numbers: np.ndarray, stored: np.ndarray) -> None:
        """Refuse a record whose stored atomic numbers disagree with the mapped graph."""
        if not np.array_equal(np.asarray(numbers), np.asarray(stored).reshape(-1)):
            raise GraphRejected("atom_order_mismatch", self.record)

    def finite(self) -> np.ndarray:
        """``(C,)`` bool: every position, energy and force is finite."""
        return (
            np.isfinite(self.positions).all(axis=(1, 2))
            & np.isfinite(self.energy)
            & np.isfinite(self.forces).all(axis=(1, 2))
        )


def _text(value: object) -> str:
    array = np.asarray(value)
    item = array.reshape(-1)[0] if array.shape else array.item()
    return item.decode() if isinstance(item, bytes) else str(item)


def _spice_units() -> tuple[float, float]:
    """``(kcal/mol per Hartree, Å per Bohr)`` from molpy's unit registry."""
    from molpy.core import UnitRegistry

    units = UnitRegistry()
    hartree = (1.0 * units.parse("hartree")).to("kilocalorie_per_mole").value
    bohr = (1.0 * units.parse("bohr")).to("angstrom").value
    return float(hartree), float(bohr)


def sort_key(text: str, seed: str) -> str:
    """``SHA-256(text ‖ seed)`` as hex: the order groups and molecules are taken in."""
    return hashlib.sha256((text + seed).encode()).hexdigest()


@dataclass
class _Molecule:
    identity: str
    scaffold: str
    source: str


class PretrialSplit:
    """The pre-trial split rule (brief §4.4).

    Args:
        internal: ``(identity, scaffold, source)`` of every candidate of the
            internal sources (``"pubchem"``, ``"themol-042"``), one per identity.
        external: ``(identity, scaffold, source)`` of every candidate of the
            external holdout sources (``"themol-046"``, ``"dipeptides"``).
        caps: ``{split: {source: cap}}`` for ``train``, ``dev``,
            ``holdout-pubchem``, ``holdout-themol-046``, ``holdout-dipeptides``.
        seed: Text appended before hashing.

    The external holdouts take their first ``cap`` identities in
    ``SHA-256(identity ‖ seed)`` order. Every internal identity equal to *any*
    external candidate's identity is removed. The remaining internal
    molecules are grouped by scaffold and the groups are walked in
    ``SHA-256(scaffold ‖ seed)`` order, each group going whole to the first of
    PubChem holdout, dev, train whose caps are not yet met; a molecule whose
    source has no room left in that split is dropped, never moved, so no
    scaffold crosses splits.
    """

    ORDER = ("holdout-pubchem", "dev", "train")

    def __init__(
        self,
        internal: Iterable[tuple[str, str, str]],
        external: Iterable[tuple[str, str, str]],
        caps: Mapping[str, Mapping[str, int]],
        *,
        seed: str,
    ) -> None:
        self.seed = seed
        self.caps = {split: dict(c) for split, c in caps.items()}
        self.assignment: dict[tuple[str, str], str] = {}
        self.dropped: dict[tuple[str, str], str] = {}
        external_identities: set[str] = set()
        by_source: dict[str, list[_Molecule]] = defaultdict(list)
        for identity, scaffold, source in external:
            external_identities.add(identity)
            by_source[source].append(_Molecule(identity, scaffold, source))
        for source, molecules in by_source.items():
            split = f"holdout-{source}"
            cap = self.caps[split][source]
            molecules.sort(key=lambda m: sort_key(m.identity, seed))
            for rank, m in enumerate(molecules):
                key = (source, m.identity)
                if rank < cap:
                    self.assignment[key] = split
                else:
                    self.dropped[key] = "external_over_cap"
        groups: dict[str, list[_Molecule]] = defaultdict(list)
        for identity, scaffold, source in internal:
            key = (source, identity)
            if identity in external_identities:
                self.dropped[key] = "identity_in_external_holdout"
                continue
            groups[scaffold].append(_Molecule(identity, scaffold, source))
        filled = {split: defaultdict(int) for split in self.caps}
        for scaffold in sorted(groups, key=lambda s: sort_key(s, seed)):
            split = next(
                (
                    s
                    for s in self.ORDER
                    if any(filled[s][src] < cap for src, cap in self.caps[s].items())
                ),
                None,
            )
            members = sorted(groups[scaffold], key=lambda m: sort_key(m.identity, seed))
            for m in members:
                key = (m.source, m.identity)
                if split is None:
                    self.dropped[key] = "caps_met"
                elif filled[split][m.source] < self.caps[split].get(m.source, 0):
                    filled[split][m.source] += 1
                    self.assignment[key] = split
                else:
                    self.dropped[key] = f"no_room_in_{split}"

    def counts(self) -> dict[str, dict[str, int]]:
        """``{split: {source: molecules}}``."""
        out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for (source, _), split in self.assignment.items():
            out[split][source] += 1
        return {split: dict(c) for split, c in out.items()}


class FractionSplit:
    """The open split rule (Fugue training on every eligible molecule).

    Args:
        internal: ``(identity, scaffold, source)`` of every candidate of the
            internal sources, one per ``(source, identity)``.
        external: ``(identity, scaffold, source)`` of the external holdout
            candidates (a THEMol shard no internal record comes from).
        fractions: Share of the internal *molecules* for ``holdout`` and
            ``dev``; ``train`` takes the rest.
        external_caps: Molecules kept, per external source.
        seed: Text appended before hashing.
        anchor: Scaffold → split (``train`` / ``dev`` / ``holdout``) of an
            earlier derivation that this one extends. An internal molecule whose
            scaffold is anchored takes that split; only the other scaffolds are
            walked, against the shares of their own molecule count. A model
            trained on the earlier ``train`` then never meets one of its
            training scaffolds in this ``dev`` or ``holdout``.

    Internal molecules are grouped by scaffold; the groups are walked in
    ``SHA-256(scaffold ‖ seed)`` order and each goes whole to ``holdout`` until
    that split holds its share, then to ``dev``, then to ``train``, so no
    scaffold crosses splits and nothing is dropped. An external candidate whose
    identity occurs among the internal molecules is dropped
    (``identity_in_internal``); of the rest, each source keeps its first
    ``external_caps[source]`` identities in ``SHA-256(identity ‖ seed)`` order and drops
    the others (``external_over_cap``). The external holdout is named
    ``holdout-<source>``.
    """

    ORDER = ("holdout", "dev", "train")

    def __init__(
        self,
        internal: Iterable[tuple[str, str, str]],
        external: Iterable[tuple[str, str, str]],
        *,
        fractions: Mapping[str, float],
        external_caps: Mapping[str, int],
        seed: str,
        anchor: Mapping[str, str] | None = None,
    ) -> None:
        self.seed = seed
        anchor = anchor or {}
        self.assignment: dict[tuple[str, str], str] = {}
        self.dropped: dict[tuple[str, str], str] = {}
        groups: dict[str, list[_Molecule]] = defaultdict(list)
        internal_identities: set[str] = set()
        for identity, scaffold, source in internal:
            internal_identities.add(identity)
            groups[scaffold].append(_Molecule(identity, scaffold, source))
        for scaffold in [s for s in groups if s in anchor]:
            for m in groups.pop(scaffold):
                self.assignment[(m.source, m.identity)] = anchor[scaffold]
        total = sum(len(g) for g in groups.values())
        quota = {s: int(round(fractions.get(s, 0.0) * total)) for s in ("holdout", "dev")}
        filled = {s: 0 for s in self.ORDER}
        for scaffold in sorted(groups, key=lambda s: sort_key(s, seed)):
            split = next(
                (s for s in ("holdout", "dev") if filled[s] < quota[s]),
                "train",
            )
            for m in groups[scaffold]:
                self.assignment[(m.source, m.identity)] = split
            filled[split] += len(groups[scaffold])
        by_source: dict[str, list[_Molecule]] = defaultdict(list)
        for identity, scaffold, source in external:
            if identity in internal_identities:
                self.dropped[(source, identity)] = "identity_in_internal"
                continue
            by_source[source].append(_Molecule(identity, scaffold, source))
        for source, molecules in by_source.items():
            molecules.sort(key=lambda m: sort_key(m.identity, seed))
            for rank, m in enumerate(molecules):
                key = (source, m.identity)
                if rank < external_caps[source]:
                    self.assignment[key] = f"holdout-{source}"
                else:
                    self.dropped[key] = "external_over_cap"

    def counts(self) -> dict[str, dict[str, int]]:
        """``{split: {source: molecules}}``."""
        out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for (source, _), split in self.assignment.items():
            out[split][source] += 1
        return {split: dict(c) for split, c in out.items()}
