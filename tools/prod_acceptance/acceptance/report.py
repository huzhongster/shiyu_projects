# -*- coding: utf-8 -*-
"""脱敏、汇总和 T04 测试报告生成。

输出：
* result.json / evidence.json / cases.csv
* report-fragments.md：可直接粘贴到 T04 第 6、7 章
* report-draft.md：按 T04 第 1–10 章组织的完整草稿（人工确认项保留占位）
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from .models import (
    BLOCKED,
    CATEGORY_LABELS,
    FAIL,
    NOT_DELIVERED,
    PASS,
    SEVERITY_LABELS,
    SEVERITY_PRIORITY,
    SKIP,
    VERDICT_LABELS,
    CaseResult,
    Check,
)

_SECRET_KEYS = {
    "password", "passwd", "pwd", "token", "access_token", "refresh_token",
    "secret", "authorization", "cookie", "set-cookie", "dsn", "connection_string",
    "api_key", "apikey", "credential", "credentials", "private_key", "privatekey",
    "device_key", "devicekey", "session_id", "sessionid", "session_token",
    "remember_token", "captcha", "captcha_code", "captcha_id", "otp", "otp_code",
    "reset_token", "x-jac-signature", "x-jac-nonce", "x-jac-body-sha256",
    "x_jac_signature", "x_jac_nonce", "x_jac_body_sha256",
}
_SECRET_KEYS_NORM = {k.lower().replace("_", "-") for k in _SECRET_KEYS}
_SECRET_SUBSTRINGS = (
    "password", "passwd", "secret", "token", "authorization", "cookie",
    "private-key", "privatekey", "captcha", "reset-token", "api-key", "apikey",
)
_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_COOKIE_RE = re.compile(r"(?i)(?:__Host-jac_(?:session|remember|pending)|sessionid|jsessionid)=([^;\s]+)")
_HEADER_SECRET_RE = re.compile(r"(?i)(x-jac-(?:signature|nonce|body-sha256))\s*[:=]\s*([^\s,;]+)")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_DSN_RE = re.compile(r"(?i)((?:postgres(?:ql)?|mysql|redis|mongodb)://[^:\s/]+:)([^@\s/]+)(@)")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")


def sanitize(value: Any, *, depth: int = 0) -> Any:
    """移除凭据并限制体积；用例也不应把完整业务响应放进 evidence。"""
    if depth > 6:
        return "[truncated]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for index, (key, val) in enumerate(value.items()):
            if index >= 60:
                out["__truncated__"] = "too many fields"
                break
            k = str(key)
            low = k.lower().replace("_", "-")
            if low in _SECRET_KEYS_NORM or any(word in low for word in _SECRET_SUBSTRINGS):
                out[k] = "***"
            else:
                out[k] = sanitize(val, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize(v, depth=depth + 1) for v in list(value)[:40]]
    if isinstance(value, str):
        text = _BEARER_RE.sub("Bearer ***", value)
        text = _COOKIE_RE.sub(lambda m: m.group(0).split("=", 1)[0] + "=***", text)
        text = _HEADER_SECRET_RE.sub(lambda m: f"{m.group(1)}: ***", text)
        text = _JWT_RE.sub("***JWT***", text)
        text = _DSN_RE.sub(lambda m: f"{m.group(1)}***{m.group(3)}", text)
        text = _SK_RE.sub("sk-***", text)
        return text[:500] + ("…" if len(text) > 500 else "")
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:300]


def summarize(cases: list[CaseResult]) -> dict[str, Any]:
    counts = {PASS: 0, FAIL: 0, BLOCKED: 0, SKIP: 0, NOT_DELIVERED: 0}
    for c in cases:
        counts[c.verdict] = counts.get(c.verdict, 0) + 1
    executed = counts[PASS] + counts[FAIL]
    by_category: dict[str, dict[str, int]] = {}
    for cat in ("functional", "performance", "security"):
        subset = [c for c in cases if c.spec.category == cat]
        sub_counts = {PASS: 0, FAIL: 0, BLOCKED: 0, SKIP: 0, NOT_DELIVERED: 0}
        for c in subset:
            sub_counts[c.verdict] = sub_counts.get(c.verdict, 0) + 1
        by_category[cat] = {
            "total": len(subset),
            "passed": sub_counts[PASS],
            "failed": sub_counts[FAIL],
            "blocked": sub_counts[BLOCKED],
            "skipped": sub_counts[SKIP],
            "notDelivered": sub_counts[NOT_DELIVERED],
            "executed": sub_counts[PASS] + sub_counts[FAIL],
        }
    return {
        "total": len(cases),
        "passed": counts[PASS],
        "failed": counts[FAIL],
        "blocked": counts[BLOCKED],
        "skipped": counts[SKIP],
        "notDelivered": counts[NOT_DELIVERED],
        "executed": executed,
        "passRate": round(100.0 * counts[PASS] / executed, 1) if executed else None,
        "verdictCounts": counts,
        "byCategory": by_category,
    }


def _cell(value: Any) -> str:
    if value is None:
        return "-"
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join(["---"] * len(headers)) + "|",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_cell(x) for x in row) + " |")
    return "\n".join(lines)


def _category_cases(cases: list[CaseResult], category: str) -> list[CaseResult]:
    return [c for c in cases if c.spec.category == category]


def _category_stats(cases: list[CaseResult]) -> dict[str, Any]:
    counts = {PASS: 0, FAIL: 0, BLOCKED: 0, SKIP: 0, NOT_DELIVERED: 0}
    for c in cases:
        counts[c.verdict] = counts.get(c.verdict, 0) + 1
    executed = counts[PASS] + counts[FAIL]
    return {
        "total": len(cases), "passed": counts[PASS], "failed": counts[FAIL],
        "blocked": counts[BLOCKED], "skipped": counts[SKIP],
        "notDelivered": counts[NOT_DELIVERED], "executed": executed,
        "passRate": round(100.0 * counts[PASS] / executed, 1) if executed else None,
        "counts": counts,
    }


def _candidate_defects(cases: list[CaseResult], *, category: str | None = None) -> list[dict[str, Any]]:
    defects: list[dict[str, Any]] = []
    for c in cases:
        if category is not None and c.spec.category != category:
            continue
        failed = [ch for ch in c.checks if ch.status == FAIL]
        if c.verdict != FAIL and not failed:
            continue
        if not failed:
            failed = [Check(
                "用例执行失败", FAIL, expected="正常执行",
                actual=c.error or "未记录失败明细", severity=c.severity or 3,
                category="functional",
            )]
        for idx, ch in enumerate(failed, 1):
            if len(failed) == 1 and c.defect_id:
                did = c.defect_id
            elif idx == 1 and c.defect_id:
                did = c.defect_id
            else:
                did = f"CAND-{c.spec.id}-{idx}"
            sev = int(ch.severity or c.severity or 3)
            if c.spec.category == "performance":
                dtype = "性能问题"
            elif c.spec.category == "security" or ch.category == "security":
                dtype = "安全控制/配置问题"
            elif ch.category in ("data", "calculation"):
                dtype = "数据一致性/计算问题"
            else:
                dtype = "功能逻辑问题"
            defects.append({
                "id": did,
                "severity": sev,
                "severityLabel": SEVERITY_LABELS.get(sev, str(sev)),
                "priority": SEVERITY_PRIORITY.get(sev, "中"),
                "type": dtype,
                "module": c.spec.module,
                "caseId": c.spec.id,
                "caseName": c.spec.name,
                "checkName": ch.name,
                "description": f"{ch.name}：预期 {ch.expected or '-'}；实际 {ch.actual or '-'}",
                "reproduction": f"执行用例 {c.spec.id}（{c.spec.name}）",
                "suggestion": "待分析确认",
                "status": "未修复（候选）",
                "stage": CATEGORY_LABELS.get(c.spec.category, c.spec.category),
            })
    return defects


def _env_rows(metadata: dict[str, Any]) -> list[list[Any]]:
    target = metadata.get("target") or {}
    db = metadata.get("gaussdb") or {}
    build = (metadata.get("app") or {}).get("build")
    if isinstance(build, dict):
        build_text = ", ".join(f"{k}={v}" for k, v in build.items())
    else:
        build_text = build
    db_text = "GaussDB" if db.get("isGaussDB") else "GaussDB（本轮未完成身份验证）"
    report = metadata.get("report") or {}
    env_cfg = report.get("environment") if isinstance(report.get("environment"), dict) else {}
    return [
        ["执行轮次", metadata.get("runId")],
        ["目标别名", target.get("targetName")],
        ["目标类型", target.get("targetKind")],
        ["应用环境标识", target.get("expectedAppEnv")],
        ["应用服务器", env_cfg.get("appServer") or target.get("targetName")],
        ["数据库服务器", env_cfg.get("databaseServer") or f"{db_text} / {db.get('database') or '-'}"],
        ["应用版本", (metadata.get("app") or {}).get("version") or report.get("systemVersion")],
        ["构建标识", build_text],
        ["数据库", db_text],
        ["GaussDB 版本", db.get("serverVersion")],
        ["数据库 / schema", f"{db.get('database') or '-'} / {db.get('archiveSchema') or '-'}"],
        ["客户端环境", env_cfg.get("clientSoftware") or env_cfg.get("clientHardware") or "见配置"],
        ["网络带宽", env_cfg.get("network") or "见配置"],
        ["执行档位", metadata.get("profile")],
        ["认证模式", f"{target.get('authMode') or '-'}（{target.get('authNote') or '未记录限制说明'}）"],
        ["开始时间", metadata.get("startedAt")],
        ["结束时间", metadata.get("finishedAt")],
        ["数据库核对限制", db.get("bindingNote")],
    ]


def _telemetry_metrics(metadata: dict[str, Any], case_id: str, concurrency: Any) -> dict[str, Any]:
    tele = metadata.get("telemetry")
    if not isinstance(tele, dict):
        return {}
    result: dict[str, Any] = {}
    for key in ("cpuAvgPct", "cpuMaxPct", "memAvgPct", "memMaxPct", "rssAvgMb", "rssMaxMb"):
        if isinstance(tele.get(key), (int, float)):
            result[key] = tele[key]
    cases = tele.get("cases")
    if isinstance(cases, dict):
        cdata = cases.get(case_id)
        if isinstance(cdata, dict):
            for key in ("cpuAvgPct", "cpuMaxPct", "memAvgPct", "memMaxPct", "rssAvgMb", "rssMaxMb"):
                if isinstance(cdata.get(key), (int, float)):
                    result[key] = cdata[key]
            lv = cdata.get("levels")
            if isinstance(lv, dict):
                ldata = lv.get(str(concurrency))
                if isinstance(ldata, dict):
                    for key in ("cpuAvgPct", "cpuMaxPct", "memAvgPct", "memMaxPct", "rssAvgMb", "rssMaxMb"):
                        if isinstance(ldata.get(key), (int, float)):
                            result[key] = ldata[key]
    return result


def _external_findings(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    raw = metadata.get("externalFindings")
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        items = raw.get("findings") or raw.get("vulnerabilities") or raw.get("items") or []
    else:
        items = []
    out: list[dict[str, Any]] = []
    if isinstance(items, list):
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            out.append({
                "id": item.get("id") or item.get("vulnId") or f"EXT-{idx + 1}",
                "type": item.get("type") or item.get("category") or "未分类",
                "level": item.get("level") or item.get("severity") or "未定级",
                "status": item.get("status") or "未知",
                "fix": item.get("fix") or item.get("remediation") or item.get("measure") or "待补充",
            })
    return out


def _severity_counts(defects: list[dict[str, Any]]) -> dict[int, int]:
    counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    for d in defects:
        sev = int(d.get("severity") or 3)
        counts[sev] = counts.get(sev, 0) + 1
    return counts


def _section6(metadata: dict[str, Any], cases: list[CaseResult]) -> list[str]:
    lines: list[str] = []
    func_cases = _category_cases(cases, "functional")
    perf_cases = _category_cases(cases, "performance")
    sec_cases = _category_cases(cases, "security")
    report = metadata.get("report") or {}
    thresholds = report.get("thresholds") if isinstance(report.get("thresholds"), dict) else {}
    func_stats = _category_stats(func_cases)
    func_defects = _candidate_defects(func_cases)

    lines += ["### 6.1 功能测试", "", "#### 6.1.1 用例执行", ""]
    rows = [
        [c.spec.module, c.spec.l1, c.spec.l2, c.spec.point, c.spec.id, c.spec.name,
         VERDICT_LABELS.get(c.verdict, c.verdict), c.defect_id or "-"]
        for c in func_cases
    ]
    lines.append(_md_table(
        ["应用系统模块", "功能（L1）", "功能（L2）", "功能点", "用例 ID", "用例名称", "执行结果", "缺陷关联"],
        rows,
    ))
    if not func_cases:
        lines += ["", "本轮未选择功能类用例。"]
    lines += ["", "#### 6.1.2 缺陷统计", ""]
    if func_defects:
        lines.append(_md_table(
            ["缺陷 ID", "等级", "模块", "描述", "复现步骤", "处理建议", "修复状态"],
            [
                [d["id"], d["severityLabel"], d["module"], d["description"],
                 d["reproduction"], d["suggestion"], d["status"]]
                for d in func_defects
            ],
        ))
        lines += ["", "> 上表为自动生成的候选缺陷，未登记正式缺陷编号；等级和建议需人工确认。"]
    else:
        lines.append("本轮未产生失败项。")
    lines += ["", "#### 6.1.3 执行统计", ""]
    pass_rate = f"{func_stats['passRate']}%" if func_stats["passRate"] is not None else "不适用"
    lines.append(_md_table(
        ["指标", "数据", "说明"],
        [
            ["总测试用例数", func_stats["total"], "功能类用例"],
            ["执行用例数", func_stats["executed"], "通过 + 失败"],
            ["通过用例数", func_stats["passed"], ""],
            ["失败用例数", func_stats["failed"], ""],
            ["阻塞用例数", func_stats["blocked"], "环境、权限或依赖不具备，不计为通过"],
            ["不适用用例数", func_stats["skipped"], "当前业务/接口不适用，不计为通过"],
            ["未交付用例数", func_stats["notDelivered"], "已知未交付能力不计为通过"],
            ["执行通过率", pass_rate, "通过 /（通过 + 失败）"],
        ],
    ))
    lines.append("")

    lines += ["### 6.2 性能测试", "", "#### 6.2.1 用例执行", "", "1）性能用例执行结果", ""]
    perf_rows: list[list[Any]] = []
    for c in perf_cases:
        perf = c.metrics.get("performance") or {}
        levels = perf.get("levels") or []
        for lv in levels:
            base = [c.spec.id, perf.get("name") or c.spec.name,
                    perf.get("dataset") or report.get("dataset") or "生产只读数据", lv.get("concurrency")]
            verdict = "通过" if lv.get("ok") else "未通过"
            avg_target = lv.get("avgTargetMs")
            p95_target = lv.get("p95TargetMs")
            tps_target = lv.get("tpsTarget")
            avg_ok = (lv.get("avgMs") is not None and (avg_target is None or lv.get("avgMs") <= avg_target)
                      and not lv.get("aborted"))
            p95_ok = (lv.get("p95Ms") is not None and (p95_target is None or lv.get("p95Ms") <= p95_target)
                      and not lv.get("aborted"))
            err_val = lv.get("errorRate")
            err_ok = err_val is not None and err_val <= lv.get("maxErrorRate", 1)
            tps_ok = lv.get("tps") is not None and (tps_target is None or lv.get("tps") >= tps_target) and not lv.get("aborted")
            perf_rows.append(base + [
                "平均响应时间", f"≤{avg_target} ms" if avg_target is not None else "未设",
                f"{lv.get('avgMs')} ms", "通过" if avg_ok else "未通过",
            ])
            perf_rows.append(base + [
                "P95 响应时间", f"≤{p95_target} ms" if p95_target is not None else "未设",
                f"{lv.get('p95Ms')} ms", "通过" if p95_ok else "未通过",
            ])
            perf_rows.append(base + [
                "吞吐量", f"≥{tps_target} TPS" if tps_target is not None else "未设",
                f"{lv.get('tps')} TPS", "通过" if tps_ok else "未通过",
            ])
            perf_rows.append(base + [
                "错误率", f"≤{lv.get('maxErrorRate')}", f"{err_val}",
                "通过" if err_ok else "未通过",
            ])
            tele = _telemetry_metrics(metadata, c.spec.id, lv.get("concurrency"))
            cpu_target = thresholds.get("cpuMaxPct", 80)
            mem_target = thresholds.get("memMaxPct", 90)
            cpu_val = tele.get("cpuAvgPct")
            mem_val = tele.get("memAvgPct")
            perf_rows.append(base + [
                "CPU 使用率", f"≤{cpu_target}%",
                f"{cpu_val}%" if cpu_val is not None else "未采集",
                "通过" if cpu_val is not None and cpu_val <= float(cpu_target) else ("未采集" if cpu_val is None else "未通过"),
            ])
            perf_rows.append(base + [
                "内存占用率", f"≤{mem_target}%",
                f"{mem_val}%" if mem_val is not None else "未采集",
                "通过" if mem_val is not None and mem_val <= float(mem_target) else ("未采集" if mem_val is None else "未通过"),
            ])
    lines.append(_md_table(
        ["用例ID", "用例名称", "数据量", "并发用户", "指标", "目标值", "实际值", "结论"],
        perf_rows,
    ))
    if not perf_cases:
        lines += ["", "本轮未执行性能测试，性能指标未采集。"]
    lines += ["", "2）说明：", "",
              "> CPU、内存来自可选外部 telemetry 采集文件；未提供时标注“未采集”，不得以响应时间推算。"
              "使用 Token 的只读请求可能包含认证会话 last_seen_at 更新开销。", ""]

    perf_defects = _candidate_defects(perf_cases)
    lines += ["#### 6.2.2 缺陷统计", ""]
    if perf_defects:
        lines.append(_md_table(
            ["缺陷编号", "缺陷描述", "关联用例", "原因分析", "处理建议", "处理状态"],
            [
                [d["id"], f"{d['checkName']}：{d['description']}", d["caseId"],
                 "待分析确认", d["suggestion"], d["status"]]
                for d in perf_defects
            ],
        ))
    else:
        lines.append("本轮未产生性能失败项。")
    lines += ["", "#### 6.2.3 执行统计", ""]
    perf_stats = _category_stats(perf_cases)
    levels_all: list[dict[str, Any]] = []
    for c in perf_cases:
        levels_all.extend((c.metrics.get("performance") or {}).get("levels") or [])
    if levels_all:
        max_tps = max((lv.get("tps") or 0) for lv in levels_all)
        weighted = [(lv.get("avgMs"), lv.get("completed") or 0) for lv in levels_all if lv.get("avgMs") is not None]
        total_completed = sum(w for _, w in weighted)
        avg_ms = round(sum(a * w for a, w in weighted) / total_completed, 1) if total_completed else None
    else:
        max_tps, avg_ms = None, None
    tele_global = _telemetry_metrics(metadata, "", 0)
    cpu_avg = tele_global.get("cpuAvgPct")
    key_defects = sum(1 for d in perf_defects if d["severity"] <= 2)
    if not perf_cases:
        perf_conclusion = "未执行"
    elif perf_stats["failed"] or perf_stats["blocked"]:
        perf_conclusion = "未通过/证据不完整"
    else:
        perf_conclusion = "通过（仅限已测只读接口与请求量）"
    lines.append(_md_table(
        ["统计项", "数值", "单位", "说明"],
        [
            ["测试用例总数", perf_stats["total"], "个", "性能类用例"],
            ["执行用例数", perf_stats["executed"], "个", "通过 + 失败"],
            ["通过用例数", perf_stats["passed"], "个", ""],
            ["失败用例数", perf_stats["failed"], "个", ""],
            ["系统吞吐量", max_tps if max_tps is not None else "未采集", "TPS", "取各并发档位最大值" if max_tps is not None else "未执行或未形成数据"],
            ["平均响应时间", avg_ms if avg_ms is not None else "未采集", "ms", "按完成请求数加权平均"],
            ["服务器 CPU 平均使用率", cpu_avg if cpu_avg is not None else "未采集", "%", "来自 telemetry 采集；否则不编造"],
            ["关键缺陷数量", key_defects, "个", "等级为 1-致命/2-严重 的性能候选缺陷"],
            ["综合结论", perf_conclusion, "-", "仅代表本轮已测范围"],
        ],
    ))
    lines.append("")

    # 6.3 security
    lines += ["### 6.3 安全性测试", ""]
    sec_rows: list[list[Any]] = []
    for c in sec_cases:
        for ch in c.checks:
            if ch.category in ("not_delivered", "observation") or ch.status in (PASS, FAIL, NOT_DELIVERED):
                if ch.category not in ("security", "not_delivered", "observation") and ch.status not in (PASS, FAIL):
                    continue
                if ch.status == PASS:
                    result_text = "通过"
                elif ch.status == FAIL:
                    result_text = "未通过"
                elif ch.status == NOT_DELIVERED:
                    result_text = "未交付"
                else:
                    result_text = "观察"
                if ch.actual:
                    result_text += f"（{ch.actual}）"
                sec_rows.append([
                    f"{c.spec.id} · {ch.name}",
                    ch.standard or c.spec.standard_requirement or ch.expected or "接口安全基线",
                    result_text,
                ])
        if not c.checks:
            sec_rows.append([f"{c.spec.id} · {c.spec.name}", c.spec.standard_requirement or "接口安全基线",
                             VERDICT_LABELS.get(c.verdict, c.verdict) + (f"（{c.error}）" if c.error else "")])
    lines.append(_md_table(["测试项", "标准要求", "测试结果"], sec_rows))
    if not sec_cases:
        lines += ["", "本轮未选择安全性测试用例。"]
    lines += ["", "> 仅覆盖接口级非破坏性检查，不等同于漏洞扫描或渗透测试；认证适配暂缓期间相关用例按阻塞/失败如实统计。", ""]

    # 6.4 defects and vulnerabilities
    lines += ["### 6.4 缺陷与漏洞分析", "", "#### 6.4.1 缺陷统计", ""]
    all_defects = _candidate_defects(cases)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for d in all_defects:
        grouped.setdefault(d["type"], []).append(d)
    total_defects = len(all_defects)
    if grouped:
        stat_rows = []
        for dtype, items in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            pct = f"{round(100.0 * len(items) / total_defects, 1)}%" if total_defects else "0%"
            priority = "高" if any(d["severity"] <= 2 for d in items) else ("中" if any(d["severity"] == 3 for d in items) else "低")
            stat_rows.append([dtype, len(items), pct, priority, "未修复（候选）"])
    else:
        stat_rows = [["-", 0, "0%", "-", "-"]]
    lines.append(_md_table(["缺陷类型", "数量", "占比", "优先级", "修复状态"], stat_rows))
    lines += ["", "#### 6.4.2 安全漏洞情况", ""]
    ext = _external_findings(metadata)
    if ext:
        lines.append(_md_table(
            ["漏洞 ID", "类型", "等级", "修复措施"],
            [[x["id"], x["type"], x["level"], f"{x['status']}；{x['fix']}"] for x in ext],
        ))
    else:
        lines.append(_md_table(["漏洞 ID", "类型", "等级", "修复措施"], []))
        lines += ["",
                  "本轮独立接口验收未执行漏洞扫描或渗透测试；安全漏洞情况以 C02 4.1/4.3/4.4/4.6/4.7 报告或外部扫描工具结果为准。"]
    note = metadata.get("externalFindingsNote") or ""
    if note:
        lines += ["", f"> 外部安全证据读取提示：{note}"]
    lines.append("")

    # 6.5 problem analysis
    lines += ["### 6.5 问题分析", "", "#### 6.5.1 问题情况综述", ""]
    lines.append(
        f"本轮自动生成候选缺陷 {total_defects} 个；自动流程不登记正式缺陷、不执行修复闭环，"
        "正式缺陷数量、闭环状态和解决率需测试负责人依据缺陷管理系统补充确认。"
    )
    lines += ["", "#### 6.5.2 按测试阶段统计分析", ""]
    for cat in ("functional", "performance", "security"):
        subset = [d for d in all_defects if d["stage"] == CATEGORY_LABELS.get(cat, cat)]
        lines.append(f"- {CATEGORY_LABELS.get(cat, cat)}：候选缺陷 {len(subset)} 个，关联用例 {len(_category_cases(cases, cat))} 个。")
    sev_counts = _severity_counts(all_defects)
    lines += ["", "#### 6.5.3 按问题严重等级统计分析", ""]
    lines.append(_md_table(
        ["缺陷等级", "数量"],
        [[SEVERITY_LABELS[s], sev_counts.get(s, 0)] for s in (1, 2, 3, 4, 5)],
    ))
    lines += ["", "#### 6.5.4 按问题优先级统计分析", ""]
    prio_counts = {"高": 0, "中": 0, "低": 0}
    for d in all_defects:
        prio_counts[d["priority"]] = prio_counts.get(d["priority"], 0) + 1
    lines.append(_md_table(["优先级", "数量"], [[k, prio_counts[k]] for k in ("高", "中", "低")]))
    lines.append("")
    return lines


def _section7(metadata: dict[str, Any], cases: list[CaseResult], summary: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    lines += ["## 7. 测试结论", "", "### 7.1 测试结果综述", ""]
    lines.append(
        f"本轮共编排 {summary['total']} 个用例，实际执行 {summary['executed']} 个，"
        f"通过 {summary['passed']} 个、失败 {summary['failed']} 个；另有阻塞 {summary['blocked']} 个、"
        f"不适用 {summary['skipped']} 个、未交付 {summary['notDelivered']} 个。"
    )
    lines.append("")
    failed = [c for c in cases if c.verdict == FAIL]
    if summary["failed"]:
        mods = sorted({c.spec.module for c in failed})
        lines.append(
            f"在已执行范围内存在失败项，涉及：{'、'.join(mods)}。当前结果不满足全部通过条件，"
            "需确认失败项是否形成正式缺陷并完成修复复测。"
        )
    elif summary["executed"]:
        if summary["blocked"] or summary["notDelivered"]:
            lines.append(
                "已执行用例未发现失败项，但阻塞和未交付项不计为通过、未形成验证证据，"
                "不能据此推断系统整体质量结论。"
            )
        elif summary["skipped"]:
            lines.append("已执行用例未发现失败项，另有不适用项按规则单列；结论仅限已执行覆盖范围。")
        else:
            lines.append("已执行用例未发现失败项，结论仅限本轮已执行用例覆盖的范围。")
    else:
        lines.append("本轮没有形成有效执行结果，不能判定通过。")
    lines.append("")

    func_cases = _category_cases(cases, "functional")
    func_stats = _category_stats(func_cases)
    func_defects = _candidate_defects(func_cases)
    lines += ["### 7.2 功能测试结论", ""]
    if func_cases:
        sev_counts = _severity_counts(func_defects)
        lines.append(
            f"功能类用例 {func_stats['total']} 个，执行 {func_stats['executed']} 个，"
            f"通过 {func_stats['passed']} 个、失败 {func_stats['failed']} 个；"
            f"阻塞 {func_stats['blocked']} 个、不适用 {func_stats['skipped']} 个、未交付 {func_stats['notDelivered']} 个。"
        )
        lines.append(
            f"自动生成的候选缺陷按等级统计：致命 {sev_counts[1]} 个、严重 {sev_counts[2]} 个、"
            f"一般 {sev_counts[3]} 个、轻微 {sev_counts[4]} 个、建议 {sev_counts[5]} 个；"
            "候选缺陷尚未登记正式缺陷编号，闭环状态需人工确认。"
        )
        if func_stats["failed"]:
            lines.append("失败模块：" + "、".join(sorted({c.spec.module for c in func_cases if c.verdict == FAIL})) + "。")
        if func_stats["blocked"] or func_stats["notDelivered"]:
            lines.append("仍存在阻塞或未交付功能项，功能结论仅覆盖已执行子集。")
    else:
        lines.append("本轮未执行功能类用例，不能给出功能结论。")
    lines.append("")

    perf_cases = _category_cases(cases, "performance")
    lines += ["### 7.3 性能测试结论", ""]
    if perf_cases:
        for c in perf_cases:
            perf = c.metrics.get("performance") or {}
            if c.verdict == FAIL:
                lines.append(f"{c.spec.id} 未达到设定阈值，详见 6.2.2。")
            for lv in perf.get("levels") or []:
                lines.append(
                    f"- {lv.get('concurrency')} 并发：平均 {lv.get('avgMs')} ms，"
                    f"P95 {lv.get('p95Ms')} ms，吞吐 {lv.get('tps')} TPS，错误率 {lv.get('errorRate')}。"
                )
        tele = metadata.get("telemetry")
        if not isinstance(tele, dict):
            lines.append("CPU、内存未提供外部采集数据；本结论只适用于所列只读接口和请求量。")
        else:
            lines.append("CPU、内存数据来自外部 telemetry 文件；本结论只适用于本轮所列只读接口和请求量。")
    else:
        lines.append("本轮未执行性能测试，不能给出性能结论。")
    lines.append("")

    sec_cases = _category_cases(cases, "security")
    sec_stats = _category_stats(sec_cases)
    lines += ["### 7.4 安全性测试结论", ""]
    if sec_cases:
        lines.append(
            f"安全性类用例 {sec_stats['total']} 个，执行 {sec_stats['executed']} 个，"
            f"通过 {sec_stats['passed']} 个、失败 {sec_stats['failed']} 个；"
            f"阻塞 {sec_stats['blocked']} 个、不适用 {sec_stats['skipped']} 个。"
        )
        ext = _external_findings(metadata)
        if ext:
            lines.append(f"外部安全证据列出的漏洞/发现共 {len(ext)} 项，详见 6.4.2。")
        else:
            lines.append("本轮未读取到外部漏洞扫描/渗透测试证据；结论不包含漏洞扫描和渗透测试结果。")
        lines.append("接口级检查不能据此声明系统无安全漏洞；认证适配暂缓期间相关检查按阻塞/失败如实记录。")
    else:
        lines.append("本轮未执行安全性用例，不能给出安全性结论。")
    lines.append("")

    blocked = [c for c in cases if c.verdict == BLOCKED]
    if blocked:
        lines += ["### 未形成结论的项", ""]
        for c in blocked:
            reason = c.error or "; ".join(x for x in c.notes if x) or "原因未记录"
            lines.append(f"- **{c.spec.id} {c.spec.name}**：阻塞，{reason}")
        lines.append("")
    not_delivered = [c for c in cases if c.verdict == NOT_DELIVERED]
    if not_delivered:
        lines += ["### 未交付项", ""]
        for c in not_delivered:
            lines.append(f"- **{c.spec.id} {c.spec.name}**：{c.error or '接口返回未实现'}（未交付项不计为通过）")
        lines.append("")
    skipped = [c for c in cases if c.verdict == SKIP]
    if skipped:
        lines += ["### 不适用项", ""]
        for c in skipped:
            lines.append(f"- **{c.spec.id} {c.spec.name}**：{'; '.join(c.notes) or '不适用'}")
        lines.append("")
    return lines


def _markdown(metadata: dict[str, Any], cases: list[CaseResult], summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 测试报告可填片段（T04 §6–§7）")
    lines.append("")
    lines.append(
        "> 本文件由独立验收工具生成，只覆盖已执行用例和实测值。"
        "缺陷等级为系统建议，缺陷编号为临时编号；正式提交前需人工复核。"
    )
    lines.append("")
    lines.append("## 测试环境与执行记录")
    lines.append("")
    lines.append(_md_table(["项目", "内容"], _env_rows(metadata)))
    lines.append("")
    lines += _section6(metadata, cases)
    lines += _section7(metadata, cases, summary)
    lines += ["## 填写说明", ""]
    lines.append(
        "1. 第 6.1.2/6.2.2 节为候选缺陷，正式缺陷编号、等级、闭环状态需人工确认。\n"
        "2. 第 7 章只给出可复核的事实陈述；建议、风险判断和最终质量结论由测试负责人补充。\n"
        "3. 阻塞、不适用、未交付项不得改写为通过，也不得从统计中删除；未交付项不计为通过。\n"
        "4. 只读档位未执行业务写入；使用 Token 的读请求可能由服务端更新会话 last_seen_at。\n"
        "5. 当前验收工具认证模式为预签发 Bearer Token 兼容模式，Cookie + 设备签名登录适配暂缓；"
        "认证不兼容导致的 401/阻塞按实际结果记录，不伪造通过。\n"
    )
    return "\n".join(lines)


def _draft_markdown(metadata: dict[str, Any], cases: list[CaseResult], summary: dict[str, Any]) -> str:
    report = metadata.get("report") or {}
    system_name = report.get("systemName") or "江淮车门拧紧工艺质量分析 Agent"
    system_version = report.get("systemVersion") or (metadata.get("app") or {}).get("version") or "v1.0.0"
    doc_no = report.get("documentNo") or "JAC-AC-T04-TR-001"
    plan_doc = report.get("planDoc") or "docs/准入测试/T04_测试计划.md"
    lines: list[str] = [f"# {system_name} 测试报告（草稿）", ""]
    lines.append("## 文控信息")
    lines.append("")
    lines.append(_md_table(["项目", "内容"], [
        ["文件名称", f"{system_name} 测试报告"],
        ["版本", str(report.get("documentVersion") or "V0.1（草稿）")],
        ["文件编码", doc_no],
        ["关联模板", "12.2.3.2_T04 测试报告模板"],
        ["关联测试计划", plan_doc],
        ["被测系统版本", system_version],
        ["拟制人 / 审核人 / 批准人", "______ / ______ / ______"],
    ]))
    lines += ["", "## 1. 引言", "", "### 1.1 目的", ""]
    lines.append("本报告依据《12.2.3.2_T04 测试报告模板》和项目测试计划，记录本轮测试范围、执行结果、缺陷与结论，供 IT 产品准入评审使用。")
    lines += ["", "### 1.2 系统概述", ""]
    lines.append(f"被测系统为{system_name}，版本 {system_version}；当前业务口径为车门拧紧工艺质量分析（含设备预测性维护），"
                 "历史涂装/Paint* 命名仅作为历史部署与数据基线保留。")
    lines += ["", "### 1.3 测试目标", ""]
    lines.append("验证核心功能、业务流程、数据口径、性能基线与安全控制满足需求规格和准入检查要求；具体量化指标见测试计划与 C02 检查表。")
    lines += ["", "### 1.4 术语", ""]
    lines.append(_md_table(["名称", "定义"], [
        ["T04", "12.2.3.2_T04 测试报告模板"],
        ["C02", "12.2.3.1_C02 IT产品准入检查表"],
        ["prod_acceptance", "独立生产/GaussDB 接口验收工具"],
        ["候选缺陷", "由自动断言生成的临时缺陷记录，需人工确认后登记正式缺陷编号"],
    ]))
    lines += ["", "### 1.5 缺陷等级", ""]
    lines.append(_md_table(["缺陷等级", "描述"], [
        ["1-致命", "系统崩溃、数据丢失、严重越权或核心流程完全不可用"],
        ["2-严重", "核心功能不可用、关键数据错误或主要流程阻断"],
        ["3-一般", "非核心功能异常、存在可绕过问题或体验明显受影响"],
        ["4-轻微", "局部显示、文案或低影响问题"],
        ["5-建议", "优化建议，不影响功能使用"],
    ]))
    lines += ["", "### 1.6 参考文档", ""]
    refs = report.get("references") or [
        "12.2.3.2_T04 测试报告模板 V1.10",
        "12.2.3.1_C02 IT产品准入检查表 V1.10",
        "docs/准入测试/T04_测试计划.md",
        "docs/准入测试/测试计划.md 及 14 份 C02 专项报告",
    ]
    for idx, ref in enumerate(refs, 1):
        if isinstance(ref, dict):
            lines.append(f"{idx}. {ref.get('title') or ref.get('name') or ''}（{ref.get('code') or ''}）")
        else:
            lines.append(f"{idx}. {ref}")

    lines += ["", "## 2. 测试环境", ""]
    lines.append(_md_table(["类别", "项目", "配置"], [
        ["服务器", "应用服务器", _env_lookup(metadata, "appServer") or "见测试计划/执行元数据"],
        ["服务器", "数据库服务器", _env_lookup(metadata, "databaseServer") or "GaussDB（见执行元数据）"],
        ["客户端", "客户端硬件", _env_lookup(metadata, "clientHardware") or "见测试计划"],
        ["客户端", "客户端软件", _env_lookup(metadata, "clientSoftware") or "Chrome/Edge 最新版本"],
        ["网络", "网络带宽", _env_lookup(metadata, "network") or "见现场环境说明"],
    ]))
    lines += ["", "执行环境与时间记录：", "", _md_table(["项目", "内容"], _env_rows(metadata))]

    lines += ["", "## 3. 测试方案", ""]
    lines.append(report.get("strategy") or
                 "采用单元/集成测试、接口黑盒验收、GaussDB 只读核对、预生产写入链路与专项性能/安全测试相结合的方式；"
                 "按功能、性能、安全三类归集结果，阻塞/不适用/未交付项单独统计，不自动推断整体结论。")
    lines += ["", "## 4. 测试内容", "", "### 4.1 功能测试", ""]
    func_cases = _category_cases(cases, "functional")
    func_rows = [
        [c.spec.module, c.spec.l1, c.spec.l2, c.spec.point, c.spec.test_content]
        for c in func_cases
    ]
    if not func_rows and isinstance(report.get("functionalScope"), list):
        for item in report["functionalScope"]:
            if isinstance(item, dict):
                func_rows.append([item.get("module"), item.get("l1"), item.get("l2"), item.get("point"), item.get("testContent")])
    lines.append(_md_table(["应用系统模块", "功能（L1）", "功能（L2）", "功能点", "测试内容"], func_rows))
    lines += ["", "### 4.2 性能测试", "", "#### 4.2.1 监控指标", ""]
    lines.append(_md_table(["序号", "指标", "备注"], [
        [1, "平均响应时间", "区分只读接口与关键页面"],
        [2, "P95/P99 响应时间", "按并发档位统计"],
        [3, "吞吐量", "TPS"],
        [4, "错误率", "HTTP 错误/业务失败占比"],
        [5, "CPU 使用率", "需外部 telemetry 或运维监控提供"],
        [6, "内存占用率", "需外部 telemetry 或运维监控提供"],
    ]))
    lines += ["", "#### 4.2.2 测试场景", ""]
    scenarios = report.get("performanceScenarios") or [
        {"name": "只读接口基准", "desc": "单用户与低并发读取核心接口，记录响应时间与吞吐量"},
        {"name": "并发梯度", "desc": "按批准档位逐级增压，观察 P95、错误率与资源使用率"},
        {"name": "稳定性/恢复", "desc": "长稳运行与故障恢复验证（以专项报告 3.3 为准）"},
    ]
    lines.append(_md_table(["序号", "场景"], [[i + 1, s.get("name", "") + "：" + s.get("desc", "")] for i, s in enumerate(scenarios)]))
    lines += ["", "### 4.3 安全性测试", "", "#### 4.3.1 测试范围", ""]
    sec_scope = report.get("securityScope") or [
        {"item": "会话与认证", "desc": "Cookie 属性、设备签名、防重放、验证码、闲置/绝对超时"},
        {"item": "访问控制", "desc": "角色权限矩阵、越权与结论脱敏"},
        {"item": "输入安全", "desc": "SQL/脚本注入、路径穿越、错误信息泄漏"},
        {"item": "文件上传", "desc": "文件头、白名单、类型/大小限制与只读访问"},
        {"item": "资源控制", "desc": "会话并发、请求并发、频率、请求体与上传配额"},
        {"item": "日志与审计", "desc": "日志脱敏、防篡改哈希链、独立审计权限"},
        {"item": "传输与配置", "desc": "TLS、HSTS、安全响应头、CORS、配置基线"},
        {"item": "漏洞扫描/渗透", "desc": "引用 C02 4.1/4.3/4.4/4.6/4.7 外部证据"},
    ]
    lines.append(_md_table(["测试项", "说明"], [[x.get("item"), x.get("desc")] for x in sec_scope]))

    lines += ["", "## 5. 测试方法", "", "### 5.1 功能测试", ""]
    lines.append(_md_table(["测试类型", "方法", "说明", "工具"], [
        ["接口功能测试", "黑盒接口断言", "校验响应包络、数据口径与分页/错误语义", "prod_acceptance/run.py"],
        ["数据库核对", "只读 SQL 与样本不变量", "核对关键表结构、状态范围与计算口径", "GaussDB 只读连接"],
        ["业务流程测试", "正常+异常路径", "核心流程与边界条件", "pytest / tools/business_flow_test.py"],
        ["回归测试", "自动化回归", "非慢速与慢速集成测试", "pytest"],
    ]))
    lines += ["", "### 5.2 性能测试", ""]
    lines.append(_md_table(["测试类型", "方法", "工具", "指标"], [
        ["基准测试", "只读接口串行/低并发计时", "prod_acceptance / benchmark_response_time.py", "平均/P95 响应时间"],
        ["负载测试", "并发梯度施压", "prod_acceptance perf 档位 / 现有压测脚本", "吞吐量、错误率、CPU、内存"],
        ["稳定性测试", "长时运行与资源监控", "tools/stability_test.py + 运维监控", "RSS、错误率、恢复时间"],
    ]))
    lines += ["", "### 5.3 安全性测试", ""]
    lines.append(_md_table(["测试类型", "方法", "工具", "标准"], [
        ["接口安全检查", "非破坏性黑盒请求与响应检查", "prod_acceptance SEC/AUTH/RES 用例", "项目安全设计与等保/PTES 基线"],
        ["漏洞扫描", "SAST/DAST/依赖扫描", "按 C02 4.1 外部工具/安全团队", "C02 4.1 标准"],
        ["渗透测试", "PTES 黑盒渗透", "第三方/安全团队", "PTES / C02 4.4"],
        ["配置与数据检查", "配置基线、加密、权限与个人信息检查", "C02 4.2/4.5/4.6/4.7 证据", "C02 对应条款"],
    ]))
    lines += ["", "### 5.4 测试用例", ""]
    lines.append("用例编号规则：`<域>-<序号>`，如 `FUNC-001`、`SEC-001`、`PERF-001`、`WRITE-001`；"
                 "每条用例记录前置条件、步骤、预期结果、实际结果、证据与判定（通过/失败/阻塞/不适用/未交付）。")
    lines.append("")
    case_rows = [
        [c.spec.id, c.spec.name, CATEGORY_LABELS.get(c.spec.category, c.spec.category),
         c.spec.resolved_section(), c.spec.c02_item or "-", c.spec.test_content]
        for c in cases
    ]
    lines.append(_md_table(["用例 ID", "用例名称", "分类", "T04 章节", "C02 项", "测试内容"], case_rows))
    lines += ["", "### 5.5 测试执行人员及安排", ""]
    schedule = report.get("schedule") or []
    if not schedule:
        schedule = [
            {"type": "功能测试", "time": "______", "content": "核心功能、业务流程、数据口径", "tester": "______"},
            {"type": "性能测试", "time": "______", "content": "基准、并发梯度、稳定性", "tester": "______"},
            {"type": "安全性测试", "time": "______", "content": "接口安全、扫描、渗透与合规", "tester": "______"},
        ]
    lines.append(_md_table(["测试类型", "测试时间", "测试内容", "测试人员"], [
        [s.get("type"), s.get("time"), s.get("content"), s.get("tester")] for s in schedule if isinstance(s, dict)
    ]))

    lines += ["", "## 6. 测试结果", ""]
    lines += _section6(metadata, cases)
    lines += _section7(metadata, cases, summary)
    lines += ["", "## 8. 建议", ""]
    suggestions = report.get("recommendations") or [
        "完成 2.4 易用性测试与 4.2 安全配置检查的实测回填；对当前标记“需整改”的 2.3/3.2/3.3/4.1/4.3/4.4/4.5/4.6/4.7 项逐项闭环。",
        "认证适配（Cookie + 设备签名）完成后，重新执行依赖登录态的只读/安全/性能用例；认证适配前不得将 401/阻塞项改写为通过。",
        "生产性能验收前确认时间窗、并发上限和外部 CPU/内存采集方案，避免仅凭客户端响应时间推断服务端资源状态。",
    ]
    for idx, item in enumerate(suggestions, 1):
        lines.append(f"{idx}. {item}")
    lines += ["", "## 9. 相关文件", ""]
    related = report.get("relatedDocs") or [
        {"name": "12.2.3.2_T04 测试报告模板", "code": "12.2.3.2_T04"},
        {"name": "12.2.3.1_C02 IT产品准入检查表", "code": "12.2.3.1_C02"},
        {"name": "T04 测试计划", "code": "JAC-AC-T04-TP-001"},
        {"name": "生产/GaussDB 独立验收工具说明", "code": "tools/prod_acceptance/README.md"},
    ]
    lines.append(_md_table(["序号", "文件名称", "文件编码"], [
        [i + 1, d.get("name") if isinstance(d, dict) else str(d),
         (d.get("code") if isinstance(d, dict) else "-")]
        for i, d in enumerate(related)
    ]))
    lines += ["", "## 10. 文件拟制/修订记录", ""]
    revisions = report.get("revision") or [
        {"version": "V0.1", "activity": "自动生成草稿", "before": "-", "after": "生成 T04 报告草稿", "author": "______", "date": "______"}
    ]
    lines.append(_md_table(["版本号", "活动编号", "原内容", "修订后内容", "修订人", "修订日期"], [
        [r.get("version"), r.get("activity"), r.get("before"), r.get("after"), r.get("author"), r.get("date")]
        for r in revisions if isinstance(r, dict)
    ]))
    lines.append("")
    return "\n".join(lines)


def _env_lookup(metadata: dict[str, Any], key: str) -> str:
    report = metadata.get("report") or {}
    env = report.get("environment") if isinstance(report.get("environment"), dict) else {}
    val = env.get(key)
    return str(val) if val else ""


def write_reports(
    out_dir: Path,
    *,
    metadata: dict[str, Any],
    cases: list[CaseResult],
) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(cases)
    payload = {
        "metadata": sanitize(metadata),
        "summary": summary,
        "cases": [sanitize(c.to_dict()) for c in cases],
    }
    result_path = out_dir / "result.json"
    result_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    evidence_path = out_dir / "evidence.json"
    evidence_path.write_text(
        json.dumps(
            sanitize(
                {
                    "runId": metadata.get("runId"),
                    "cases": [
                        {
                            "id": c.spec.id,
                            "category": c.spec.category,
                            "t04Section": c.spec.resolved_section(),
                            "evidence": c.evidence,
                            "metrics": c.metrics,
                        }
                        for c in cases
                    ],
                }
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    csv_path = out_dir / "cases.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "应用系统模块", "功能（L1）", "功能（L2）", "功能点", "用例 ID",
            "用例名称", "执行结果", "缺陷关联", "耗时(ms)", "说明",
            "分类", "T04章节", "缺陷等级", "优先级",
        ])
        for c in cases:
            note = c.error or "; ".join(x for x in c.notes if x)
            note = note.replace("\r", " ").replace("\n", " ")[:300]
            writer.writerow([
                c.spec.module, c.spec.l1, c.spec.l2, c.spec.point, c.spec.id,
                c.spec.name, VERDICT_LABELS.get(c.verdict, c.verdict),
                c.defect_id or "-", c.duration_ms, note,
                CATEGORY_LABELS.get(c.spec.category, c.spec.category),
                c.spec.resolved_section(),
                SEVERITY_LABELS.get(c.severity or 0, ""),
                c.spec.priority,
            ])

    md_path = out_dir / "report-fragments.md"
    md_path.write_text(_markdown(metadata, cases, summary), encoding="utf-8")
    draft_path = out_dir / "report-draft.md"
    draft_path.write_text(_draft_markdown(metadata, cases, summary), encoding="utf-8")
    return {
        "result": str(result_path),
        "evidence": str(evidence_path),
        "casesCsv": str(csv_path),
        "fragments": str(md_path),
        "draft": str(draft_path),
    }
