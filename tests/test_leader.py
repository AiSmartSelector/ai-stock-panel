import unittest
from unittest.mock import patch

import numpy as np

from strategies.formula import evaluate, filtered
from strategies.scanner import selection


class FormulaTests(unittest.TestCase):
    def setUp(self):
        self.data = {key: np.full((150, 1), 10.0) for key in
                     ["OPEN", "CLOSE", "HIGH", "LOW", "AMOUNT", "VOL"]}

    def matches(self, strategy, code="600000", name="样本", shares=100000):
        return evaluate(strategy, self.data, [code], [name], np.array([shares]))[-1, 0]

    def test_main_requires_amount_gene_does_not(self):
        for key in ("HIGH", "CLOSE"):
            self.data[key][-2:, 0] = [10.90, 12]
        self.assertTrue(self.matches("龙头主升"))
        self.data["AMOUNT"][-1] = 9
        self.assertFalse(self.matches("龙头主升"))
        self.assertTrue(self.matches("龙头基因"))
        self.data["HIGH"][-1] = 12.01
        self.assertFalse(self.matches("龙头基因"))

    def test_start_uses_float_shares_and_lots(self):
        for key in ("HIGH", "LOW", "CLOSE", "OPEN"):
            self.data[key][:-1, 0] = np.linspace(8, 10, 149)
        self.data["CLOSE"][-1] = self.data["HIGH"][-1] = 11
        self.data["AMOUNT"][-3:, 0] = [11, 12, 13]
        self.assertTrue(self.matches("龙头启动", shares=30000))
        self.assertFalse(self.matches("龙头启动", shares=30001))

    def test_acceleration_uses_board_and_name(self):
        for key in ("HIGH", "CLOSE"):
            self.data[key][-5:, 0] = [11, 12.1, 13.31, 13, 13]
        self.assertTrue(self.matches("龙加速"))
        self.assertFalse(self.matches("龙加速", code="300001"))
        self.assertFalse(self.matches("龙加速", name="*ST样本"))

    def test_second_wave_after_two_boards(self):
        for key in ("HIGH", "CLOSE"):
            self.data[key][-4:, 0] = [11, 12.1, 11, 10.9]
        self.data["OPEN"][-1] = 10.65
        self.data["LOW"][-1] = 10
        self.data["HIGH"][-1] = 11
        self.assertTrue(self.matches("龙头二波"))
        self.assertFalse(self.matches("龙头二波", code="688001"))

    def test_trend_volume_and_filter(self):
        for key in ("HIGH", "CLOSE", "OPEN", "LOW"):
            self.data[key][:, 0] = np.linspace(7, 11, 150)
        self.data["HIGH"][-1] = self.data["CLOSE"][-1] = 11.6
        self.assertFalse(self.matches("趋势龙头"))
        self.data["VOL"][-1] = 30
        self.assertTrue(self.matches("趋势龙头"))
        hits = filtered(np.ones((45, 1), dtype=bool), 20)
        self.assertEqual(np.flatnonzero(hits).tolist(), [0, 21, 42])

    @patch("strategies.scanner.snapshot")
    def test_empty_until_selected(self, snapshot):
        group = "量化策略"
        items = [{"group": group, "strategy_id": s} for s in ("leader_start", "leader_gene")]
        snapshot.return_value = {"items": items}
        self.assertEqual(selection(group)["items"], items)
        self.assertEqual(selection(group, "leader_gene")["items"], items[1:])
        with self.assertRaises(ValueError):
            selection(group, "unknown")
