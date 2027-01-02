# -*- coding: utf-8 -*-
"""subagents.selftest —— 子 Agent 清单自检（不联网、不连库）。

为什么需要它
------------
子 Agent 的故障模式几乎全是**静默的**：

* ``subagent_type`` 是自由字符串，主 Agent 打错名字不会在 schema 层被拦，
  运行时只得到一句错误串 → 表现成"从来不派单"；
* 提示词 ``.md`` 缺失/被清空 → 子 Agent 退化成无约束聊天模型，不报错；
* 提示词里点名了一个不存在的工具 → 模型反复尝试、反复失败；
* ``description`` 太短 → 主 Agent 判断不出何时该派发；
* 新增子 Agent 忘了登记进度文案 → 前端显示生硬的英文 name。

这些都不会让服务起不来，所以必须有一组**显式断言**把它们变成红灯。

用法::

    python subagents/selftest.py          # 人类可读
    python subagents/selftest.py --json   # 机器可读（CI 用）
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from subagents import (  # noqa: E402
    ALL_SUBAGENTS,
    DESC_MIN,
    REQUIRED_KEYS,
    SUBAGENT_LOAD_ERRORS,
    SUBAGENT_NAMES,
)
from subagents._loader import MIN_PROMPT_CHARS  # noqa: E402

#: 允许出现在提示词里的内置工具名（deepagents/langchain 注入）。
BUILTIN_TOOLS = frozenset({
    "write_todos", "ls", "read_file", "write_file", "edit_file",
    "glob", "grep", "execute", "task", "compact_conversation",
})

#: 提示词里会被反引号包起来、但**不是工具**的领域词汇：表名/列名/超级表/
#: 其它子 Agent 的名字。不做这份白名单的话，「`status_code` 是 OK/NOK」这种
#: 纯口径说明会被误判成"幽灵工具"。
#:
#: 迁移到涂装域后，这份清单同步换成涂装 MES / TDengine / 图谱口径：
#: 参数点、膜厚/色差/PMT/黏度、设备六测点、涂料批次、缺陷码。
DOMAIN_VOCAB = frozenset({
    # —— mes_paint_param_result / mes_paint_process_spec 列名 ——
    "error_code", "status_code", "point_id", "param_name", "param_code",
    "process_code", "process_name", "station_code", "equipment_id",
    "measure_value", "target_value", "lower_limit", "upper_limit",
    "sample_seq", "operator_id", "batch_no", "curve_id", "record_id",
    "order_no", "vehicle_model", "config_name", "produce_date",
    "paint_start_time", "paint_end_time", "vehicle_status", "criticality",
    "standard_ref",
    # —— 设备 / 健康 / 缺陷 / SPC 列名 ——
    "device_code", "device_name", "area_code", "area_name", "system_code",
    "system_kind", "device_class", "resource_type", "line_name",
    "health_score", "degrade_metric", "current_value", "threshold_value",
    "failure_window", "maintain_window", "root_cause_cat", "snapshot_date",
    "event_id", "defect_part", "defect_particle", "defect_code", "defect_desc",
    "detect_method", "severity", "detect_time", "disposition",
    "spc_id", "monitor_param", "chart_type", "rule_name", "trigger_time",
    "actual_value", "alarm_level", "lcl", "cl", "ucl",
    # —— 供应商 / IQC / 整改 / 追溯 / BOM / FMEA / 真值列名 ——
    "inspect_no", "supplier_code", "supplier_name", "material_no",
    "inspect_item", "actual_val", "judge_result", "repeat_flag",
    "inspect_date", "quality_score", "risk_level", "abnormal_freq",
    "rpn_avg", "rw_no", "problem_desc", "resp_dept", "plan_finish",
    "actual_finish", "verify_result", "trace_id", "trace_start",
    "part_name", "material_lot", "rel_equipment", "rel_abnormal",
    "fm_id", "failure_mode", "failure_cause", "dim_category",
    "material_name", "level_code", "parent_no",
    "gt_id", "rel_record", "abnormal_desc", "truth_dim", "truth_cause",
    "resp_supplier",
    # —— TDengine 宽表测点列（无前缀，靠这份白名单放行）——
    "temp_c", "bearing_index", "bearing_temp_c", "speed_rpm",
    "vib_mm_s", "unbalance_um", "current_a", "voltage_v",
    "humidity_pct", "pressure_pa", "pm_pct", "dew_point_c",
    "run_state", "device_type", "metric_code", "metric_value",
    "alarm_code", "duration_ms",
    # —— 库名 / 超级表名（``st_`` / ``paint_`` 前缀已在 ``_is_tool_like`` 里放行）——
    "jac_paint_mes", "jac_paint_agent", "paint_ts",
    # —— ToolsNet（SQL Server ``ACDC``）库名 / 表名 / 列名 ——
    # 库名 schema 本身就是 ``ACDC``；表名是驼峰，``_IDENT_RE`` 匹配不到，
    # 这里登记只为提示词里可能写成下划线形式的少数列（自定义取数口径）。
    "toolsnet", "atlas_toolsnet", "result_tightening", "result_to_tool",
    "program_parameter", "program_parameter_type", "result_status_type",
    "result_date_time", "serial_number", "max_torque", "limit_low",
    "limit_high", "language_constant", "final_torque_status_id",
    "final_angle_status_id", "rundown_angle_status_id",
    "max_raw_rows", "effective_start", "effective_end", "provisional",
    # 拧紧口径里常被反引号包起来的指标/列名（下划线写法，不是工具名）
    "final_torque", "final_angle", "rundown_angle", "nok_rate",
    "program_parameter_type_id", "result_status_type_id",
    "tool_serial_number", "result_date_time_max", "max_result_date_time",
    "cpk", "ppk", "lsl", "usl",
    # —— 告警 JSON 字段（paint-diagnose 提示词里的入参形状，不是工具名）——
    "ts_limit", "ts_anomaly",
    # 工具返回的错误 kind（设备码命中多张子表时出现，不是工具名）
    "ambiguous_device",
    # —— 区块链存证 / 视觉检测历史只读查询（表名与列名）——
    "jac_evidence", "jac_vision_task", "jac_vision_image",
    "jac_vision_sample", "jac_vision_blob", "ref_id", "data_id",
    "chained_at", "occurred_at", "chain_time", "local_hash",
    "last_error", "batch_id", "block_number", "verify_result",
    "task_id", "image_id", "sample_id", "is_deleted", "boxes_json",
    "annotation_json", "sample_type", "box_count", "max_score",
    "ng_count", "ok_count", "failed_count", "created_at",
    "started_at", "finished_at", "deleted_at",
    # —— 其它子 Agent / 框架字段（技能名是连字符，一般匹配不到，这里兜一层）——
    "query_rewriter", "query_router", "report_builder",
    "spc_analyst", "rca_investigator", "asset_supply_analyst",
    "tightening_analyst", "blockchain_analyst", "vision_analyst",
    "subagent_type",
    # —— 近期运维/预警/生产日历/健康掩码词汇（2026-12）——
    "jac_warning_ticket", "jac_warning_action", "jac_warning_owner_rule",
    "jac_area_silence", "jac_notify_outbox", "jac_alarm_event", "jac_inspect_run",
    "jac_tightening_warning_ticket", "jac_tightening_rootcause_analysis",
    "jac_tightening_correlation", "jac_tightening_anomaly",
    "jac_production_calendar_override", "jac_equipment_nonprod_window",
    "jac_health_score_snapshot", "jac_warning_ops", "jac-warning-ops",
    "productionStatus", "maskReason", "maskSource", "calendarSource",
    "manualOverride", "production_day", "non_production", "manual_nonprod",
    "snapshotMode", "rootcause", "alerts", "correlations",
    "jac_prep", "jac_archive", "jac_ops", "jac_production_calendar",

})

#: 旧业务域词汇（负向断言用）。提示词或 description 里一旦出现，说明迁移没做干净。
#:
#: 这是 **paint 域** 的禁词表。拧紧域（ToolsNet）里「拧紧/扭矩/螺栓」是正当业务词，
#: 见 :data:`LEGACY_TERMS_BY_DOMAIN`。
LEGACY_TERMS = (
    "车门", "拧紧", "扭矩", "TQ-", "LH-", "螺栓", "滑牙", "套筒",
    "mes_tightening_result", "mes_curve_feature", "mes_process_route",
    "jac_poc_mes", "bolt_lot", "final_torque", "final_angle",
    "E-SLIP", "D-ANG", "D-HIGH", "BOM-LF-203",
)

#: 拧紧域（ToolsNet / ``ACDC``）的禁词表。
#:
#: 相对 paint 域放开了「拧紧 / 扭矩 / 螺栓 / final_torque / final_angle」——
#: 它们在本域是**正确术语**（``ACDC.ResultTightening.FinalTorque``）。仍然禁止的是
#: 旧演示库（``jac_poc_mes``）那套表名与假编码，以及涂装缺陷码，避免口径串台。
LEGACY_TERMS_TIGHTENING = (
    "车门", "TQ-", "LH-", "滑牙", "套筒",
    "mes_tightening_result", "mes_curve_feature", "mes_process_route",
    "jac_poc_mes", "bolt_lot", "final_torque", "final_angle",
    "E-SLIP", "D-ANG", "D-HIGH", "BOM-LF-203",
)

#: 每个子 Agent 属于哪个业务域，用 ``spec["domain"]`` 声明（缺省 ``paint``，
#: 所以现有 8 个子 Agent 无需改动）。域决定了「锚点」与「禁词表」两套断言。
DEFAULT_DOMAIN = "paint"

#: 业务域锚点：``description`` 与 ``system_prompt`` 都必须出现本域锚点，
#: 防止只改文件名不改内容（paint 的"涂装"、tightening 的"拧紧"）。
DOMAIN_ANCHORS: dict[str, str] = {
    "paint": "涂装",
    "tightening": "拧紧",
}

#: 域 → 禁词表。未登记的域按「空禁词表」处理（不拦，但会在自检里被别的断言抓到）。
LEGACY_TERMS_BY_DOMAIN: dict[str, tuple[str, ...]] = {
    "paint": LEGACY_TERMS,
    "tightening": LEGACY_TERMS_TIGHTENING,
}

#: 兼容旧引用（paint 域锚点）。
PAINT_ANCHOR = DOMAIN_ANCHORS["paint"]


def _domain_of(spec: dict) -> str:
    """取 ``spec["domain"]``，缺省 ``paint``。"""
    dom = spec.get("domain") or DEFAULT_DOMAIN
    return str(dom)


def _anchor_of(domain: str) -> str:
    return DOMAIN_ANCHORS.get(domain, "")


def _legacy_of(domain: str) -> tuple[str, ...]:
    return LEGACY_TERMS_BY_DOMAIN.get(domain, ())


#: 提示词里形如 ``mes_sql`` / ``ts_query`` 的标识符（下划线连接的小写词），
#: 只有处于"已知工具"集合里才算数，其余一律忽略（中文正文里有大量普通词）。
_IDENT_RE = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")


def _is_tool_like(token: str, known: frozenset[str]) -> bool:
    """该 token 是否应当被当作"工具名"来校验。

    ``mes_*`` / ``poc_*`` / ``st_*`` / ``d_*`` 一律视为表名放行（本项目的表命名空间），
    其余只有落在 :data:`DOMAIN_VOCAB` 里才放行——新增一个真正的工具名不会被误放行，
    而误把列名写进提示词时，失败信息会提示把它登记到 DOMAIN_VOCAB。

    Note:
        ``d_*`` / ``p_*`` 是 TDengine 子表命名规范（``d_ed01_pe201pp101``），
        设备子表与点位子表各占一个前缀，``td_subtable()`` 也按同一套规则校验。
    """
    if token in known or token in DOMAIN_VOCAB:
        return False
    return not token.startswith(
        ("mes_", "poc_", "rel_", "node_", "st_", "paint_", "d_", "p_")
    )


def _custom_tool_names() -> frozenset[str]:
    try:
        from tools.server_tools import CUSTOM_TOOLS

        return frozenset(getattr(t, "name", "") for t in CUSTOM_TOOLS) - {""}
    except Exception:  # noqa: BLE001 - 依赖缺失时降级为"跳过工具名校验"
        return frozenset()


def _check(payload: dict) -> tuple[bool, str]:
    """执行一条断言，返回 (通过?, 失败说明)。"""
    return bool(payload["ok"]), payload.get("detail", "")


def run() -> dict:
    """跑完全部断言，返回 ``{ok, total, failed, items}``。"""
    items: list[dict] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        items.append({"name": name, "ok": ok, "detail": detail})

    # ① 全部子 Agent 都通过了 ``subagents.__init__`` 的加载期校验
    add("load: 无降级项",
        not SUBAGENT_LOAD_ERRORS,
        "; ".join(SUBAGENT_LOAD_ERRORS) if SUBAGENT_LOAD_ERRORS else "")

    # ② 至少 1 个、且 name 唯一
    dup = {n for n in SUBAGENT_NAMES if SUBAGENT_NAMES.count(n) > 1}
    add("names: 非空且唯一",
        bool(SUBAGENT_NAMES) and not dup,
        f"重复={sorted(dup)}" if dup else ("" if SUBAGENT_NAMES else "一个子 Agent 都没有"))

    for spec in ALL_SUBAGENTS:
        nm = spec.get("name", "<unnamed>")
        prefix = f"[{nm}]"

        # ③ 必填键
        missing = [k for k in REQUIRED_KEYS if k not in spec]
        add(f"{prefix} 必填键齐全", not missing, f"缺少 {missing}")

        # ④ description 长度（主 Agent 只凭它决定是否派发）
        desc = spec.get("description", "") or ""
        add(f"{prefix} description ≥ {DESC_MIN}", len(desc) >= DESC_MIN,
            f"实际 {len(desc)} 字符")

        # ⑤ 提示词长度（占位文件等于没有提示词）
        prompt = spec.get("system_prompt", "") or ""
        add(f"{prefix} 提示词 ≥ {MIN_PROMPT_CHARS}", len(prompt) >= MIN_PROMPT_CHARS,
            f"实际 {len(prompt)} 字符")

        # ⑤b 旧业务域词汇零残留（提示词 + description 一起查，按域取禁词表）
        domain = _domain_of(spec)
        add(f"{prefix} domain 已登记", domain in DOMAIN_ANCHORS,
            f"未知 domain={domain!r}，请在 DOMAIN_ANCHORS / LEGACY_TERMS_BY_DOMAIN 里登记")
        legacy_hits = sorted({w for w in _legacy_of(domain) if w in prompt or w in desc})
        add(f"{prefix} 无旧域词汇残留（{domain}）", not legacy_hits,
            f"仍出现：{legacy_hits}")

        # ⑤c description 与提示词都落在本业务域（防止只换了标题）
        anchor = _anchor_of(domain)
        add(f"{prefix} description 与提示词为本域（{domain}）",
            bool(anchor) and anchor in desc and anchor in prompt,
            f"锚点={anchor!r}；description 含={anchor in desc}；system_prompt 含={anchor in prompt}")

        # ⑥ 提示词里点名的工具必须真实存在
        known = _custom_tool_names() | BUILTIN_TOOLS
        mentioned = set(_IDENT_RE.findall(prompt))
        ghost = sorted(t for t in mentioned if _is_tool_like(t, known))
        if _custom_tool_names():  # 依赖缺失时跳过
            add(f"{prefix} 提示词无幽灵工具", not ghost,
                f"这两个集合里都没有：{ghost}"
                "（真是工具就改名成已注册的；是列名/表名就登记到 DOMAIN_VOCAB）")

        # ⑦ 声明的 tools 必须都是真实的（general-purpose 用注册对象，文本子 Agent 用空表）
        declared = [getattr(t, "name", str(t)) for t in (spec.get("tools") or [])]
        bad = [t for t in declared if _custom_tool_names() and t not in _custom_tool_names()]
        add(f"{prefix} tools 均为真实工具", not bad, f"不存在：{bad}")

        # ⑧ skills 源目录必须存在
        skills = spec.get("skills") or []
        absent = [s for s in skills if not (_ROOT / str(s)).is_dir()]
        add(f"{prefix} skills 源目录存在", not absent, f"缺失：{absent}")

        # ⑨ 挂载了中间件（子 Agent 不继承父级，漏挂 = DeepSeek 收多模态块 400）
        add(f"{prefix} 已挂 middleware", bool(spec.get("middleware")),
            "子 Agent 不继承父级 middleware，漏挂 _deepseek_text_middleware 会 400")

    # ⑩ 进度文案覆盖（``prompts/tools.py:SUBAGENT_LABELS`` 是唯一来源）
    try:
        from prompts.tools import SUBAGENT_LABELS

        absent = sorted(set(SUBAGENT_NAMES) - set(SUBAGENT_LABELS))
        add("labels: 覆盖全部子 Agent", not absent, f"缺文案：{absent}")
    except Exception as exc:  # noqa: BLE001
        add("labels: 覆盖全部子 Agent", False, f"导入失败：{type(exc).__name__}: {exc}")

    # ⑪ general-purpose 只能出现一次（deepagents 内置那份必须被同名 spec 抑制）
    add("general-purpose 唯一", SUBAGENT_NAMES.count("general-purpose") == 1,
        f"出现 {SUBAGENT_NAMES.count('general-purpose')} 次"
        "（>1 说明内置那份没被抑制，=0 说明我们的接管失败）")

    # ⑫ general-purpose 必须带真实工具（否则它跟文本子 Agent 没区别）
    gp = next((s for s in ALL_SUBAGENTS if s.get("name") == "general-purpose"), None)
    add("general-purpose 带工具且不落盘",
        bool(gp) and len(gp.get("tools") or []) > 0
        and "finalize_report" not in [getattr(t, "name", "") for t in (gp.get("tools") or [])],
        "它应当拿到自定义工具，但不含 finalize_report（落盘归主 Agent）")

    failed = [i for i in items if not i["ok"]]
    return {"ok": not failed, "total": len(items), "failed": len(failed), "items": items}


def _print_human(summary: dict) -> None:
    print(f"子 Agent 自检 · 共 {summary['total']} 项 · "
          f"通过 {summary['total'] - summary['failed']} · 失败 {summary['failed']}\n")
    for item in summary["items"]:
        mark = "[OK]  " if item["ok"] else "[FAIL]"
        line = f"{mark} {item['name']}"
        if not item["ok"] and item["detail"]:
            line += f"\n         ✗ {item['detail']}"
        print(line)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    summary = run()
    if "--json" in argv:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_human(summary)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
