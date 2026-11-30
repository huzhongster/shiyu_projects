# -*- coding: utf-8 -*-
"""全部工具的离线烟测（含质量运营/OEE/平台/追溯结构化工具）。"""
import tempfile
import unittest
from pathlib import Path

from subagents.tools import TOOL_REGISTRY

START = "2026-11-01 00:00:00"
END = "2026-11-02 00:00:00"


class ToolSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.csv = Path(cls.temp.name) / "sample.csv"
        cls.csv.write_text(
            "group,value,result,time\n"
            "A,10,OK,2026-11-01 08:00:00\n"
            "A,11,OK,2026-11-01 09:00:00\n"
            "A,12,NG,2026-11-02 08:00:00\n"
            "B,20,OK,2026-11-02 09:00:00\n",
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def call(self, name: str, **kwargs):
        tool = TOOL_REGISTRY[name]
        output = tool.invoke(kwargs)
        self.assertIsInstance(output, str, name)
        self.assertNotIn("Traceback", output, name)
        return output

    def test_all_tools_have_unique_names(self):
        names = [getattr(t, "name", "") for t in TOOL_REGISTRY.values()]
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 73)
        for name in (
            "quality_ops_overview", "eol_quality", "screw_quality",
            "welding_quality", "glue_window", "oee_readiness",
            "oee_loss_tree", "oee_downtime_summary", "data_source_status",
            "list_mes_devices", "list_device_points", "device_point_stats",
            "device_point_series", "trace_pack_profile", "trace_module_profile",
        ):
            self.assertIn(name, TOOL_REGISTRY)

    def test_attachment_read_tool(self):
        """附件精读工具：不存在的 ID 要返回可读 JSON，而不是抛 Traceback。"""
        output = self.call("attachment_read", attachment_id="no-such-id")
        self.assertIn("不存在", output)

    def test_dictionary_tools(self):
        self.assertIn("Pack_BatteryScrew", self.call("search_mes_dictionary", keyword="扭矩"))
        self.assertIn("Torque", self.call("describe_mes_table", table="Pack_BatteryScrew"))
        self.assertIn("候选父表", self.call("find_mes_relationships", table="Pack_BatteryScrew"))
        self.assertIn("影响面", self.call("assess_mes_column_impact", table="Pack_BatteryScrew", column="BatteryPackCode"))
        self.assertIn("Pack_BatteryPackInfo", self.call("list_mes_tables", prefix="Pack_Battery"))

    def test_sql_tools(self):
        sql = self.call("build_mes_select", table="Pack_BatteryScrew", columns="BatteryPackCode,Torque", top=10)
        self.assertIn("SELECT TOP 10", sql)
        self.assertIn("通过", self.call("validate_mes_sql", sql=sql))
        self.assertIn("被拒绝", self.call("run_readonly_sql", sql="DELETE FROM [Pack_Route]"))
        self.assertIn("被拒绝", self.call("run_sql_to_csv", sql="DELETE FROM [Pack_Route]"))
        self.assertIn("字符串枚举", self.call("review_mes_sql", sql="SELECT * FROM [Print_Job] WHERE status = 1"))

    def test_analysis_tools(self):
        self.assertIn("Cpk", self.call("analyze_csv_cpk", csv_path=str(self.csv), value_column="value", lsl=8, usl=15))
        grouped = self.call("analyze_csv_cpk", csv_path=str(self.csv), value_column="value", lsl=8, usl=15, group_column="group")
        self.assertIn("分组过程能力", grouped)
        self.assertIn("样本不足", grouped)
        self.assertIn("行数", self.call("summarize_csv", csv_path=str(self.csv)))
        self.assertIn("Pareto", self.call("analyze_csv_pareto", csv_path=str(self.csv), category_column="result"))
        self.assertIn("分组比较", self.call("compare_csv_groups", csv_path=str(self.csv), group_column="group", value_column="value"))
        self.assertIn("趋势", self.call("analyze_csv_trend", csv_path=str(self.csv), time_column="time", value_column="value"))

    def test_trace_tools(self):
        for name, kwargs in [
            ("build_pack_trace_queries", {"battery_pack_code": "P001"}),
            ("build_module_trace_queries", {"module_barcode": "M001"}),
            ("build_cell_containment_queries", {"cell_barcode": "C001"}),
            ("build_lot_containment_queries", {"lot_no": "L001"}),
        ]:
            output = self.call(name, **kwargs)
            self.assertIn("```sql", output, name)

    def test_quality_tools(self):
        cases = [
            ("build_test_event_query", {"start_time": START, "end_time": END, "test_table": "ALL"}),
            ("build_fpy_query", {"test_table": "Pack_TestEOL", "start_time": START, "end_time": END}),
            ("build_parameter_drift_query", {"table": "Pack_BatteryScrew", "value_columns": "Torque,Angle", "group_columns": "StationCode", "time_column": "FinishTime", "start_time": START, "end_time": END}),
            ("build_vision_queries", {"start_time": START, "end_time": END}),
            ("build_aux_process_queries", {"start_time": START, "end_time": END}),
            ("build_ocv_distribution_query", {"start_time": START, "end_time": END}),
            ("build_tightening_query", {"start_time": START, "end_time": END}),
            ("build_gluing_query", {"start_time": START, "end_time": END}),
            ("build_welding_query", {"start_time": START, "end_time": END}),
        ]
        for name, kwargs in cases:
            output = self.call(name, **kwargs)
            self.assertIn("```sql", output, name)

    def test_production_tools(self):
        cases = [
            ("build_workorder_progress_query", {"work_order_code": "WO001"}),
            ("build_material_exposure_query", {"lot_no": "L001"}),
            ("build_masterdata_consistency_queries", {"product_code": "P001"}),
            ("build_first_article_queries", {"start_time": START, "end_time": END}),
            ("build_sequence_audit_queries", {"seq_date": "20261123"}),
            ("build_oee_queries", {"start_time": START, "end_time": END}),
            ("build_cell_ingest_recon_queries", {"start_time": START, "end_time": END}),
            ("build_intralogistics_queries", {"start_time": START, "end_time": END}),
            ("build_equipment_queries", {"start_time": START, "end_time": END}),
            ("build_integration_queries", {"start_time": START, "end_time": END}),
            ("build_print_chain_query", {"start_time": START, "end_time": END}),
            ("build_permission_matrix_query", {"user_code": "E001"}),
            ("build_retention_size_query", {"table": "Pack_TestEOL", "time_column": "CreateTime"}),
            ("build_json_profile_query", {"table": "Pack_StationCrossInfo", "json_column": "MessageJson"}),
        ]
        for name, kwargs in cases:
            output = self.call(name, **kwargs)
            self.assertIn("```sql", output, name)

    def test_engineering_tools(self):
        self.assertIn("interface", self.call("generate_entity_model", table="Pack_BatteryScrew", language="typescript"))
        repo = self.call("generate_repository_sql", table="Print_Job")
        self.assertIn("SOFT DELETE", repo)
        self.assertIn("[deleted_at] IS NULL", repo)
        self.assertNotIn("[deleted_at] = 0", repo)
        self.assertIn("[id] = @id", repo)
        self.assertIn("fields", self.call("generate_form_schema", table="Pack_BatteryScrew"))
        self.assertIn("参数上下限倒挂", self.call("build_route_config_queries"))
        self.assertIn("Pack_BatteryMagnificationRule", self.call("inspect_pack_barcode", barcode="ABC123456789"))
        self.assertIn("ALTER TABLE", self.call("build_ddl_migration", table="Pack_BatteryScrew", change="add SourceSystem nvarchar(32)"))
        self.assertIn("FPY", self.call("build_dashboard_queries", domain="quality"))

    def test_known_semantic_traps_not_reintroduced(self):
        aux = self.call("build_aux_process_queries", start_time=START, end_time=END)
        self.assertIn("CleanDist", aux)
        self.assertNotIn("CleanDistance", aux)
        print_query = self.call("build_print_chain_query", start_time=START, end_time=END)
        self.assertIn("字符串", print_query)
        self.assertNotIn("status <> 1", print_query)


if __name__ == "__main__":
    unittest.main()
