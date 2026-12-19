"""The dimer derivation's .mol reading and monomer graphs."""

from __future__ import annotations

import pytest

from molhub.dataset.fugue_pretrial import GraphRejected, MappedGraph
from molhub.scripts.build_fugue_dimer import MolBlock

#: Methane next to water, as a DES370K geometry file lists a dimer.
METHANE_WATER = """


  8  6  0  0  1  0            999 V2000
    0.0000    0.0000    0.0000 C   0  0  0  0  0  0
    0.6300    0.6300    0.6300 H   0  0  0  0  0  0
   -0.6300   -0.6300    0.6300 H   0  0  0  0  0  0
   -0.6300    0.6300   -0.6300 H   0  0  0  0  0  0
    0.6300   -0.6300   -0.6300 H   0  0  0  0  0  0
    3.5000    0.0000    0.0000 O   0  0  0  0  0  0
    4.4600    0.0000    0.0000 H   0  0  0  0  0  0
    3.2600    0.9300    0.0000 H   0  0  0  0  0  0
  1  2  1  0  0  0
  1  3  1  0  0  0
  1  4  1  0  0  0
  1  5  1  0  0  0
  6  7  1  0  0  0
  6  8  1  0  0  0
M  END
"""


class TestMolBlock:
    def test_reads_atoms_bonds_and_charges(self):
        block = MolBlock.parse(METHANE_WATER)
        assert block.symbols == ("C", "H", "H", "H", "H", "O", "H", "H")
        assert block.bonds[4] == (5, 6, 1) and block.charges == (0,) * 8

    def test_monomer_graphs_keep_the_file_order(self):
        block = MolBlock.parse(METHANE_WATER)
        water = MappedGraph.from_smiles(block.monomer_smiles(5, 8))
        assert water.numbers.tolist() == [8, 1, 1]
        assert sorted(map(tuple, water.bonds.tolist())) == [(0, 1), (0, 2)]

    def test_a_bond_across_the_monomers_is_refused(self):
        block = MolBlock.parse(METHANE_WATER)
        crossing = MolBlock(block.symbols, (*block.bonds, (0, 5, 1)), block.charges)
        with pytest.raises(GraphRejected) as caught:
            crossing.monomer_smiles(0, 5)
        assert caught.value.reason == "intermolecular_bond"
