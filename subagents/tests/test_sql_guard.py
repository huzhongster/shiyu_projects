# -*- coding: utf-8 -*-
"""只读 SQL 守卫测试。"""
import unittest

from subagents.core.sql_guard import run_readonly_sql, validate_sql
from subagents.tools.engineering_tools import review_mes_sql


class SqlGuardTest(unittest.TestCase):
    def test_select_allowed(self):
        check = validate_sql("SELECT TOP 10 * FROM [Pack_BatteryPackInfo];")
        self.assertTrue(check.ok, check.errors)

    def test_delete_rejected(self):
        check = validate_sql("DELETE FROM [Pack_BatteryPackInfo];")
        self.assertFalse(check.ok)

    def test_multi_statement_rejected(self):
        check = validate_sql("SELECT 1 FROM [Pack_Route]; DROP TABLE [Pack_Route];")
        self.assertFalse(check.ok)

    def test_unknown_table_rejected(self):
        check = validate_sql("SELECT * FROM [Pack_Not_A_Table]")
        self.assertFalse(check.ok)

    def test_system_view_allowed(self):
        check = validate_sql("SELECT c.name FROM sys.columns c WHERE c.object_id = OBJECT_ID('Pack_Route')")
        self.assertTrue(check.ok, check.errors)

    def test_readonly_execution_or_offline_fallback(self):
        """有库时返回结果表，无库时返回可复制的 SQL —— 两种都不许抛异常。"""
        text = run_readonly_sql("SELECT TOP 1 [BatteryPackCode] FROM [Pack_BatteryPackInfo]")
        self.assertTrue("SELECT" in text or "BatteryPackCode" in text, text[:200])
        if "SELECT" in text:
            self.assertIn("Pack_BatteryPackInfo", text)

    def test_print_integer_status_flagged(self):
        report = review_mes_sql.invoke({
            "sql": "SELECT * FROM [Print_Job] WHERE status <> 1 AND deleted_at IS NULL"
        })
        self.assertIn("字符串枚举", report)

    def test_final_judge_flagged(self):
        report = review_mes_sql.invoke({
            "sql": "SELECT COUNT(*) FROM [Module_CellIncomingData] WHERE final_judge_status = 1"
        })
        self.assertIn("不是合格判定", report)


if __name__ == "__main__":
    unittest.main()
