"""需求 → 接口 → 测试用例 追溯矩阵生成器。

数据来源（全部真实解析，不手写结论）：

1. ``prd/13_需求条目总表.md`` + ``prd/14_补充需求条目.md`` → ``F-*`` 条目与
   ``BR-*`` / ``AC-*`` 规则号；
2. ``backend/docs/08_需求映射与验收附录.md`` §2 → 每条需求的入口接口与核心表；
3. ``openapi.json``（进程内生成）→ 实际注册的路由；
4. ``backend/tests/*.py`` → 每个 ``test_*`` 函数里出现的 ``/api/v1/...`` 字面量
   （含 f-string 前缀部分）。

产物：``var/traceability.md``（分模块矩阵 + 汇总统计 + 未覆盖清单 + 反向索引）。

用法::

    python tools/gen_traceability.py
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROJECT = ROOT.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "var" / "traceability.md"

REQ_ID = re.compile(r"\bF-[A-Z]+(?:-[A-Z]+)?-\d{3}\b")
RULE_ID = re.compile(r"\bBR-[A-Z]+(?:-[A-Z]+)?-\d{3}\b")
AC_ID = re.compile(r"\bAC-[A-Z]+(?:-[A-Z]+)?-\d{3}\b")
PATH_LIT = re.compile(r'"(/api/v1/[^"]*)"')
ROOT_SEG = re.compile(r"^/api/v1/([a-z0-9\-]+)")
METHOD_WORD = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\b")


# --------------------------------------------------------------- 需求清单
def parse_requirements() -> dict[str, dict]:
    """返回 ``{req_id: {"name", "iface", "tables", "module"}}``。"""
    doc = (ROOT / "docs" / "08_需求映射与验收附录.md").read_text(encoding="utf-8")
    reqs: dict[str, dict] = {}
    for line in doc.splitlines():
        if not line.startswith("| F-"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        req_id = cells[0].strip("`")
        if not REQ_ID.fullmatch(req_id):
            continue
        reqs[req_id] = {
            "name": cells[1],
            "iface": cells[2],
            "tables": cells[3] if len(cells) > 3 else "",
            "module": req_id.split("-")[1],
        }

    # 补齐 08 未单列的条目（来自 prd/13、prd/14 的标题行）
    for name in ("13_需求条目总表.md", "14_补充需求条目.md"):
        text = (PROJECT / "prd" / name).read_text(encoding="utf-8")
        for match in re.finditer(r"^##\s*(F-[A-Z]+(?:-[A-Z]+)?-\d{3})\s+(.+)$", text, re.M):
            req_id, title = match.group(1), match.group(2).strip()
            reqs.setdefault(
                req_id,
                {"name": title, "iface": "", "tables": "", "module": req_id.split("-")[1]},
            )
    return reqs


def parse_rule_ids() -> tuple[set[str], set[str]]:
    rules: set[str] = set()
    acs: set[str] = set()
    for path in sorted((PROJECT / "prd").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        rules |= set(RULE_ID.findall(text))
        acs |= set(AC_ID.findall(text))
    return rules, acs


# --------------------------------------------------------------- 路由
def load_routes() -> dict[str, list[str]]:
    import asyncio

    import httpx

    from app.main import app

    async def _get() -> dict:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://trace") as c:
            return (await c.get("/openapi.json")).json()

    spec = asyncio.run(_get())
    routes: dict[str, list[str]] = {}
    for path, operations in (spec.get("paths") or {}).items():
        routes[path] = sorted(m.upper() for m in operations)
    return routes


def root_of(path: str) -> str | None:
    """``/api/v1/work-orders/{id}/start`` → ``work-orders``。"""
    match = ROOT_SEG.match(path)
    return match.group(1) if match else None


# --------------------------------------------------------------- 测试用例
def parse_tests() -> list[dict]:
    cases: list[dict] = []
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        current: dict | None = None
        for line in path.read_text(encoding="utf-8").splitlines():
            header = re.match(r"^def (test_[A-Za-z0-9_]+)\s*\(", line)
            if header:
                if current:
                    cases.append(current)
                current = {"name": header.group(1), "file": path.name, "roots": set(), "paths": set()}
                continue
            if current is None:
                continue
            for literal in PATH_LIT.findall(line):
                literal = literal.split("{")[0].rstrip("/") or literal
                current["paths"].add(literal)
                root = root_of(literal)
                if root:
                    current["roots"].add(root)
        if current:
            cases.append(current)
    for case in cases:
        case["roots"] = sorted(case["roots"])
        case["paths"] = sorted(case["paths"])
    return cases


# --------------------------------------------------------------- 需求 ↔ 接口
def req_roots(iface: str, tables: str) -> tuple[list[str], list[str]]:
    """把「入口接口」单元解析成资源名。

    ``GET/PUT /config/layouts/{entity}``、``/products/{id}/bom``、``/expand``
    （相对前一段）这类写法都要归到 ``config`` / ``products``。返回
    ``(资源名, 表名)``，资源名尚需用 :func:`resolve` 对齐到真实路由。
    """
    cleaned = METHOD_WORD.sub(" ", iface)
    roots: list[str] = []
    last_root: str | None = None
    for part in re.split(r"、|,|;", cleaned):
        tokens = re.findall(r"/[A-Za-z0-9\-]+", part)
        if not tokens:
            continue
        seg = tokens[0].strip("/")
        if not seg or seg.startswith("{"):
            continue
        last_root = seg
        roots.append(seg)
    table_names = re.findall(r"`([a-z][a-z0-9_]*)`", tables)
    return [r for r in dict.fromkeys(roots) if r], table_names


def resolve(root: str, routes: dict[str, list[str]]) -> list[str]:
    """把文档里的资源名对齐到真实路由资源根。

    文档粒度与实现粒度不一致（文档写 ``/purchase-orders``、``/stocktakes``、
    ``/shipments``，实现挂在 ``/purchase/orders``、``/stock/stocktakes``、
    ``/sales/shipments`` 之下），因此按「去掉连字符与斜杠后做子串包含」对齐。
    """
    key = root.replace("-", "").lower()
    hits: list[str] = []
    for path in routes:
        flat = path.replace("-", "").replace("/", "").lower()
        if key in flat:
            seg = root_of(path)
            if seg and seg not in hits:
                hits.append(seg)
    return sorted(hits)


# --------------------------------------------------------------- 主流程
def main() -> int:
    reqs = parse_requirements()
    rules, acs = parse_rule_ids()
    routes = load_routes()
    cases = parse_tests()

    route_roots = {r for r in (root_of(p) for p in routes) if r}
    covered_roots: dict[str, list[str]] = {}
    for case in cases:
        for root in case["roots"]:
            covered_roots.setdefault(root, []).append(f"{case['file']}::{case['name']}")

    lines: list[str] = []
    add = lines.append
    add("# 需求 → 接口 → 测试用例 追溯矩阵")
    add("")
    add("> 本文件由 `backend/tools/gen_traceability.py` 自动生成，请勿手工编辑。")
    add("> 数据源：`prd/13` + `prd/14`（需求条目）、`backend/docs/08` §2（映射）、")
    add("> `openapi.json`（实际路由）、`backend/tests/*.py`（用例里的 `/api/v1/...` 字面量）。")
    add("")
    add("判定口径：**✅ 已覆盖** = 至少一个用例直接请求过该需求的入口资源；")
    add("**⚠️ 接口在、用例缺** = 路由已注册但没有用例引用其资源根；")
    add("**❌ 接口缺** = `docs/08` 有映射但 `openapi.json` 里找不到对应路由。")
    add("")

    matched = 0
    covered = 0
    modules: dict[str, list[str]] = {}
    rows: dict[str, list[str]] = {}

    for req_id, info in sorted(reqs.items()):
        names, table_names = req_roots(info["iface"], info["tables"])
        resolved: dict[str, list[str]] = {n: resolve(n, routes) for n in names}
        implemented = [r for n in names for r in resolved[n]]
        hit_cases = sorted(
            {c for r in resolved.values() for root in r for c in covered_roots.get(root, [])}
        )
        if implemented:
            matched += 1
        if hit_cases:
            covered += 1
        if not info["iface"]:
            status = "未映射接口"
        elif hit_cases:
            status = "✅ 已覆盖"
        elif implemented:
            status = "⚠️ 接口在、用例缺"
        else:
            status = "❌ 接口缺"
        modules.setdefault(info["module"], []).append(req_id)
        first = "—"
        if hit_cases:
            file_name, _, func = hit_cases[0].partition("::")
            first = f"{file_name}::{func[:36]}"
        rows[req_id] = [
            req_id,
            info["name"].replace("|", "/"),
            info["iface"].replace("|", "/") or "—",
            status,
            first,
            str(len(hit_cases)),
        ]

    add("## 1 总览")
    add("")
    add("| 维度 | 数值 |")
    add("|---|---|")
    add(f"| 需求条目（`F-*`） | {len(reqs)} |")
    add(f"| 在 `openapi.json` 找到入口路由 | {matched} |")
    add(f"| 至少一个用例直接触达 | {covered} |")
    add(f"| 业务规则号（`BR-*`） | {len(rules)} |")
    add(f"| 验收号（`AC-*`） | {len(acs)} |")
    add(f"| 已注册路由（路径数） | {len(routes)} |")
    add(f"| 测试用例函数 | {len(cases)} |")
    add(f"| 用例触达的资源根 | {len(covered_roots)} / {len(route_roots)} |")
    add("")
    add("## 2 分模块矩阵")
    add("")
    for module in sorted(modules):
        ids = modules[module]
        done = sum(1 for i in ids if rows[i][3] == "✅ 已覆盖")
        add(f"### 2.{module}（覆盖 {done}/{len(ids)}）")
        add("")
        add("| 需求 | 名称 | 入口接口 | 状态 | 首个用例 | 用例数 |")
        add("|---|---|---|---|---|---|")
        for req_id in ids:
            add("| " + " | ".join(rows[req_id]) + " |")
        add("")

    add("## 3 未覆盖清单")
    add("")
    gaps = [rows[i] for i in sorted(rows) if not rows[i][3].startswith("✅")]
    if gaps:
        add("| 需求 | 名称 | 入口接口 | 状态 | 处理建议 |")
        add("|---|---|---|---|---|")
        for row in gaps:
            advice = (
                "补业务用例（接口已实现，缺直接断言）"
                if row[3].startswith("⚠️")
                else "补实现或修正文档映射（路由未暴露）"
            )
            add(f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} | {advice} |")
    else:
        add("无。")
    add("")

    add("## 4 反向索引（资源根 → 用例）")
    add("")
    add("| 资源根 | 用例数 | 代表用例 |")
    add("|---|---|---|")
    for root in sorted(covered_roots):
        entries = covered_roots[root]
        add(f"| `{root}` | {len(entries)} | `{entries[0]}` |")
    add("")
    missed = sorted(route_roots - set(covered_roots))
    add("### 4.1 无用例触达的资源根")
    add("")
    add("、".join(f"`{r}`" for r in missed) if missed else "无。")
    add("")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        f"[traceability] 需求 {len(reqs)} / 路由可定位 {matched} / 有用例 {covered} / "
        f"BR {len(rules)} / AC {len(acs)} / 用例 {len(cases)} → {OUT}"
    )
    print(json.dumps({"requirements": len(reqs), "covered": covered}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
