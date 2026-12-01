"""覆盖率报告生成器。

执行顺序：

1. 跑一遍 ``pytest --cov=app`` 并导出 JSON 覆盖率；
2. 生成 **路由覆盖率**：每条注册接口的端点函数内语句执行比例
   （不再用「命中一行算覆盖」的粗口径）；
3. 生成 **错误码可达性矩阵**：AST 判定「真实触发点（raise/AppError/return 策略）」
   ∪ 动态观测（全量扫描或测试断言中出现过），未实现但有理由的码进白名单。

产物：
* ``var/coverage/route-coverage.md``
* ``var/coverage/error-codes.md``

用法::

    python tools/cov_report.py               # 完整跑一次（红测直接失败）
    python tools/cov_report.py --no-pytest   # 复用已有 coverage.json
    python tools/cov_report.py --allow-dirty # 允许红测也生成报告（仅排障用）
"""

from __future__ import annotations

import argparse
import ast
import inspect
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "var" / "coverage"
COV_JSON = OUT / "coverage.json"
SCAN_JSON = ROOT / "var" / "api-scan" / "report.json"
CODE_RE = re.compile(r"ErrorCode\.([A-Z_]+)")


#: 路由深覆盖阈值：端点函数体内 75% 语句被执行才算「深覆盖」
DEEP_RATIO = 0.75
#: 发布门：总体语句覆盖率下限
STATEMENT_GATE = 70.0


def run_pytest() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests",
        "-q",
        "--cov=app",
        f"--cov-report=json:{COV_JSON}",
    ]
    print("$", " ".join(cmd))
    completed = subprocess.run(cmd, cwd=ROOT, check=False)
    return completed.returncode


def _executed(coverage: dict) -> dict[str, set[int]]:
    files: dict[str, set[int]] = {}
    for path, info in coverage.get("files", {}).items():
        files[path] = set(info.get("executed_lines", []))
    return files


def _statements(func) -> tuple[str, set[int]]:
    """返回（归一化文件路径, 函数内语句行号集合）。"""
    try:
        source_file = inspect.getsourcefile(func) or inspect.getfile(func)
        lines, start = inspect.getsourcelines(func)
    except (OSError, TypeError):  # pragma: no cover
        return "", set()
    text = textwrap.dedent("".join(lines))
    try:
        tree = ast.parse(text)
    except SyntaxError:  # pragma: no cover
        return source_file, set()
    numbers: set[int] = set()
    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", None)
        if lineno is not None and isinstance(node, ast.stmt):
            numbers.add(lineno + start - 1)
    rel = os.path.relpath(pathlib.Path(source_file).resolve(), ROOT)
    return rel, numbers


def route_table(executed: dict[str, set[int]]) -> tuple[list[dict], float]:
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("APP_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    from fastapi.routing import APIRoute

    from app.main import app

    rows: list[dict] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        method = ",".join(sorted(m for m in (route.methods or set())
                                 if m not in {"HEAD", "OPTIONS"}))
        path, numbers = _statements(route.endpoint)
        hit = numbers & executed.get(path, set())
        local = len(hit) / len(numbers) if numbers else 0.0
        rows.append(
            {
                "method": method,
                "path": route.path,
                "source": path,
                "statements": len(numbers),
                "covered": len(hit),
                "ratio": local,
                # 「跑过一行」不等于「测过」：端点常有早退分支，
                # 只命中参数校验就退出会虚报覆盖。
                "isCovered": local >= DEEP_RATIO,
                "isTouched": bool(hit),
            }
        )
    rows.sort(key=lambda r: (r["path"], r["method"]))
    covered = sum(1 for r in rows if r["isCovered"])
    ratio = covered / len(rows) if rows else 0.0
    return rows, ratio


def _static_codes() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """AST 静态扫描，返回 (真实触发点, 仅被消费)。

    早期版本直接正则 ``ErrorCode\\.([A-Z_]+)``，把 ``errors.py`` 里的
    ``DEFAULT_MESSAGES`` 字典、以及 ``if err.code != ErrorCode.X`` 这类比较
    全部当成「可触发」，于是报告永远 100% 可达 —— 那是个假阳性。

    现在按语法上下文判定：

    * **触发点**：出现在 ``raise`` 语句、函数调用实参（``AppError(...)`` /
      ``not_found(...)``）、``return``（限流策略元组）或赋值右侧；
    * **仅消费**：只出现在比较、字典键（``DEFAULT_MESSAGES``）里。

    ``errors.py`` 里的 ``DEFAULT_MESSAGES`` 字典会被自动归到「仅消费」，
    但它自己的快捷构造（``not_found`` 等）仍是真实触发点，不能整文件跳过。
    """
    triggered: dict[str, set[str]] = {}
    consumed: dict[str, set[str]] = {}
    trigger_stmts = (ast.Raise, ast.Return, ast.Assign, ast.AnnAssign, ast.Expr)

    for path in (ROOT / "app").rglob("*.py"):
        rel = str(path.relative_to(ROOT))
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover
            continue
        parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            if not isinstance(node.value, ast.Name) or node.value.id != "ErrorCode":
                continue
            # 向上找最近的语句：中间可能隔着 Tuple（限流策略）、Call（AppError）
            ancestor = parents.get(node)
            in_dict = False
            while ancestor is not None and not isinstance(ancestor, ast.stmt):
                if isinstance(ancestor, ast.Dict):
                    in_dict = True  # DEFAULT_MESSAGES 之类的查表数据，不是抛出点
                ancestor = parents.get(ancestor)
            if not in_dict and isinstance(ancestor, trigger_stmts):
                triggered.setdefault(node.attr, set()).add(rel)
            else:
                consumed.setdefault(node.attr, set()).add(rel)
    return triggered, consumed


def _observed_codes() -> set[str]:
    """动态观测：扫描报告里出现过的业务 code + 测试里断言过的数字。"""
    from app.core.errors import ErrorCode

    by_value = {int(member): member.name for member in ErrorCode}
    observed: set[str] = set()
    if SCAN_JSON.exists():
        report = json.loads(SCAN_JSON.read_text(encoding="utf-8"))
        for row in report.get("rows", []):
            code = row.get("code")
            if isinstance(code, int) and code in by_value and code != 0:
                observed.add(by_value[code])
    for path in (ROOT / "tests").rglob("*.py"):
        for token in re.findall(r"\b([45]\d{4})\b", path.read_text(encoding="utf-8")):
            value = int(token)
            if value in by_value:
                observed.add(by_value[value])
    return observed


def write_route_report(rows: list[dict], ratio: float) -> None:
    touched = sum(1 for r in rows if r["isTouched"])
    deep = sum(1 for r in rows if r["isCovered"])
    thin = [r for r in rows if r["isTouched"] and not r["isCovered"]]
    missing = [r for r in rows if not r["isTouched"]]
    stmts = sum(r["statements"] for r in rows)
    hits = sum(r["covered"] for r in rows)
    lines = [
        "# 路由覆盖率报告",
        "",
        f"接口总数 **{len(rows)}**；被触达 **{touched}**；深覆盖（端点语句 "
        f"≥{DEEP_RATIO:.0%}）**{deep}**，比例 **{ratio:.2%}**。",
        f"端点语句合计 {stmts} 行，已执行 {hits} 行（{hits / stmts:.2%}）。" if stmts else "",
        "",
        "> 过去的口径是「端点函数任一语句被执行即算覆盖」，只要参数校验跑过就记满分。"
        f"现在按端点内语句执行比例统计，≥{DEEP_RATIO:.0%} 才算深覆盖。",
        "",
        "| 方法 | 路由 | 语句数 | 已执行 | 深覆盖 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        mark = "✅" if row["isCovered"] else ("🟡" if row["isTouched"] else "❌")
        lines.append(
            f"| {row['method']} | `{row['path']}` | {row['statements']} | "
            f"{row['covered']} ({row['ratio']:.0%}) | {mark} |"
        )
    if thin:
        lines += ["", "## 浅覆盖（只跑过部分分支）", ""]
        lines += [
            f"- `{r['method']} {r['path']}` — {r['covered']}/{r['statements']} 语句"
            for r in sorted(thin, key=lambda r: r["ratio"])
        ]
    if missing:
        lines += ["", "## 完全未触达的接口", ""]
        lines += [f"- `{r['method']} {r['path']}`" for r in missing]
    (OUT / "route-coverage.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_error_report() -> tuple[int, int, int]:
    """写错误码矩阵，返回 (声明数, 未观测数, 无触发点且无理由的数)。"""
    from app.core.errors import DEFAULT_MESSAGES, RESERVED_UNIMPLEMENTED, ErrorCode

    triggered, consumed = _static_codes()
    observed = _observed_codes()
    declared = [m for m in ErrorCode if m is not ErrorCode.OK]

    rows: list[tuple[str, int, str, bool, bool, bool]] = []
    for member in declared:
        throwable = member.name in triggered
        seen = member.name in observed
        reserved = member.name in RESERVED_UNIMPLEMENTED
        rows.append((member.name, int(member), member.value // 100, throwable, seen, reserved))

    unreachable = [r for r in rows if not r[3]]
    unobserved = [r for r in rows if not r[4]]
    # 真正的功能缺口：既没有触发点，也没在 RESERVED_UNIMPLEMENTED 里登记理由
    gaps = [r for r in rows if not r[3] and not r[5]]

    lines = [
        "# 错误码可达性矩阵",
        "",
        f"声明 **{len(rows)}** 个业务错误码；有真实触发点 **{len(rows) - len(unreachable)}**；"
        f"动态已观测 **{len(rows) - len(unobserved)}**；"
        f"未实现且未登记 **{len(gaps)}**。",
        "",
        "口径：",
        "",
        "- **触发点**：AST 判定 ``ErrorCode.X`` 出现在 ``raise`` / 构造函数实参 / "
        "``return`` / 赋值右侧；仅出现在比较或 ``DEFAULT_MESSAGES`` 里不算。",
        "- **动态已观测**：全量扫描报告或测试断言中出现过该码。",
        "- **未实现且未登记**：没有触发点、也没写进 "
        "``app.core.errors.RESERVED_UNIMPLEMENTED`` —— 这是功能缺口，构建会失败。",
        "",
        "| 错误码 | 名称 | HTTP | 触发点 | 已观测 | 登记原因 | 默认文案 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, value, status, throwable, seen, reserved in rows:
        reason = RESERVED_UNIMPLEMENTED.get(name, "")
        lines.append(
            f"| {value} | {name} | {status} | {'✅' if throwable else '⚠️'} | "
            f"{'✅' if seen else '—'} | {reason} | {DEFAULT_MESSAGES.get(value, '')} |"
        )
    if unreachable:
        lines += ["", "## 声明但代码中从未抛出", ""]
        lines += [
            f"- `{value} {name}` — {RESERVED_UNIMPLEMENTED.get(name, '**未登记原因（缺口）**')}"
            for name, value, _, _, _, _ in unreachable
        ]
    if unobserved:
        lines += ["", "## 有触发点但测试未断言过", ""]
        lines += [
            f"- `{value} {name}`"
            for name, value, _, throwable, seen, _ in rows
            if throwable and not seen
        ]
    (OUT / "error-codes.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(rows), len(unobserved), len(gaps)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成路由与错误码覆盖率报告")
    parser.add_argument("--no-pytest", action="store_true", help="复用已有 coverage.json")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="测试失败也继续生成报告（仅排障用，退出码仍非 0）")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    exit_code = 0
    if not args.no_pytest or not COV_JSON.exists():
        exit_code = run_pytest()
        if exit_code != 0:
            print(f"!! pytest 失败（退出码 {exit_code}），覆盖率数字来自残缺的测试运行")
            if not args.allow_dirty:
                # 红测下的覆盖率没有意义：直接失败，避免「覆盖率很高但功能是坏的」
                return exit_code
    if not COV_JSON.exists():
        print("未生成 coverage.json，先安装 pytest-cov：pip install pytest-cov")
        return 2

    coverage = json.loads(COV_JSON.read_text(encoding="utf-8"))
    executed = _executed(coverage)
    rows, ratio = route_table(executed)
    write_route_report(rows, ratio)

    total, missing, gaps = write_error_report()
    summary = coverage.get("totals", {})
    percent = float(summary.get("percent_covered", 0))
    print(f"语句覆盖率 {percent:.2f}%（门限 {STATEMENT_GATE:.0f}%）")
    print(f"路由深覆盖率 {ratio:.2%}（{len(rows)} 条接口，"
          f"未触达 {sum(1 for r in rows if not r['isTouched'])} 条）")
    print(f"错误码 {total} 个，动态未观测 {missing} 个，无触发点且未登记理由 {gaps} 个")
    print(f"报告已写入 {OUT}")

    failed = exit_code != 0
    if percent < STATEMENT_GATE:
        print(f"!! 语句覆盖率低于门限 {STATEMENT_GATE:.0f}%")
        failed = True
    if gaps:
        print("!! 存在既无触发点又未登记理由的错误码，见 error-codes.md")
        failed = True
    if ratio < 0.999:
        print(f"（路由深覆盖率 {ratio:.2%} 未达 100%，作为观察项，不阻断）")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
