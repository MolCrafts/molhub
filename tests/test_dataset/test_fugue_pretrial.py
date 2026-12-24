"""Fugue pre-trial derivation: the filter, the keys and the split rule."""

from __future__ import annotations

import numpy as np
import pytest

from molhub.dataset.fugue_pretrial import (
    ConformerSet,
    GraphRejected,
    HarmonicSampler,
    MappedGraph,
    PretrialSplit,
)

ETHANOL = "[C:1]([H:4])([H:5])([H:6])[C:2]([H:7])([H:8])[O:3][H:9]"
PROPANOL = "[C:1]([H:5])([H:6])([H:7])[C:2]([H:8])([H:9])[C:3]([H:10])([H:11])[O:4][H:12]"
BENZYL_AROMATIC = (
    "[c:1]1([H:7])[c:2]([H:8])[c:3]([H:9])[c:4]([H:10])[c:5]([H:11])[c:6]1"
    "[C:12]([H:13])([H:14])[O:15][H:16]"
)
BENZYL_KEKULE = (
    "[C:1]1([H:7])=[C:2]([H:8])[C:3]([H:9])=[C:4]([H:10])[C:5]([H:11])=[C:6]1"
    "[C:12]([H:13])([H:14])[O:15][H:16]"
)
TOLUENE = (
    "[c:1]1([H:7])[c:2]([H:8])[c:3]([H:9])[c:4]([H:10])[c:5]([H:11])[c:6]1"
    "[C:12]([H:13])([H:14])[H:15]"
)


class TestMappedGraph:
    def test_identity_ignores_kekule_phase_and_atom_order(self):
        a = MappedGraph.from_smiles(BENZYL_AROMATIC)
        b = MappedGraph.from_smiles(BENZYL_KEKULE)
        assert a.identity == b.identity and a.scaffold == b.scaffold

    def test_ring_scaffold_shared_by_substituent_variants(self):
        assert (
            MappedGraph.from_smiles(TOLUENE).scaffold
            == MappedGraph.from_smiles(BENZYL_AROMATIC).scaffold
        )
        assert MappedGraph.from_smiles(TOLUENE).cyclic

    def test_acyclic_scaffold_is_generic_chain(self):
        ethanol = MappedGraph.from_smiles(ETHANOL)
        propanol = MappedGraph.from_smiles(PROPANOL)
        assert not ethanol.cyclic
        assert ethanol.scaffold != propanol.scaffold
        # heavy atoms become carbon: ethanol's C-C-O is propane's skeleton
        propane = "[C:1]([H:4])([H:5])([H:6])[C:2]([H:7])([H:8])[C:3]([H:9])([H:10])[H:11]"
        assert MappedGraph.from_smiles(propane).scaffold == ethanol.scaffold

    def test_topology_in_atom_map_order(self):
        g = MappedGraph.from_smiles(ETHANOL)
        assert g.numbers.tolist() == [6, 6, 8, 1, 1, 1, 1, 1, 1]
        assert len(g.bonds) == 8 and len(g.angles) == 13 and len(g.propers) == 12
        assert g.equi_index.tolist()[3:6] == [3, 3, 3]

    @pytest.mark.parametrize(
        ("smiles", "reason"),
        [
            ("[O-:1][H:2]", "formal_charge"),
            ("[C:1]([H:2])([H:3])([H:4])[H:5].[O:6]([H:7])[H:8]", "disconnected"),
            ("[Na:1][Cl:2]", "element"),
            ("[13C:1]([H:2])([H:3])([H:4])[H:5]", "isotope"),
        ],
    )
    def test_filter(self, smiles, reason):
        with pytest.raises(GraphRejected) as caught:
            MappedGraph.from_smiles(smiles)
        assert caught.value.reason == reason

    def test_broken_bond_flags_conformer(self):
        g = MappedGraph.from_smiles(ETHANOL)
        xyz = np.zeros((2, 9, 3))
        xyz[:, :, 0] = np.arange(9) * 1.0  # a line, 1 Å apart: every bond reasonable or long
        xyz[1, 2, 0] = 50.0  # oxygen far away
        flags = g.conformer_violations(xyz)
        assert bool(flags[1])

    def test_transferred_hydrogen_flags_conformer(self):
        g = MappedGraph.from_smiles(ETHANOL)
        # C1 C2 O3, then H4-H6 on C1, H7-H8 on C2, H9 on O3 (Å).
        xyz = np.array(
            [
                [0.00, 0.00, 0.00],
                [1.52, 0.00, 0.00],
                [2.00, 1.35, 0.00],
                [-0.37, 1.03, 0.00],
                [-0.37, -0.51, 0.89],
                [-0.37, -0.51, -0.89],
                [1.89, -0.51, 0.89],
                [1.89, -0.51, -0.89],
                [2.95, 1.30, 0.00],
            ]
        )
        moved = xyz.copy()
        moved[8] = xyz[0] + [0.0, 0.0, -1.05]  # the hydroxyl hydrogen now on C1
        flags = g.hydrogen_contacts(np.stack([xyz, moved]), 1.2)
        assert flags.tolist() == [False, True]


class TestConformerSet:
    def test_spice_units_and_force_sign(self):
        group = {
            "smiles": np.asarray([ETHANOL.encode()], dtype=object),
            "conformations": np.ones((2, 9, 3)),
            "dft_total_energy": np.asarray([-1.0, -1.001]),
            "dft_total_gradient": np.ones((2, 9, 3)),
            "scf_dipole": np.ones((2, 3)),
        }
        c = ConformerSet.from_spice("k", group)
        assert abs(c.positions[0, 0, 0] - 0.529177210903) < 1e-9
        assert abs((c.energy[0] - c.energy[1]) - 0.001 * 627.5094740630558) < 1e-6
        assert c.forces[0, 0, 0] < 0


class TestPretrialSplit:
    CAPS = {
        "train": {"pubchem": 2, "themol-042": 2},
        "dev": {"pubchem": 1, "themol-042": 1},
        "holdout-pubchem": {"pubchem": 1},
        "holdout-themol-046": {"themol-046": 1},
        "holdout-dipeptides": {"dipeptides": 1},
    }

    def test_scaffolds_do_not_cross_and_external_identities_removed(self):
        internal = [(f"p{i}", f"s{i % 4}", "pubchem") for i in range(12)]
        internal += [(f"t{i}", f"s{i % 5}", "themol-042") for i in range(12)]
        internal += [("x", "s9", "pubchem")]
        external = [("x", "s9", "themol-046"), ("d1", "s1", "dipeptides")]
        split = PretrialSplit(internal, external, self.CAPS, seed="20261218")
        by_split: dict[str, set[str]] = {}
        scaffold = {i: s for i, s, _ in internal}
        for (source, identity), name in split.assignment.items():
            if source in ("pubchem", "themol-042"):
                by_split.setdefault(name, set()).add(scaffold[identity])
        names = list(by_split)
        for a in names:
            for b in names:
                if a < b:
                    assert not by_split[a] & by_split[b]
        assert split.dropped[("pubchem", "x")] == "identity_in_external_holdout"
        assert split.assignment[("themol-046", "x")] == "holdout-themol-046"
        counts = split.counts()
        assert counts["holdout-pubchem"]["pubchem"] <= 1 and counts["train"]["pubchem"] <= 2

    def test_deterministic(self):
        internal = [(f"p{i}", f"s{i % 3}", "pubchem") for i in range(9)]
        a = PretrialSplit(internal, [], self.CAPS, seed="1").assignment
        b = PretrialSplit(list(reversed(internal)), [], self.CAPS, seed="1").assignment
        assert a == b


class TestCorrespondence:
    def test_renumbered_record_maps_back(self):
        a = MappedGraph.from_smiles(ETHANOL)
        # the same molecule with the oxygen numbered first
        b = MappedGraph.from_smiles("[C:2]([H:4])([H:5])([H:6])[C:3]([H:7])([H:8])[O:1][H:9]")
        order = a.correspondence(b)
        assert b.numbers[order].tolist() == a.numbers.tolist()
        edges_a = {tuple(sorted(e)) for e in a.bonds.tolist()}
        edges_b = {
            tuple(sorted((int(order.tolist().index(i)), int(order.tolist().index(j)))))
            for i, j in b.bonds.tolist()
        }
        assert edges_a == edges_b

    def test_different_molecule_refused(self):
        a = MappedGraph.from_smiles(ETHANOL)
        dme = "[C:1]([H:4])([H:5])([H:6])[O:3][C:2]([H:7])([H:8])[H:9]"
        with pytest.raises(GraphRejected):
            a.correspondence(MappedGraph.from_smiles(dme))


class TestFractionSplit:
    def _split(self, seed="7"):
        from molhub.dataset.fugue_pretrial import FractionSplit

        internal = [(f"p{i}", f"s{i % 40}", "pubchem") for i in range(400)]
        internal += [(f"t{i}", f"s{i % 30}", "themol-042") for i in range(200)]
        external = [("p1", "s1", "themol-046")] + [(f"x{i}", "s99", "themol-046") for i in range(9)]
        return internal, FractionSplit(
            internal,
            external,
            fractions={"holdout": 0.1, "dev": 0.1},
            external_caps={"themol-046": 5},
            seed=seed,
        )

    def test_scaffolds_disjoint_and_shares_close(self):
        internal, split = self._split()
        scaffold = {(s, i): sc for i, sc, s in internal}
        seen: dict[str, str] = {}
        for key, name in split.assignment.items():
            if key in scaffold:
                assert seen.setdefault(scaffold[key], name) == name
        counts = split.counts()
        n = len(internal)
        assert abs(sum(counts["holdout"].values()) - 0.1 * n) <= 40
        assert abs(sum(counts["dev"].values()) - 0.1 * n) <= 40
        assert sum(sum(c.values()) for k, c in counts.items() if not k.startswith("holdout-")) == n

    def test_anchored_scaffolds_keep_their_split(self):
        from molhub.dataset.fugue_pretrial import FractionSplit

        internal, base = self._split()
        anchor = {sc: base.assignment[(s, i)] for i, sc, s in internal if s == "themol-042"}
        extended = internal + [(f"n{i}", f"s{i % 50}", "spice") for i in range(300)]
        split = FractionSplit(
            extended,
            [],
            fractions={"holdout": 0.1, "dev": 0.1},
            external_caps={},
            seed="other",
            anchor=anchor,
        )
        for i, sc, s in extended:
            if sc in anchor:
                assert split.assignment[(s, i)] == anchor[sc]
        fresh = [(s, i) for i, sc, s in extended if sc not in anchor]
        assert {split.assignment[k] for k in fresh} == {"train", "dev", "holdout"}

    def test_external_identity_disjoint_and_capped(self):
        _, split = self._split()
        assert split.dropped[("themol-046", "p1")] == "identity_in_internal"
        assert split.counts()["holdout-themol-046"]["themol-046"] == 5

    def test_deterministic_under_input_order(self):
        internal, a = self._split()
        from molhub.dataset.fugue_pretrial import FractionSplit

        b = FractionSplit(
            list(reversed(internal)),
            [("p1", "s1", "themol-046")] + [(f"x{i}", "s99", "themol-046") for i in range(9)],
            fractions={"holdout": 0.1, "dev": 0.1},
            external_caps={"themol-046": 5},
            seed="7",
        )
        assert a.assignment == b.assignment


class TestSharedReference:
    @staticmethod
    def _part(record: str, energies: list[float]):
        from molhub.dataset.fugue_pretrial import ConformerSet

        c = len(energies)
        return ConformerSet(
            mapped_smiles="[H:1][H:2]",
            positions=np.zeros((c, 2, 3)),
            energy=np.asarray(energies, dtype=float),
            forces=np.zeros((c, 2, 3)),
            record=record,
            dipole=np.full((c, 3), np.nan),
        )

    def test_offset_record_is_dropped_and_larger_group_kept(self):
        from molhub.dataset.fugue_pretrial import ConformerSet

        a = self._part("a", [-100.0, -95.0])
        b = self._part("b", [-40_000.0 - 100.0, -40_000.0 - 90.0, -40_000.0 - 80.0])
        c = self._part("c", [-98.0, -90.0])
        kept, dropped = ConformerSet.shared_reference([a, b, c], tolerance=200.0)
        assert [p.record for p in kept] == ["a", "c"]
        assert [p.record for p in dropped] == ["b"]

    def test_consistent_records_are_all_kept(self):
        from molhub.dataset.fugue_pretrial import ConformerSet

        parts = [self._part("a", [-100.0, -80.0]), self._part("b", [-99.0, -60.0])]
        kept, dropped = ConformerSet.shared_reference(parts, tolerance=200.0)
        assert [p.record for p in kept] == ["a", "b"] and dropped == []

    def test_empty_record_is_kept_and_ignored(self):
        from molhub.dataset.fugue_pretrial import ConformerSet

        parts = [self._part("a", []), self._part("b", [-99.0, -60.0])]
        kept, dropped = ConformerSet.shared_reference(parts, tolerance=200.0)
        assert [p.record for p in kept] == ["a", "b"] and dropped == []


class TestEnergyOutliers:
    def test_conformer_far_from_the_median_is_dropped(self):
        part = TestSharedReference._part
        parts = [part("a", [-100.0, -90.0, 300.0]), part("b", [-95.0, -400.0])]
        kept, dropped = ConformerSet.energy_outliers(parts, limit=150.0)
        assert [p.energy.tolist() for p in kept] == [[-100.0, -90.0], [-95.0]]
        assert dropped == [("a", 2), ("b", 1)]
        assert [len(p.positions) for p in kept] == [2, 1]

    def test_empty_molecule_is_returned_unchanged(self):
        parts = [TestSharedReference._part("a", [])]
        kept, dropped = ConformerSet.energy_outliers(parts, limit=150.0)
        assert [p.record for p in kept] == ["a"] and dropped == []


class TestMappedGraphCombine:
    def test_two_molecules_become_one_graph_of_two_components(self):
        from molhub.dataset.fugue_pretrial import MappedGraph

        water = MappedGraph.from_smiles("[O:1]([H:2])[H:3]")
        methanol = MappedGraph.from_smiles("[C:1]([H:2])([H:3])([H:4])[O:5][H:6]")
        pair = MappedGraph.combine(methanol, water)
        assert pair.n_atoms == 9
        assert pair.numbers.tolist() == methanol.numbers.tolist() + water.numbers.tolist()
        assert pair.bonds[len(methanol.bonds) :].min() == methanol.n_atoms
        assert len(pair.angles) == len(methanol.angles) + len(water.angles)
        assert pair.identity == MappedGraph.combine(water, methanol).identity


def _spring_minimum(seed: int = 0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Ethanol's atoms at random positions joined by springs at their rest lengths.

    ``E = Σ ½ k_ij (|r_i − r_j| − d_ij)²`` with ``d_ij`` the current distances,
    so the positions are a minimum and the Hessian ``Σ k_ij u uᵀ`` blocks is
    exactly translation and rotation invariant, of rank ``3N − 6``.
    """
    rng = np.random.default_rng(seed)
    numbers = np.array([6, 6, 8, 1, 1, 1, 1, 1, 1])
    n = len(numbers)
    positions = rng.normal(scale=1.2, size=(n, 3))
    hessian = np.zeros((3 * n, 3 * n))
    for i in range(n):
        for j in range(i + 1, n):
            u = positions[j] - positions[i]
            u /= np.linalg.norm(u)
            block = rng.uniform(50.0, 500.0) * np.outer(u, u)
            for a, b, sign in ((i, i, 1), (j, j, 1), (i, j, -1), (j, i, -1)):
                hessian[3 * a : 3 * a + 3, 3 * b : 3 * b + 3] += sign * block
    return numbers, positions, hessian


class TestHarmonicSampler:
    def test_labels_are_the_harmonic_surface_with_the_minimum_first(self):
        numbers, x0, h = _spring_minimum()
        positions, energy, forces = HarmonicSampler(8, kT=0.6, cap=10.0).sample(
            numbers, x0, h, seed=1
        )
        assert positions.shape == (9, 9, 3) and energy.shape == (9,)
        assert np.array_equal(positions[0], x0) and energy[0] == 0.0 and not forces[0].any()
        d = (positions[1:] - x0).reshape(8, -1)
        np.testing.assert_allclose(forces[1:].reshape(8, -1), -d @ h, atol=1e-9)
        np.testing.assert_allclose(energy[1:], 0.5 * np.einsum("ki,ij,kj->k", d, h, d))

    def test_rigid_motion_is_projected_out_of_the_labels(self):
        numbers, x0, h = _spring_minimum()
        h = h + 3.0  # a constant coupling: a net force on any displacement
        _, _, forces = HarmonicSampler(8, kT=0.6, cap=10.0).sample(numbers, x0, h, seed=1)
        mass = np.array([12.011, 12.011, 15.999] + [1.008] * 6)
        centred = x0 - (mass[:, None] * x0).sum(0) / mass.sum()
        np.testing.assert_allclose(forces.sum(axis=1), 0.0, atol=1e-8)
        np.testing.assert_allclose(np.cross(centred, forces).sum(axis=1), 0.0, atol=1e-8)

    def test_one_seed_one_sample(self):
        numbers, x0, h = _spring_minimum()
        sampler = HarmonicSampler(4, kT=0.6, cap=10.0)
        a, b, c = (sampler.sample(numbers, x0, h, seed=s)[0] for s in (7, 7, 8))
        assert np.array_equal(a, b) and not np.array_equal(a, c)

    def test_every_kept_mode_carries_half_kT(self):
        numbers, x0, h = _spring_minimum()
        _, energy, _ = HarmonicSampler(20_000, kT=0.6, cap=10.0).sample(numbers, x0, h, seed=3)
        assert energy[1:].mean() == pytest.approx(0.5 * 0.6 * (3 * 9 - 6), rel=0.02)

    def test_cap_drops_modes_too_soft_for_it(self):
        numbers, x0, h = _spring_minimum()
        positions, energy, _ = HarmonicSampler(4, kT=0.6, cap=1e-6).sample(numbers, x0, h, seed=3)
        assert np.array_equal(positions[1:], np.broadcast_to(x0, (4, 9, 3)))
        assert not energy.any()
