"""Post-run checks use synthetic data only."""
import unittest
from experiments.linyi_single_lane.review import diagnose, witness
from test_linyi_single_lane import order,setup


class LocalProof(unittest.TestCase):
    def test_width_proof(self):
        cargo=[order(0,mm=(1000,1200,600),pieces=17)]
        self.assertEqual(diagnose(cargo,1,setup()["fleet"])[0],"excluded_width")

    def test_order_is_not_capacity(self):
        cargo=[order(i,0,(x,200,500)) for i,x in enumerate([6000,6500,7000])]
        self.assertEqual(diagnose(cargo,1,setup()["fleet"])[0],"fits_by_order")

    def test_wrong_sequence_or_overlap(self):
        cargo=[order(0,pieces=2)]
        with self.assertRaises(ValueError):
            witness(cargo,0,[["0.0",6000,900,0],["0.1",6000,900,0]])
        with self.assertRaises(ValueError):
            witness(cargo,0,[["0.0",6000,900,0],["0.1",6550,900,0]])
        self.assertEqual(witness(cargo,0,[["0.0",6550,900,0],["0.1",6000,900,0]]),2)
