# -*- coding: utf-8 -*-
"""
P2 自由代码生成路线 — 流水线测试
==================================
覆盖：
  1. code_sandbox  — AST 静态扫描 / 子进程隔离执行 / 结果验证 / 顶层流水线
  2. asset_profiler — 编码探测 / 命名规律 / 分层抽样 / 指纹 / 文件&目录感知
  3. skill_materializer — SKILL.md 渲染 / 解析技能固化 / 结构化技能固化 / 复用
  4. parser_skill_registry — 目录索引 / 指纹索引 / resolve / 持久化
  5. parser_orchestrator — 端到端（mock LLM）/ 复用 / 重试 / 结构化旁路
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from parsers import code_sandbox
from parsers import asset_profiler
from parsers import skill_materializer
from parsers.parser_skill_registry import (
    ParserSkillRegistry,
    ParserSkillRecord,
)
from parsers import parser_orchestrator


# ============================================================
# 测试夹具：一份能正确解析样本日志的 parser 代码
# ============================================================

_GOOD_PARSER_CODE = '''
import re
from pathlib import Path

_PAT = re.compile(r"\\[(?P<timestamp>[^\\]]+)\\]\\s+\\[(?P<level>\\w+)\\]\\s+\\[(?P<station>[^\\]]+)\\]\\s+(?P<message>.*)")

def parse_file(file_path):
    records = []
    with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\\n")
            if not line:
                continue
            m = _PAT.match(line)
            if m:
                records.append(m.groupdict())
            else:
                records.append({"timestamp": "", "level": "", "message": line, "station": ""})
    return records

def parse_directory(dir_path, file_glob="*.log"):
    out = []
    for fp in sorted(Path(dir_path).glob(file_glob)):
        for rec in parse_file(str(fp)):
            rec["source_file"] = fp.name
            out.append(rec)
    return out
'''

_SAMPLE_LOG = (
    "[2026-02-19 08:00:01] [INFO] [ST01] 产线启动\n"
    "[2026-02-19 08:00:05] [ALARM] [ST02] 急停触发\n"
    "[2026-02-19 08:00:09] [WARN] [ST03] 节拍超时\n"
    "[2026-02-19 08:00:12] [INFO] [ST01] 恢复运行\n"
)


def _write_sample_log(dir_path: Path, name: str = "log_2026-02-19.log") -> Path:
    fp = dir_path / name
    fp.write_text(_SAMPLE_LOG, encoding="utf-8")
    return fp


# ============================================================
# 1. code_sandbox
# ============================================================

class TestCodeSandboxStaticScan(unittest.TestCase):

    def test_clean_code_passes(self):
        res = code_sandbox.scan_code("import re\nx = re.compile('a')\n")
        self.assertTrue(res.passed)
        self.assertEqual(res.violations, [])

    def test_forbidden_import_subprocess(self):
        res = code_sandbox.scan_code("import subprocess\n")
        self.assertFalse(res.passed)
        self.assertTrue(any("subprocess" in v for v in res.violations))

    def test_forbidden_os_system(self):
        res = code_sandbox.scan_code("import os\nos.system('ls')\n")
        self.assertFalse(res.passed)
        self.assertTrue(any("os.system" in v for v in res.violations))

    def test_forbidden_eval(self):
        res = code_sandbox.scan_code("eval('1+1')\n")
        self.assertFalse(res.passed)

    def test_forbidden_open_write_mode(self):
        res = code_sandbox.scan_code("open('x.txt', 'w')\n")
        self.assertFalse(res.passed)
        self.assertTrue(any("写模式" in v for v in res.violations))

    def test_open_read_mode_ok(self):
        res = code_sandbox.scan_code("open('x.txt', 'r')\n")
        self.assertTrue(res.passed)

    def test_forbidden_dunder_subclasses(self):
        res = code_sandbox.scan_code("().__class__.__subclasses__()\n")
        self.assertFalse(res.passed)

    def test_syntax_error_reported(self):
        res = code_sandbox.scan_code("def f(:\n")
        self.assertFalse(res.passed)
        self.assertTrue(any("语法错误" in v for v in res.violations))


class TestCodeSandboxExecution(unittest.TestCase):

    def test_run_good_code(self):
        with tempfile.TemporaryDirectory() as d:
            fp = _write_sample_log(Path(d))
            run = code_sandbox.run_in_subprocess(
                _GOOD_PARSER_CODE, sample_path=str(fp), entrypoint="parse_file"
            )
            self.assertTrue(run.ok, run.error)
            self.assertIsInstance(run.result, list)
            self.assertEqual(len(run.result), 4)

    def test_run_missing_entrypoint(self):
        with tempfile.TemporaryDirectory() as d:
            fp = _write_sample_log(Path(d))
            run = code_sandbox.run_in_subprocess(
                "x = 1\n", sample_path=str(fp), entrypoint="parse_file"
            )
            self.assertFalse(run.ok)
            self.assertIn("entrypoint", run.error)

    def test_run_timeout(self):
        code = "import time\ndef parse_file(p):\n    while True:\n        pass\n"
        with tempfile.TemporaryDirectory() as d:
            fp = _write_sample_log(Path(d))
            run = code_sandbox.run_in_subprocess(
                code, sample_path=str(fp), entrypoint="parse_file", timeout=2
            )
            self.assertFalse(run.ok)
            self.assertTrue(run.timed_out)


class TestCodeSandboxValidation(unittest.TestCase):

    def test_check_good_records(self):
        records = [
            {"timestamp": "2026-02-19 08:00:01", "level": "INFO", "message": "启动"},
            {"timestamp": "2026-02-19 08:00:05", "level": "ALARM", "message": "急停"},
        ]
        res = code_sandbox.check_output_correctness(records, sample_line_count=2)
        self.assertTrue(res.passed, res.reason)

    def test_check_empty_fails(self):
        res = code_sandbox.check_output_correctness([], sample_line_count=4)
        self.assertFalse(res.passed)

    def test_check_non_list_fails(self):
        res = code_sandbox.check_output_correctness("nope", sample_line_count=4)
        self.assertFalse(res.passed)

    def test_check_low_fill_rate_fails(self):
        records = [{"timestamp": "", "message": ""} for _ in range(4)]
        res = code_sandbox.check_output_correctness(records, sample_line_count=4)
        self.assertFalse(res.passed)

    def test_full_pipeline_pass(self):
        with tempfile.TemporaryDirectory() as d:
            fp = _write_sample_log(Path(d))
            res = code_sandbox.validate_generated_code(
                _GOOD_PARSER_CODE,
                sample_path=str(fp),
                sample_line_count=4,
            )
            self.assertTrue(res.passed, res.reason)
            self.assertEqual(res.record_count, 4)

    def test_full_pipeline_blocks_dangerous(self):
        with tempfile.TemporaryDirectory() as d:
            fp = _write_sample_log(Path(d))
            res = code_sandbox.validate_generated_code(
                "import os\ndef parse_file(p):\n    os.system('ls')\n    return []\n",
                sample_path=str(fp),
                sample_line_count=4,
            )
            self.assertFalse(res.passed)
            self.assertIn("静态安全扫描", res.reason)


# ============================================================
# 2. asset_profiler
# ============================================================

class TestAssetProfiler(unittest.TestCase):

    def test_detect_encoding_utf8(self):
        with tempfile.TemporaryDirectory() as d:
            fp = _write_sample_log(Path(d))
            enc = asset_profiler.detect_encoding(fp)
            self.assertIn(enc, ("utf-8", "ascii"))

    def test_detect_name_patterns(self):
        pats = asset_profiler.detect_name_patterns(
            ["log_2026-02-19.log.1", "log_2026-02-20.log.2"]
        )
        self.assertTrue(any("<DATE>" in p for p in pats))

    def test_stratified_sample_small(self):
        lines = ["a", "b", "c"]
        self.assertEqual(asset_profiler.stratified_sample(lines), lines)

    def test_stratified_sample_large(self):
        lines = [f"line {i}" for i in range(500)]
        sample = asset_profiler.stratified_sample(lines, max_samples=60)
        self.assertLessEqual(len(sample), 60)
        self.assertEqual(len(sample), len(set(sample)))

    def test_fingerprint_stable_same_format(self):
        a = ["[2026-02-19 08:00:01] [INFO] [ST01] x"]
        b = ["[2026-03-01 09:11:22] [WARN] [ST09] y"]
        self.assertEqual(
            asset_profiler.compute_fingerprint(a),
            asset_profiler.compute_fingerprint(b),
        )

    def test_fingerprint_differs_diff_format(self):
        a = ["[2026-02-19 08:00:01] [INFO] [ST01] x"]
        b = ['{"ts":"2026","lvl":"INFO","msg":"x"}']
        self.assertNotEqual(
            asset_profiler.compute_fingerprint(a),
            asset_profiler.compute_fingerprint(b),
        )

    def test_profile_file(self):
        with tempfile.TemporaryDirectory() as d:
            fp = _write_sample_log(Path(d))
            prof = asset_profiler.profile_file(fp)
            self.assertEqual(prof.asset_kind, "file")
            self.assertEqual(prof.file_count, 1)
            self.assertTrue(prof.sample_lines)
            self.assertTrue(prof.fingerprint)

    def test_profile_directory(self):
        with tempfile.TemporaryDirectory() as d:
            _write_sample_log(Path(d), "log_2026-02-19.log")
            _write_sample_log(Path(d), "log_2026-02-20.log")
            prof = asset_profiler.profile_directory(d)
            self.assertEqual(prof.asset_kind, "directory")
            self.assertEqual(prof.file_count, 2)

    def test_profile_directory_no_match(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError):
                asset_profiler.profile_directory(d)


# ============================================================
# 3. skill_materializer
# ============================================================

class TestSkillMaterializer(unittest.TestCase):

    def test_build_skill_name(self):
        name = skill_materializer.build_skill_name("EntA", "mes", "src1")
        self.assertTrue(name.startswith("log-parser-"))

    def test_render_parser_skill_md(self):
        md = skill_materializer.render_parser_skill_md(
            skill_name="log-parser-enta-mes",
            tenant_id="EntA",
            business_domain="mes",
            source_dir="/logs",
            fingerprint="abc123",
            sample_fields=["timestamp", "level", "message"],
            file_patterns=["log_<DATE>.log"],
            encoding="utf-8",
        )
        self.assertIn("name: log-parser-enta-mes", md)
        self.assertIn("parse_file", md)
        self.assertIn("abc123", md)

    def test_materialize_parser_skill(self):
        with tempfile.TemporaryDirectory() as d:
            skills_root = Path(d)
            res = skill_materializer.materialize_parser_skill(
                skill_name="log-parser-test",
                parser_code=_GOOD_PARSER_CODE,
                tenant_id="EntA",
                business_domain="mes",
                source_dir="/logs",
                fingerprint="abc123",
                sample_fields=["timestamp", "message"],
                file_patterns=["log_<DATE>.log"],
                encoding="utf-8",
                skills_root=skills_root,
            )
            self.assertFalse(res.reused)
            self.assertTrue(Path(res.skill_md_path).exists())
            self.assertTrue(Path(res.script_path).exists())
            # CLI footer 应被追加
            script = Path(res.script_path).read_text(encoding="utf-8")
            self.assertIn("__main__", script)

    def test_materialize_parser_skill_reuse(self):
        with tempfile.TemporaryDirectory() as d:
            skills_root = Path(d)
            kw = dict(
                skill_name="log-parser-test",
                parser_code=_GOOD_PARSER_CODE,
                tenant_id="EntA",
                business_domain="mes",
                source_dir="/logs",
                fingerprint="abc",
                sample_fields=["message"],
                file_patterns=[],
                encoding="utf-8",
                skills_root=skills_root,
            )
            skill_materializer.materialize_parser_skill(**kw)
            second = skill_materializer.materialize_parser_skill(**kw)
            self.assertTrue(second.reused)

    def test_materialize_structured_skill(self):
        with tempfile.TemporaryDirectory() as d:
            res = skill_materializer.materialize_structured_skill(
                skill_name="query-enta-orders",
                tenant_id="EntA",
                source_type="mysql",
                source_id="orders",
                schema_summary="| col | desc |",
                skills_root=Path(d),
            )
            self.assertTrue(Path(res.skill_md_path).exists())
            self.assertIsNone(res.script_path)


# ============================================================
# 4. parser_skill_registry
# ============================================================

class TestParserSkillRegistry(unittest.TestCase):

    def _make_registry(self, d: str) -> ParserSkillRegistry:
        return ParserSkillRegistry(index_path=Path(d) / "idx.json")

    def _record(self, **over) -> ParserSkillRecord:
        base = dict(
            tenant_id="EntA",
            source_id="src1",
            skill_name="log-parser-enta",
            skill_dir="/skills/log-parser-enta",
            fingerprint="fp123",
            source_path="/logs/a",
            business_domain="mes",
        )
        base.update(over)
        return ParserSkillRecord(**base)

    def test_register_and_find_by_dir(self):
        with tempfile.TemporaryDirectory() as d:
            reg = self._make_registry(d)
            reg.register(self._record())
            hit = reg.find_by_dir("EntA", "/logs/a")
            self.assertIsNotNone(hit)
            self.assertEqual(hit.skill_name, "log-parser-enta")

    def test_find_by_fingerprint(self):
        with tempfile.TemporaryDirectory() as d:
            reg = self._make_registry(d)
            reg.register(self._record())
            hit = reg.find_by_fingerprint("EntA", "fp123")
            self.assertIsNotNone(hit)

    def test_resolve_dir_priority(self):
        with tempfile.TemporaryDirectory() as d:
            reg = self._make_registry(d)
            reg.register(self._record())
            hit = reg.resolve("EntA", "/logs/a", "different_fp")
            self.assertIsNotNone(hit)

    def test_resolve_miss(self):
        with tempfile.TemporaryDirectory() as d:
            reg = self._make_registry(d)
            self.assertIsNone(reg.resolve("EntA", "/nope", "nope"))

    def test_persistence_reload(self):
        with tempfile.TemporaryDirectory() as d:
            idx = Path(d) / "idx.json"
            reg1 = ParserSkillRegistry(index_path=idx)
            reg1.register(self._record())
            reg2 = ParserSkillRegistry(index_path=idx)
            self.assertEqual(len(reg2.all_records()), 1)

    def test_register_overwrites_same_source(self):
        with tempfile.TemporaryDirectory() as d:
            reg = self._make_registry(d)
            reg.register(self._record(skill_name="v1"))
            reg.register(self._record(skill_name="v2"))
            recs = reg.all_records()
            self.assertEqual(len(recs), 1)
            self.assertEqual(recs[0].skill_name, "v2")


# ============================================================
# 5. parser_orchestrator (mock LLM)
# ============================================================

class _MockLLMResponse:
    def __init__(self, content: str) -> None:
        self.content = content


class _MockLLM:
    """返回固定 parser 代码的 LLM stub。"""

    def __init__(self, code: str) -> None:
        self._code = code
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        return _MockLLMResponse(self._code)


class _FlakyLLM:
    """第一次返回坏代码，第二次返回好代码（验证重试）。"""

    def __init__(self, bad: str, good: str) -> None:
        self._bad = bad
        self._good = good
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        return _MockLLMResponse(self._bad if self.calls == 1 else self._good)


class TestOrchestrator(unittest.TestCase):

    def setUp(self):
        # 隔离注册表，避免污染真实索引
        self._tmp = tempfile.TemporaryDirectory()
        self._reg = ParserSkillRegistry(index_path=Path(self._tmp.name) / "idx.json")
        self._orig_get = parser_orchestrator.get_parser_skill_registry
        parser_orchestrator.get_parser_skill_registry = lambda: self._reg
        # 隔离 skills 输出目录
        self._skills_root = Path(self._tmp.name) / "skills"
        self._orig_root = skill_materializer._SKILLS_ROOT
        skill_materializer._SKILLS_ROOT = self._skills_root

    def tearDown(self):
        parser_orchestrator.get_parser_skill_registry = self._orig_get
        skill_materializer._SKILLS_ROOT = self._orig_root
        self._tmp.cleanup()

    def test_onboard_raw_success(self):
        with tempfile.TemporaryDirectory() as d:
            _write_sample_log(Path(d), "log_2026-02-19.log")
            result = parser_orchestrator.onboard_raw_asset(
                tenant_id="EntA",
                source_id="src1",
                path=d,
                business_domain="mes",
                llm=_MockLLM(_GOOD_PARSER_CODE),
            )
            self.assertTrue(result.success, result.reason)
            self.assertFalse(result.reused)
            self.assertTrue(Path(result.skill_dir).exists())

    def test_onboard_raw_reuse_second_time(self):
        with tempfile.TemporaryDirectory() as d:
            _write_sample_log(Path(d), "log_2026-02-19.log")
            first = parser_orchestrator.onboard_raw_asset(
                tenant_id="EntA", source_id="src1", path=d,
                llm=_MockLLM(_GOOD_PARSER_CODE),
            )
            self.assertTrue(first.success)
            second = parser_orchestrator.onboard_raw_asset(
                tenant_id="EntA", source_id="src1", path=d,
                llm=_MockLLM(_GOOD_PARSER_CODE),
            )
            self.assertTrue(second.reused)

    def test_onboard_raw_retry_then_success(self):
        bad = "def parse_file(p):\n    return []\n"  # 空结果 → 验证失败
        flaky = _FlakyLLM(bad, _GOOD_PARSER_CODE)
        with tempfile.TemporaryDirectory() as d:
            _write_sample_log(Path(d), "log_2026-02-19.log")
            result = parser_orchestrator.onboard_raw_asset(
                tenant_id="EntA", source_id="src1", path=d,
                llm=flaky, max_retries=3,
            )
            self.assertTrue(result.success, result.reason)
            self.assertGreaterEqual(flaky.calls, 2)

    def test_onboard_raw_all_retries_fail(self):
        bad = "def parse_file(p):\n    return []\n"
        with tempfile.TemporaryDirectory() as d:
            _write_sample_log(Path(d), "log_2026-02-19.log")
            result = parser_orchestrator.onboard_raw_asset(
                tenant_id="EntA", source_id="src1", path=d,
                llm=_MockLLM(bad), max_retries=2,
            )
            self.assertFalse(result.success)
            self.assertEqual(result.attempts, 2)

    def test_onboard_raw_path_missing(self):
        result = parser_orchestrator.onboard_raw_asset(
            tenant_id="EntA", source_id="src1", path="/nonexistent/dir",
            llm=_MockLLM(_GOOD_PARSER_CODE),
        )
        self.assertFalse(result.success)
        self.assertIn("感知失败", result.reason)

    def test_onboard_structured_asset(self):
        result = parser_orchestrator.onboard_structured_asset(
            tenant_id="EntA", source_id="orders", source_type="mysql",
            schema_summary="| col | desc |",
        )
        self.assertTrue(result.success)
        self.assertTrue(result.skill_name.startswith("query-"))

    def test_onboard_data_source_routes_structured(self):
        result = parser_orchestrator.onboard_data_source(
            tenant_id="EntA", source_id="orders", source_type="mysql",
        )
        self.assertTrue(result.success)
        self.assertTrue(result.skill_name.startswith("query-"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
