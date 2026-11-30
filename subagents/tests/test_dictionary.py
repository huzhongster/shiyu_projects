# -*- coding: utf-8 -*-
"""字典元信息测试，防止把软删除和字段语义写死错。"""
import unittest

from subagents.core import dictionary


class DictionaryTest(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(len(dictionary.table_map()), 153)

    def test_print_uses_deleted_at(self):
        self.assertEqual(dictionary.soft_delete_column("Print_Job"), "deleted_at")
        self.assertEqual(dictionary.soft_delete_column("Print_JobReceipt"), "deleted_at")

    def test_log_operation_has_isdeleted(self):
        self.assertEqual(dictionary.soft_delete_column("LOG_OperationLog"), "IsDeleted")
        self.assertEqual(dictionary.soft_delete_column("Module_MesUploadLog"), "IsDeleted")

    def test_raw_upload_log_has_no_isdeleted(self):
        self.assertIsNone(dictionary.soft_delete_column("mes_upload_log_mes_log"))

    def test_final_judge_is_not_quality_result(self):
        cols = {c["name"]: c for c in dictionary.get_table("Module_CellIncomingData")["columns"]}
        self.assertIn("未使用", cols["final_judge_status"]["comment"])
        self.assertNotIn("合格", cols["final_judge_status"]["comment"])

    def test_capacity_finish_time(self):
        self.assertIn("FinishTime", dictionary.column_names("Pack_TestCapacity"))
        self.assertNotIn("EndTime", dictionary.column_names("Pack_TestCapacity"))

    def test_describe_contains_columns(self):
        text = dictionary.describe("Pack_BatteryScrew")
        self.assertIn("Torque", text)
        self.assertIn("ScrewBoltNo", text)
        self.assertIn("IsDeleted", text)


if __name__ == "__main__":
    unittest.main()
