#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/openapi_assert.py —— 纯离线校验 v1 契约的静态一致性。

为什么不用 HTTP 就能查
----------------------
``server.app.openapi()`` 由 FastAPI 反射路由表生成，**不连库、不联网、不起服务**，
所以这一步是整条回归链里最快的一环（~1s），适合当第一道门禁。

它专门抓那些"跑起来才发现"的契约问题：

* ``summary`` 写空 → 前端/文档生成器显示成 ``/api/v1/spc/package`` 这种裸路径
* ``operationId`` 撞名 → 任何 OpenAPI 代码生成器都会静默覆盖掉一个端点
* **动态路由挡住静态路由** → ``/supplier/{code}`` 如果先注册，``/supplier/profile``
  就永远 404，而且返回的是"供应商 code 不存在"，看起来像数据问题
* ``/api/v1`` 下混进 HEAD/OPTIONS → 端点计数虚高
* ``REQUIRED_ENDPOINTS`` 少一个 → 前端某页直接白屏

最后一条（静态优先）是**只能靠注册顺序**判断的，用 HTTP 逐个试虽然也能发现，
但要 100+ 次请求；这里直接读路由表顺序，0 请求。

用法
----
    python tools/openapi_assert.py
    python tools/openapi_assert.py --json out.json
    python tools/openapi_assert.py --verbose      # 打印每个端点

退出码
------
    0  全部通过（WARN 不算失败）
    1  有 FAIL
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "skills" / "_shared"):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
PREFIX = "/api/v1"

#: 基线文件。端点增减属正常演进，但**必须是显式动作**：
#: 用 ``python tools/openapi_assert.py --write-baseline`` 重新生成，
#: 让"我加了/删了端点"这件事在 diff 里留痕。
#:
#: 为什么从常量改成文件、且漂移从 WARN 改成 FAIL
#: -------------------------------------------
#: 旧实现把基线写成模块常量，漂移只 WARN。后果是常量长期停在 105/107，
#: 而实测早已是 120/122 —— 门禁一直绿，就没人回头看。一条只输出 "!" 的
#: 检查等于没有检查。现在：基线外置成 ``tools/openapi_baseline.json``，
#: 数量对不上直接 FAIL，并提示该跑哪个命令。
BASELINE_FILE = ROOT / "tools" / "openapi_baseline.json"

#: ``summary`` 最小长度。低于此值基本等于没写（如 "查询"、"get"）。
SUMMARY_MIN = 8

_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")


class Results:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, check: str, status: str, detail: str, count: int = 1) -> None:
        self.items.append({"check": check, "status": status, "detail": detail, "count": count})

    def ok(self, check: str, detail: str) -> None:
        self.add(check, PASS, detail)

    def warn(self, check: str, detail: str, count: int = 1) -> None:
        self.add(check, WARN, detail, count)

    def fail(self, check: str, detail: str, count: int = 1) -> None:
        self.add(check, FAIL, detail, count)

    @property
    def failed(self) -> bool:
        return any(i["status"] == FAIL for i in self.items)

    def counts(self) -> dict[str, int]:
        out = {PASS: 0, WARN: 0, FAIL: 0}
        for i in self.items:
            out[i["status"]] = out.get(i["status"], 0) + 1
        return out


def _segments(path: str) -> list[str]:
    return [s for s in path.strip("/").split("/") if s != ""]


def _is_dynamic(seg: str) -> bool:
    return seg.startswith("{") and seg.endswith("}")


def _shadowed_by(dynamic: str, static: str) -> bool:
    """``dynamic`` 这条路由是否会吃掉本该给 ``static`` 的请求。"""
    d, s = _segments(dynamic), _segments(static)
    if len(d) != len(s):
        return False
    if all(_is_dynamic(x) for x in d) and all(_is_dynamic(x) for x in s):
        return False  # 两条都是动态，谁先谁后都只是语义问题，不算遮挡
    for a, b in zip(d, s):
        if _is_dynamic(a):
            if _is_dynamic(b):
                return False
            continue  # 动态段能匹配任意字面量
        if a != b:
            return False
    return dynamic != static


def _iter_routes(app: Any) -> list[Any]:
    from fastapi.routing import APIRoute

    return [r for r in app.routes if isinstance(r, APIRoute)]


def _count_ops(v1: dict[str, dict[str, Any]]) -> tuple[int, dict[str, int]]:
    total = 0
    by_method: dict[str, int] = {}
    for _p, item in v1.items():
        for m in item:
            if m in _HTTP_METHODS:
                total += 1
                by_method[m.upper()] = by_method.get(m.upper(), 0) + 1
    return total, dict(sorted(by_method.items()))


def load_baseline(res: Results) -> dict[str, Any]:
    """读基线；缺失只告警不失败（首次拉代码就跑门禁的场景）。"""
    if not BASELINE_FILE.exists():
        res.warn(
            "基线",
            f"缺 {BASELINE_FILE.name}，本次跳过漂移检查；用 --write-baseline 生成",
        )
        return {}
    try:
        return json.loads(BASELINE_FILE.read_text("utf-8"))
    except Exception as e:  # noqa: BLE001
        res.fail("基线", f"{BASELINE_FILE.name} 解析失败：{type(e).__name__}: {e}")
        return {}


def check_paths(res: Results, spec: dict[str, Any], baseline: dict[str, Any]) -> dict[str, dict[str, Any]]:
    paths = spec.get("paths") or {}
    v1 = {p: v for p, v in paths.items() if p.startswith(PREFIX)}
    total_ops, by_method = _count_ops(v1)
    hint = "；若属预期演进，运行 `python tools/openapi_assert.py --write-baseline` 并提交基线 diff"

    b_paths = baseline.get("paths")
    if b_paths is None:
        pass  # load_baseline 已告警
    elif len(v1) == b_paths:
        res.ok("路径模板数", f"{len(v1)} 个（与基线一致）")
    else:
        res.fail("路径模板数", f"{len(v1)} 个，基线 {b_paths}{hint}")

    b_ops = baseline.get("ops")
    if b_ops is None:
        pass
    elif total_ops == b_ops:
        res.ok("端点数", f"{total_ops} 个（与基线一致）")
    else:
        res.fail("端点数", f"{total_ops} 个，基线 {b_ops}{hint}")

    b_by = baseline.get("by_method")
    if b_by:
        if by_method == b_by:
            res.ok("方法分布", json.dumps(by_method, ensure_ascii=False))
        else:
            res.fail(
                "方法分布",
                f"实际 {json.dumps(by_method, ensure_ascii=False)}，基线 {json.dumps(b_by, ensure_ascii=False)}{hint}",
            )
    else:
        res.ok("方法分布", json.dumps(by_method, ensure_ascii=False))

    bad_methods = []
    for m in ("head", "options"):
        hits = [p for p, item in v1.items() if m in item]
        if hits:
            bad_methods.append(f"{m.upper()} 出现在 {hits[:5]}")
    if bad_methods:
        res.fail("禁用手法", "；".join(bad_methods))
    else:
        res.ok("禁用手法", f"{PREFIX} 下无 HEAD / OPTIONS")

    trailing = [p for p in v1 if p != PREFIX and p.endswith("/")]
    if trailing:
        res.warn("尾斜杠", f"{len(trailing)} 条以 / 结尾：{trailing[:5]}（易与不带斜杠的重复注册）")
    else:
        res.ok("尾斜杠", "无多余尾斜杠")

    return v1


def check_summary(res: Results, v1: dict[str, dict[str, Any]]) -> None:
    missing, short = [], []
    for path, item in v1.items():
        for m, op in item.items():
            if m not in _HTTP_METHODS:
                continue
            s = (op.get("summary") or "").strip()
            if not s:
                missing.append(f"{m.upper()} {path}")
            elif len(s) < SUMMARY_MIN:
                short.append(f"{m.upper()} {path} → {s!r}")
    if missing:
        res.fail("summary 缺失", f"{len(missing)} 个：{missing[:5]}")
    else:
        res.ok("summary 缺失", "0 个（全部端点都有摘要）")
    if short:
        res.warn("summary 过短", f"{len(short)} 个 < {SUMMARY_MIN} 字：{short[:5]}")
    else:
        res.ok("summary 过短", f"0 个（均 ≥ {SUMMARY_MIN} 字）")


def check_operation_id(res: Results, v1: dict[str, dict[str, Any]]) -> None:
    seen: dict[str, list[str]] = {}
    for path, item in v1.items():
        for m, op in item.items():
            if m not in _HTTP_METHODS:
                continue
            oid = (op.get("operationId") or "").strip()
            if not oid:
                res.fail("operationId 缺失", f"{m.upper()} {path}")
                continue
            seen.setdefault(oid, []).append(f"{m.upper()} {path}")
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    if dup:
        res.fail("operationId 唯一", f"{len(dup)} 组撞名：{list(dup.items())[:3]}")
    else:
        res.ok("operationId 唯一", f"{len(seen)} 个全唯一")


def check_path_params(res: Results, v1: dict[str, dict[str, Any]]) -> None:
    bad: list[str] = []
    for path, item in v1.items():
        declared = set(re.findall(r"\{([^{}]+)\}", path))
        for m, op in item.items():
            if m not in _HTTP_METHODS:
                continue
            params = op.get("parameters") or []
            in_path = {
                p.get("name")
                for p in params
                if p.get("in") == "path"
            }
            for name in sorted(declared - in_path):
                bad.append(f"{m.upper()} {path} 缺 {name}")
            for p in params:
                if p.get("in") == "path" and p.get("required") is not True:
                    bad.append(f"{m.upper()} {path} 的 {p.get('name')} 未标 required=true")
    if bad:
        res.fail("path 参数声明", f"{len(bad)} 处问题：{bad[:5]}")
    else:
        res.ok("path 参数声明", "全部 path 参数都在 parameters 中且 required=true")


def check_tags(res: Results, v1: dict[str, dict[str, Any]]) -> None:
    bad: list[str] = []
    domains: dict[str, int] = {}
    for path, item in v1.items():
        for m, op in item.items():
            if m not in _HTTP_METHODS:
                continue
            tags = op.get("tags") or []
            if not tags or tags[0] != "v1":
                bad.append(f"{m.upper()} {path} 首标签={tags[:1]}")
                continue
            others = [t for t in tags[1:] if t.startswith("v1 · ")]
            if not others:
                bad.append(f"{m.upper()} {path} 缺模块标签（v1 · <域>）")
                continue
            for t in others:
                domains[t] = domains.get(t, 0) + 1
    if bad:
        res.fail("tag 约定", f"{len(bad)} 处不符：{bad[:5]}")
    else:
        res.ok("tag 约定", f"全部满足 [v1, v1 · <域>]；共 {len(domains)} 个域")


def check_required(res: Results, v1: dict[str, dict[str, Any]]) -> None:
    try:
        from routes.api_v1 import REQUIRED_ENDPOINTS  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        res.fail("REQUIRED_ENDPOINTS", f"导入失败：{type(e).__name__}: {e}")
        return
    missing = [p for p in REQUIRED_ENDPOINTS if p not in v1]
    if missing:
        res.fail("REQUIRED_ENDPOINTS", f"缺 {len(missing)} 个前端依赖端点：{missing}")
    else:
        res.ok("REQUIRED_ENDPOINTS", f"{len(REQUIRED_ENDPOINTS)}/15 全部注册")

    # 前端 16 个 api 函数里还有一个未被 REQUIRED 覆盖的：/spc/limits 等属后续阶段，
    # 这里只校验 "线上必须存在" 的 15 个，避免过度约束。
    try:
        from routes.api_v1 import stats  # noqa: PLC0415

        info = stats()
        if info["n_endpoints"] == len(
            [1 for item in v1.values() for m in item if m in _HTTP_METHODS]
        ):
            res.ok("stats() 一致", f"stats.n_endpoints={info['n_endpoints']} 与 OpenAPI 一致")
        else:
            res.fail(
                "stats() 一致",
                f"stats.n_endpoints={info['n_endpoints']}，OpenAPI={sum(1 for i in v1.values() for m in i if m in _HTTP_METHODS)}",
            )
        if info["missing"]:
            res.fail("stats().missing", str(info["missing"]))
    except Exception as e:  # noqa: BLE001
        res.warn("stats()", f"不可用：{type(e).__name__}: {e}")


def check_route_order(res: Results, app: Any) -> None:
    """静态路由必须先于同形状的动态路由注册（FastAPI 按注册顺序匹配）。"""
    routes = _iter_routes(app)
    entries = []
    for idx, r in enumerate(routes):
        for m in sorted(r.methods or ()):
            if m in ("HEAD", "OPTIONS"):
                continue
            entries.append((idx, r.path, m))

    problems: list[str] = []
    # 同一路径同一方法注册两次 → 后者永不可达
    seen: dict[tuple[str, str], int] = {}
    for idx, path, m in entries:
        key = (path, m)
        if key in seen:
            problems.append(f"重复注册 {m} {path}（第 {seen[key]} 与第 {idx} 条）")
        else:
            seen[key] = idx

    dyn = [(i, p, m) for i, p, m in entries if "{" in p]
    stat = [(i, p, m) for i, p, m in entries if "{" not in p]
    for di, dp, dm in dyn:
        for si, sp, _sm in stat:
            if di < si and _shadowed_by(dp, sp):
                problems.append(f"{dm} {dp} 注册在第 {di} 位，早于静态 {sp}（第 {si} 位）→ 会吃掉它")

    if problems:
        res.fail("静态优先/无重复", f"{len(problems)} 处：{problems[:5]}")
    else:
        res.ok("静态优先/无重复", f"{len(entries)} 条路由按注册顺序均无遮挡")


def check_responses(res: Results, v1: dict[str, dict[str, Any]]) -> None:
    bad: list[str] = []
    for path, item in v1.items():
        for m, op in item.items():
            if m not in _HTTP_METHODS:
                continue
            codes = set((op.get("responses") or {}).keys())
            if not codes:
                bad.append(f"{m.upper()} {path} 无 responses")
            elif "200" not in codes:
                bad.append(f"{m.upper()} {path} 只有 {sorted(codes)}")
    if bad:
        res.fail("responses", f"{len(bad)} 个端点未声明 200：{bad[:5]}")
    else:
        res.ok("responses", "全部端点都声明了 200")


def check_health_consistency(res: Results) -> None:
    """``/health`` 里的 api_v1 自检必须与本脚本结论一致（防止两套口径）。"""
    try:
        from routes.api_v1 import stats  # noqa: PLC0415

        info = stats()
    except Exception as e:  # noqa: BLE001
        res.warn("health 口径", f"stats() 不可用：{e}")
        return
    # 模块数是**绊线**而不是指标：它只用来发现"某次改动把整个子路由漏挂了"。
    # 加域属于预期演进，改这个数字应与端点基线一起提交（见 tools/openapi_baseline.json）。
    if info["n_modules"] != 20:
        res.warn("模块数", f"stats.n_modules={info['n_modules']}，基线 20")
    else:
        res.ok("模块数", "20 个子路由模块")
    per = info.get("modules") or []
    zero = [m["name"] for m in per if not m.get("n")]
    if zero:
        res.fail("空模块", f"{zero} 注册了 0 条路由")
    else:
        res.ok("空模块", "无空壳模块")


def render(res: Results, verbose: list[str] | None = None) -> str:
    lines = []
    for i in res.items:
        mark = {PASS: "✓", WARN: "!", FAIL: "✗"}[i["status"]]
        lines.append(f"  {mark} {i['check']:<20s} {i['detail']}")
    if verbose:
        lines.append("")
        lines.append(f"[全部端点 {len(verbose)} 条]")
        lines.extend("  " + v for v in verbose)
    c = res.counts()
    lines.append("")
    lines.append(f"合计  PASS={c[PASS]}  WARN={c[WARN]}  FAIL={c[FAIL]}")
    return "\n".join(lines)


def write_baseline(spec: dict[str, Any]) -> int:
    """把当前实测值写回基线文件（显式动作，输出 diff 供 review）。"""
    v1 = {p: v for p, v in (spec.get("paths") or {}).items() if p.startswith(PREFIX)}
    total_ops, by_method = _count_ops(v1)
    payload = {"paths": len(v1), "ops": total_ops, "by_method": by_method}
    BASELINE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {BASELINE_FILE.relative_to(ROOT)}：{json.dumps(payload, ensure_ascii=False)}")
    print("请把该文件一并提交，让端点增减在 diff 里可见。")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="离线校验 v1 OpenAPI 契约")
    ap.add_argument("--json", default="", help="结果 JSON 输出路径")
    ap.add_argument("--verbose", action="store_true", help="列出全部端点")
    ap.add_argument(
        "--write-baseline",
        action="store_true",
        help="把当前端点数量写回 tools/openapi_baseline.json（端点增减后的显式动作）",
    )
    args = ap.parse_args(argv)

    try:
        import server  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] 无法导入 server：{type(e).__name__}: {e}")
        return 1

    app = server.app
    spec = app.openapi()
    if args.write_baseline:
        return write_baseline(spec)

    res = Results()
    baseline = load_baseline(res)

    v1 = check_paths(res, spec, baseline)
    check_summary(res, v1)
    check_operation_id(res, v1)
    check_path_params(res, v1)
    check_tags(res, v1)
    check_responses(res, v1)
    check_required(res, v1)
    check_health_consistency(res)
    check_route_order(res, app)

    verbose = None
    if args.verbose:
        verbose = sorted(f"{m.upper():<6s} {p}" for p, item in v1.items() for m in item if m in _HTTP_METHODS)

    print(render(res, verbose))
    payload = {
        "ok": not res.failed,
        "prefix": PREFIX,
        "n_paths": len(v1),
        "n_ops": sum(1 for item in v1.values() for m in item if m in _HTTP_METHODS),
        "counts": res.counts(),
        "items": res.items,
    }
    out = Path(args.json) if args.json else ROOT / "data" / "log" / "regression" / "openapi_assert.json"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入 {out}")
    except Exception as e:  # noqa: BLE001
        print(f"\n[WARN] 写盘失败：{e}")

    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
