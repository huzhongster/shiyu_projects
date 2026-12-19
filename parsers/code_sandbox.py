# -*- coding: utf-8 -*-
"""
代码沙箱（安全核心）
====================
P2 自由代码生成路线的安全基石。负责安全地执行 LLM 生成的自由 Python
解析代码，绝不在主进程中 exec()。

多层隔离策略：
  1. AST 静态扫描：拒绝危险导入/调用（os.system / subprocess / socket /
     eval / exec / __import__ / open(写模式) / shutil.rmtree 等）
  2. 子进程隔离执行：独立 Python 子进程，配合 resource.setrlimit 限制
     CPU 时间与内存，超时强杀
  3. 结果正确性验证：返回必须是 list[dict] 且非空，关键字段非空率达标，
     时间戳可解析，解析记录数与样本量级匹配

安全警告：
  本模块执行的是 LLM 生成的不可信代码。任何对隔离策略的削弱都可能导致
  远程代码执行（RCE）。修改前请充分评估 OWASP A03/A08 风险。
"""

from __future__ import annotations

import ast
import json
import logging
import os
import sys
import tempfile
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("deepagent_plc.parsers.sandbox")


# ============================================================
# 数据结构
# ============================================================

@dataclass
class StaticScanResult:
    """AST 静态扫描结果。"""
    passed: bool
    violations: list[str] = field(default_factory=list)


@dataclass
class ValidationResult:
    """沙箱执行 + 正确性验证的综合结果。"""
    passed: bool
    reason: str = ""
    records: list[dict] | None = None     # 验证成功时的解析样例记录
    record_count: int = 0
    metrics: dict = field(default_factory=dict)   # 命中率/字段非空率等指标
    stderr: str = ""                              # 子进程 stderr（失败时反馈给 LLM 重试）


# ============================================================
# 1. AST 静态扫描（黑名单）
# ============================================================

# 禁止导入的模块（前缀匹配，含子模块）
_FORBIDDEN_IMPORTS: frozenset[str] = frozenset({
    "subprocess", "socket", "shutil", "ctypes", "multiprocessing",
    "asyncio", "threading", "signal", "pty", "fcntl", "resource",
    "urllib", "http", "ftplib", "smtplib", "telnetlib", "requests",
    "pickle", "marshal", "importlib", "pip", "setuptools",
})

# 完全禁止的内置函数/属性名（按名称匹配调用与属性访问）
_FORBIDDEN_NAMES: frozenset[str] = frozenset({
    "eval", "exec", "compile", "__import__", "globals", "locals",
    "vars", "getattr", "setattr", "delattr", "memoryview",
})

# os 模块下被禁止的危险属性
_FORBIDDEN_OS_ATTRS: frozenset[str] = frozenset({
    "system", "popen", "remove", "removedirs", "rmdir", "unlink",
    "rename", "replace", "chmod", "chown", "kill", "exec", "execv",
    "execve", "execvp", "spawn", "spawnv", "fork", "putenv",
    "startfile",
})


class _DangerVisitor(ast.NodeVisitor):
    """遍历 AST 收集危险节点。"""

    def __init__(self) -> None:
        self.violations: list[str] = []

    def _flag(self, node: ast.AST, msg: str) -> None:
        lineno = getattr(node, "lineno", "?")
        self.violations.append(f"L{lineno}: {msg}")

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            top = alias.name.split(".")[0]
            if top in _FORBIDDEN_IMPORTS:
                self._flag(node, f"禁止导入模块 '{alias.name}'")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        top = (node.module or "").split(".")[0]
        if top in _FORBIDDEN_IMPORTS:
            self._flag(node, f"禁止从模块 '{node.module}' 导入")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in _FORBIDDEN_NAMES:
            self._flag(node, f"禁止使用名称 '{node.id}'")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # 拦截 os.system / os.remove 等
        if isinstance(node.value, ast.Name) and node.value.id == "os":
            if node.attr in _FORBIDDEN_OS_ATTRS:
                self._flag(node, f"禁止调用 os.{node.attr}")
        # 拦截 __builtins__ / __subclasses__ 等沙箱逃逸常用属性
        if node.attr in {"__subclasses__", "__bases__", "__globals__",
                         "__builtins__", "__getattribute__", "__class__"}:
            self._flag(node, f"禁止访问敏感属性 '{node.attr}'")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        # 拦截以写模式打开文件: open(path, "w"/"a"/"x"/"+")
        func = node.func
        if isinstance(func, ast.Name) and func.id == "open":
            mode = self._extract_open_mode(node)
            if mode and any(c in mode for c in ("w", "a", "x", "+")):
                self._flag(node, f"禁止以写模式打开文件 (mode='{mode}')")
        self.generic_visit(node)

    @staticmethod
    def _extract_open_mode(node: ast.Call) -> str | None:
        # open(path, mode) 位置参数
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            val = node.args[1].value
            if isinstance(val, str):
                return val
        # open(path, mode=...) 关键字参数
        for kw in node.keywords:
            if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                if isinstance(kw.value.value, str):
                    return kw.value.value
        return None


def scan_code(code: str) -> StaticScanResult:
    """对生成的代码做 AST 静态黑名单扫描。

    Args:
        code: 待扫描的 Python 源代码

    Returns:
        StaticScanResult，passed=False 时 violations 含具体原因。
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return StaticScanResult(passed=False, violations=[f"语法错误: {exc}"])

    visitor = _DangerVisitor()
    visitor.visit(tree)
    return StaticScanResult(
        passed=not visitor.violations,
        violations=visitor.violations,
    )


# ============================================================
# 2. 子进程隔离执行
# ============================================================

# 子进程内的执行包装脚本。通过 resource 限制 CPU/内存（仅 POSIX），
# 加载目标代码模块，调用 entrypoint(sample_path)，将结果以 JSON 输出到 stdout。
_RUNNER_TEMPLATE = textwrap.dedent(
    '''
    import json, sys, runpy, importlib.util

    def _apply_limits(cpu_seconds, mem_bytes):
        try:
            import resource
        except Exception:
            return
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
        except Exception:
            pass
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        except Exception:
            pass

    def main():
        params = json.loads(sys.argv[1])
        _apply_limits(params["cpu_seconds"], params["mem_bytes"])

        module_path = params["module_path"]
        entrypoint = params["entrypoint"]
        sample_path = params["sample_path"]

        spec = importlib.util.spec_from_file_location("_generated_parser", module_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        fn = getattr(module, entrypoint, None)
        if fn is None:
            print(json.dumps({"__sandbox_error__": "missing entrypoint: " + entrypoint}))
            return

        result = fn(sample_path)
        # 仅序列化可 JSON 化的结果，限制大小防止 OOM 回传
        out = result[:1000] if isinstance(result, list) else result
        print(json.dumps({"__sandbox_ok__": True, "result": out}, default=str))

    if __name__ == "__main__":
        try:
            main()
        except MemoryError:
            print(json.dumps({"__sandbox_error__": "MemoryError (超出内存限制)"}))
        except Exception as exc:
            print(json.dumps({"__sandbox_error__": repr(exc)}))
    '''
).strip()


@dataclass
class SandboxRunResult:
    """子进程执行的原始结果。"""
    ok: bool
    result: object = None
    error: str = ""
    stderr: str = ""
    timed_out: bool = False


def run_in_subprocess(
    code: str,
    sample_path: str,
    entrypoint: str = "parse_file",
    timeout: float = 10.0,
    cpu_seconds: int = 8,
    mem_limit_mb: int = 256,
) -> SandboxRunResult:
    """在隔离子进程中执行生成的解析代码。

    Args:
        code: 生成的解析器源代码（须含 entrypoint 函数）
        sample_path: 传入 entrypoint 的样本文件路径（只读）
        entrypoint: 调用的函数名（parse_file / parse_directory）
        timeout: 墙钟超时秒数（强杀）
        cpu_seconds: 子进程 CPU 时间上限（POSIX RLIMIT_CPU）
        mem_limit_mb: 子进程内存上限（POSIX RLIMIT_AS）

    Returns:
        SandboxRunResult
    """
    import subprocess  # 仅在受控父进程中使用，不暴露给被测代码

    logger.info(
        "沙箱子进程启动 | entrypoint=%s sample=%s timeout=%.0fs cpu=%ds mem=%dMB 代码=%d行",
        entrypoint, Path(sample_path).name, timeout, cpu_seconds, mem_limit_mb,
        code.count('\n') + 1,
    )

    with tempfile.TemporaryDirectory(prefix="sandbox_") as tmpdir:
        module_path = Path(tmpdir) / "generated_parser.py"
        module_path.write_text(code, encoding="utf-8")
        runner_path = Path(tmpdir) / "_runner.py"
        runner_path.write_text(_RUNNER_TEMPLATE, encoding="utf-8")

        params = json.dumps({
            "module_path": str(module_path),
            "entrypoint": entrypoint,
            "sample_path": str(sample_path),
            "cpu_seconds": cpu_seconds,
            "mem_bytes": mem_limit_mb * 1024 * 1024,
        })

        # 受限环境：清空 PATH 之外的多数变量，禁止继承敏感配置
        safe_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONHASHSEED": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            # 显式制造无网络代理，降低意外外联
            "no_proxy": "*",
        }

        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(runner_path), params],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=tmpdir,
                env=safe_env,
            )
        except subprocess.TimeoutExpired as exc:
            logger.warning("沙箱子进程超时 | 限制=%.0fs", timeout)
            return SandboxRunResult(
                ok=False,
                error=f"执行超时（>{timeout}s），已强杀",
                stderr=(exc.stderr or "") if isinstance(exc.stderr, str) else "",
                timed_out=True,
            )

        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()

        logger.info(
            "沙箱子进程结束 | returncode=%d stdout=%d chars stderr=%d chars",
            proc.returncode, len(stdout), len(stderr),
        )

        if not stdout:
            logger.warning("沙箱子进程无输出 | stderr=%s", stderr[:200] if stderr else "(空)")
            return SandboxRunResult(
                ok=False,
                error=f"子进程无输出（returncode={proc.returncode}）",
                stderr=stderr,
            )

        # 取最后一行 JSON（生成代码可能有打印噪声）
        last_line = stdout.splitlines()[-1]
        try:
            payload = json.loads(last_line)
        except json.JSONDecodeError:
            logger.warning("沙箱子进程输出非合法 JSON | 最后一行=%s", last_line[:200])
            return SandboxRunResult(
                ok=False,
                error="子进程输出非合法 JSON",
                stderr=stderr or stdout[-500:],
            )

        if payload.get("__sandbox_error__"):
            logger.warning("沙箱子进程报错 | error=%s", payload["__sandbox_error__"])
            return SandboxRunResult(
                ok=False,
                error=str(payload["__sandbox_error__"]),
                stderr=stderr,
            )

        if payload.get("__sandbox_ok__"):
            result = payload.get("result")
            result_count = len(result) if isinstance(result, list) else 0
            logger.info("沙箱子进程成功 | 解析记录数=%d", result_count)
            return SandboxRunResult(
                ok=True,
                result=result,
                stderr=stderr,
            )

        logger.warning("沙箱子进程返回未知结构")
        return SandboxRunResult(ok=False, error="未知子进程返回结构", stderr=stderr)


# ============================================================
# 3. 结果正确性验证
# ============================================================

def _try_parse_timestamp(value: object) -> bool:
    """宽松判断一个值是否像可解析的时间戳。"""
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        from dateutil import parser as _dtparser  # 可选依赖
        _dtparser.parse(value, fuzzy=True)
        return True
    except Exception:
        # 退化为常见格式探测
        import re
        return bool(re.search(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", value)
                    or re.search(r"\d{1,2}:\d{2}:\d{2}", value))


def check_output_correctness(
    records: object,
    sample_line_count: int,
    required_fields: tuple[str, ...] = ("timestamp", "message"),
    min_field_fill_rate: float = 0.6,
    min_hit_rate: float = 0.5,
) -> ValidationResult:
    """验证解析结果的正确性。

    Args:
        records: 子进程返回的解析结果（期望 list[dict]）
        sample_line_count: 样本原始行数（用于估算命中率）
        required_fields: 必须存在且高填充率的字段
        min_field_fill_rate: 关键字段最低非空填充率
        min_hit_rate: 解析记录数 / 样本行数 的最低命中率

    Returns:
        ValidationResult
    """
    if not isinstance(records, list):
        return ValidationResult(passed=False, reason=f"返回类型非 list（实际 {type(records).__name__}）")
    if not records:
        return ValidationResult(passed=False, reason="解析结果为空列表")
    if not all(isinstance(r, dict) for r in records):
        return ValidationResult(passed=False, reason="存在非 dict 记录元素")

    count = len(records)
    metrics: dict = {"record_count": count, "sample_lines": sample_line_count}

    # 命中率（解析记录数相对样本行数，多行合并时可 <1，但不应过低）
    hit_rate = count / sample_line_count if sample_line_count else 0.0
    metrics["hit_rate"] = round(hit_rate, 3)
    if hit_rate < min_hit_rate:
        return ValidationResult(
            passed=False,
            reason=f"命中率过低 {hit_rate:.2f} < {min_hit_rate}",
            record_count=count,
            metrics=metrics,
        )

    # 关键字段填充率
    fill_rates: dict[str, float] = {}
    for fld in required_fields:
        present = sum(1 for r in records if r.get(fld) not in (None, "", []))
        fill_rates[fld] = round(present / count, 3)
    metrics["field_fill_rates"] = fill_rates

    low = [f for f, r in fill_rates.items() if r < min_field_fill_rate]
    if low:
        return ValidationResult(
            passed=False,
            reason=f"关键字段填充率不足: {low}（要求 >= {min_field_fill_rate}）",
            record_count=count,
            metrics=metrics,
        )

    # 时间戳可解析性（抽前若干条）
    ts_sample = [r.get("timestamp") for r in records[:50] if r.get("timestamp")]
    if ts_sample:
        ok_ts = sum(1 for t in ts_sample if _try_parse_timestamp(t))
        ts_rate = ok_ts / len(ts_sample)
        metrics["timestamp_parse_rate"] = round(ts_rate, 3)
        if ts_rate < 0.5:
            return ValidationResult(
                passed=False,
                reason=f"时间戳可解析率过低 {ts_rate:.2f}",
                record_count=count,
                metrics=metrics,
            )

    return ValidationResult(
        passed=True,
        reason="验证通过",
        records=records[:20],   # 仅保留少量样例供后续展示
        record_count=count,
        metrics=metrics,
    )


# ============================================================
# 4. 顶层入口：扫描 → 执行 → 验证
# ============================================================

def validate_generated_code(
    code: str,
    sample_path: str,
    sample_line_count: int,
    entrypoint: str = "parse_file",
    timeout: float = 10.0,
    mem_limit_mb: int = 256,
    required_fields: tuple[str, ...] = ("timestamp", "message"),
) -> ValidationResult:
    """对一段生成代码执行完整的安全验证流水线。

    流程：AST 静态扫描 → 子进程隔离执行 → 结果正确性验证。
    任一阶段失败即返回，reason/stderr 可回传给 LLM 用于重试。
    """
    logger.info("代码验证开始 | 样本=%s 代码=%d行 entrypoint=%s",
                Path(sample_path).name, code.count('\n') + 1, entrypoint)

    # 阶段 1：静态扫描
    scan = scan_code(code)
    if not scan.passed:
        logger.warning("静态安全扫描未通过 | violations=%s", scan.violations)
        return ValidationResult(
            passed=False,
            reason="静态安全扫描未通过: " + "; ".join(scan.violations),
        )
    logger.info("阶段1 静态安全扫描 → 通过")

    # 阶段 2：子进程执行
    run = run_in_subprocess(
        code,
        sample_path=sample_path,
        entrypoint=entrypoint,
        timeout=timeout,
        mem_limit_mb=mem_limit_mb,
    )
    if not run.ok:
        logger.warning("阶段2 沙箱执行 → 失败 | reason=%s", run.error)
        return ValidationResult(
            passed=False,
            reason=f"沙箱执行失败: {run.error}",
            stderr=run.stderr,
        )
    logger.info("阶段2 沙箱执行 → 通过 | 返回记录数=%d",
                len(run.result) if isinstance(run.result, list) else 0)

    # 阶段 3：结果验证
    result = check_output_correctness(
        run.result,
        sample_line_count=sample_line_count,
        required_fields=required_fields,
    )
    result.stderr = run.stderr

    if result.passed:
        logger.info(
            "阶段3 正确性验证 → 通过 | 命中率=%.1f%% 记录数=%d 指标=%s",
            result.metrics.get("hit_rate", 0) * 100,
            result.record_count,
            result.metrics,
        )
    else:
        logger.warning("阶段3 正确性验证 → 失败 | reason=%s", result.reason)

    return result
