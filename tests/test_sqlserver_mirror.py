import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tools.sqlserver_mirror import (
    DATABASE,
    build_sql,
    parse_dictionary,
    render_seed,
    render_schema,
    seed_row_counts,
    serial_value,
)

AS_OF = datetime(2026, 11, 23, tzinfo=timezone.utc)
DATETIME_LITERAL = re.compile(r"N'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})'")


class SqlServerMirrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = parse_dictionary(Path(__file__).resolve().parents[1] / "docs" / "HSMES_FengMei_SH_MP表结构信息.html")

    def test_dictionary_inventory_and_skipped_ordinals(self):
        self.assertEqual(len(self.tables), 92)
        self.assertEqual(sum(len(table.columns) for table in self.tables), 1869)
        table = next(table for table in self.tables if table.name == "Module_FirstCheckBarcode")
        self.assertEqual([column.ordinal for column in table.columns], [1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14])

    def test_schema_preserves_sql_metadata_without_destructive_ddl(self):
        schema = render_schema(self.tables)
        self.assertIn(f"CREATE DATABASE [{DATABASE}];", schema)
        self.assertIn("[FormColumnJson] nvarchar(MAX) NULL", schema)
        self.assertIn("DEFAULT GETDATE()", schema)
        self.assertIn("PRIMARY KEY ([ID])", schema)
        self.assertIn("MS_Description", schema)
        self.assertNotIn("DROP TABLE", schema.upper())
        self.assertNotIn("TRUNCATE TABLE", schema.upper())
        self.assertIn("COMMIT TRANSACTION;", schema)

    def test_mock_seed_is_deterministic_and_uses_expected_volume(self):
        first = render_seed(self.tables, 20261123, AS_OF, 5, 50)
        second = render_seed(self.tables, 20261123, AS_OF, 5, 50)
        self.assertEqual(first, second)
        expected_rows = sum(row for _, row in seed_row_counts(self.tables, 5, 50))
        self.assertEqual(expected_rows, 2395)
        self.assertIn("PKG-", first)
        self.assertIn("WO-", first)
        self.assertIn("example.invalid", first)

    def test_scale_two_hundred_yields_exact_row_math(self):
        plan = seed_row_counts(self.tables, 5 * 200, 50 * 200)
        self.assertEqual(sum(row for _, row in plan), 479000)
        self.assertEqual(len(plan), 92)
        self.assertEqual(len([row for _, row in plan if row == 1000]), 49)
        self.assertEqual(len([row for _, row in plan if row == 10000]), 43)

    def test_batched_inserts_respect_batch_size(self):
        seed = render_seed(self.tables, 20261123, AS_OF, 40, 400, batch_rows=100)
        blocks: list[list[str]] = []
        current: list[str] | None = None
        for line in seed.splitlines():
            if line.startswith("INSERT INTO"):
                current = [line]
            elif current is not None:
                current.append(line)
                if line.endswith(";"):
                    blocks.append(current)
                    current = None
        self.assertTrue(blocks)
        module_blocks = [block for block in blocks if "[dbo].[Module_ModuleInfo]" in block[0]]
        self.assertTrue(module_blocks)
        for block in blocks:
            rows = sum(1 for line in block[1:] if line.startswith("("))
            self.assertGreaterEqual(rows, 1)
            self.assertLessEqual(rows, 100)
        self.assertEqual(len(module_blocks), 4)  # 400 rows / 100 per statement

    def test_generated_business_time_stays_inside_the_window(self):
        seed = render_seed(self.tables, 20261123, AS_OF, 5, 50, span_days=30)
        lower = AS_OF.timestamp() - 30 * 24 * 3600
        moments = []
        for match in DATETIME_LITERAL.finditer(seed):
            moment = datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            moments.append(moment)
            self.assertLessEqual(moment, AS_OF)
            self.assertGreaterEqual(moment.timestamp(), lower)
        # Sampling must not pile up on the window edge: a collapsed final day would make every
        # duration zero and destroy the analytics story.
        on_the_edge = sum(1 for moment in moments if moment == AS_OF)
        self.assertLess(on_the_edge, len(moments) * 0.02)

    def test_lifecycle_rows_keep_time_and_duration_coherent(self):
        seed = render_seed(self.tables, 20261123, AS_OF, 5, 40)
        lines = seed.splitlines()
        header_index = next(i for i, line in enumerate(lines) if line.startswith("INSERT INTO [dbo].[Pack_RouteProcessLifeCycle]"))
        header = re.findall(r"\[([^\]]+)\]", lines[header_index].split("(", 1)[1])
        columns = {name: position for position, name in enumerate(header)}
        for line in lines[header_index + 1 :]:
            if not line.startswith("("):
                break
            fields = [field.strip() for field in line.strip().rstrip(";,").strip("()").split(", ")]
            start = datetime.strptime(fields[columns["StartTime"]].strip("N'"), "%Y-%m-%dT%H:%M:%S")
            end = datetime.strptime(fields[columns["EndTime"]].strip("N'"), "%Y-%m-%dT%H:%M:%S")
            cycle = float(fields[columns["CycleSeconds"]])
            self.assertGreaterEqual(end, start)
            self.assertGreater(cycle, 0, "a zero-length cycle means the sampled moment was collapsed onto the window edge")
            self.assertAlmostEqual(cycle, (end - start).total_seconds(), places=2)

    def test_short_columns_keep_unique_suffixes(self):
        self.assertEqual(serial_value("MOCK-Factory_Co-", 123, None), "MOCK-Factory_Co-000123")
        self.assertEqual(serial_value("MOCK-Factory_Co-", 123, 8), "MO000123")
        self.assertEqual(serial_value("EXE-", 7, 3), "007")
        self.assertNotEqual(serial_value("MOCK-T-", 1, 8), serial_value("MOCK-T-", 2, 8))

    def test_full_script_commits_schema_and_each_table(self):
        script = build_sql(self.tables, 20261123, AS_OF, 5, 50)
        self.assertEqual(script.count("COMMIT TRANSACTION;"), len(self.tables) + 1)
        self.assertIn("IF DB_ID(N'HSMES_FengMei_SH_MP') IS NOT NULL THROW", script)
        self.assertNotIn("DROP TABLE", script.upper())
        self.assertNotIn("TRUNCATE TABLE", script.upper())


if __name__ == "__main__":
    unittest.main()