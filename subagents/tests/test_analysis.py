# -*- coding: utf-8 -*-
"""离线统计分析测试。"""
import tempfile
import unittest
from pathlib import Path

from subagents.core import analysis


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "sample.csv"
        self.path.write_text(
            "group,value,result,time\n"
            "A,10,OK,2026-11-01 08:00:00\n"
            "A,11,OK,2026-11-01 09:00:00\n"
            "A,12,NG,2026-11-02 08:00:00\n"
            "B,20,OK,2026-11-02 09:00:00\n"
            "B,21,OK,2026-11-02 10:00:00\n"
            "B,,OK,2026-11-02 11:00:00\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_cpk(self):
        report = analysis.cpk_report(str(self.path), "value", lsl=8, usl=15)
        self.assertIn("Cpk", report)
        self.assertIn("样本数：5", report)
        self.assertIn("直方图", report)

    def test_pareto(self):
        report = analysis.pareto(str(self.path), "result")
        self.assertIn("OK", report)
        self.assertIn("NG", report)

    def test_compare_groups(self):
        report = analysis.compare_groups(str(self.path), "group", "value")
        self.assertIn("| A | 3 |", report)
        self.assertIn("| B | 2 |", report)

    def test_constant_series_rejected(self):
        path = Path(self.temp.name) / "flat.csv"
        path.write_text("v\n1\n1\n1\n", encoding="utf-8")
        report = analysis.cpk_report(str(path), "v", lsl=0, usl=2)
        self.assertIn("标准差为 0", report)

    def test_invalid_limits_rejected(self):
        report = analysis.cpk_report(str(self.path), "value", lsl=20, usl=10)
        self.assertIn("规格限无效", report)


if __name__ == "__main__":
    unittest.main()
