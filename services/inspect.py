# -*- coding: utf-8 -*-
"""inspect —— 例行化巡检编排（批次台账 / 告警实例 / 闭环动作）。

改造前的问题（为什么需要这个模块）
    ``mes_spc_event`` 那 30 行判异是离线预生成的**静态数据**，
    ``services/alarm.py`` 只做 ``SELECT`` —— 没有"多久跑一次"，没有
    "这次跑出了什么"，也没有"谁确认了、派给谁了、关没关"。
    也就是说：**判异存在，但巡检机制不存在**。

本模块补的三件事
    1. **排期**：``jac_inspect_task`` 存 cron/启停/阈值，:mod:`core.scheduler`
       按它触发，DA 每次执行留一条 ``jac_inspect_run`` 台账（含耗时/扫描量/命中数）。
    2. **实例化**：扫描器的 ``Finding`` 落成 ``jac_alarm_event``，
       用 ``fingerprint = sha1(kind|subject|rule|时间桶)`` 做幂等 ——
       同一异常每轮都命中同一条，只累加 ``occur_count``，不会刷屏。
    3. **闭环**：确认 / 静默 / 派单（写 ``jac_rectify_ticket``）/ 关闭，
       全部落在库里，重启不丢。

与既有表的边界
    * ``jac_spc_violation`` 记判异**明细**（point+时间+规则 幂等），供 SPSS 类分析。
    * ``jac_alarm_event`` 记**实例**（一轮里同一规则只留最近一次），供处置。
    * 二者都写在归档库 ``jac_paint_agent``，MES 库保持只读。

失败策略
    一次巡检失败**不影响**其它任务（``run_all`` 逐个 try）。
    ``scheduled_at`` 建的唯一键 ``uk_task_slot`` 保证多进程/重复触发不会重复执行。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence

from core.cache import clear_all
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, nn, normalize_page, now
from services import inspect_scanners as scanners

logger = logging.getLogger("jac_s800.inspect")

__all__ = [
    "KINDS", "LEVELS", "STATUSES",
    "init_inspect_tables", "load_plan_seed",
    "list_tasks", "get_task", "update_task",
    "run_task", "run_all", "dry_run",
    "list_runs", "cleanup_runs", "list_alarms", "get_alarm", "alarm_stats",
    "all_alarm_rows", "adopt_alarm",
    "ack_alarm", "mute_alarm", "close_alarm", "dispatch_alarm",
    "overview", "next_run_at", "check_cron",
]

#: 巡检类型 → 中文名（前端筛选下拉用）
KINDS: dict[str, str] = {
    "spc": "SPC 判异",
    "cpk": "过程能力",
    "equipment": "设备健康",
    "rectify": "整改超期",
    "supplier": "供应商风险",
    "supplier_spc": "供应商 SPC 判异",
    "ts_limit": "设备时序越限",
    "ts_anomaly": "设备时序异常",
    "ts_snapshot": "设备时序检测快照",
    "ts_summary": "设备时序24h汇总",
    "health_daily_etl": "设备健康日快照",
}

#: 通过其它模块直接写入告警表的类型（不在巡检计划 SCANNERS 里，但前端仍要能显示中文名）
_EXTRA_KIND_NAMES: dict[str, str] = {
    "tightening_spc": "拧紧判异",
}

LEVELS: tuple[str, ...] = ("红灯", "判异", "预警")

#: 告警实例状态机：待处理 → 已确认/已静默 → 已派单 → 已闭环
STATUS_NEW = "待处理"
STATUS_ACKED = "已确认"
STATUS_MUTED = "已静默"
STATUS_DISPATCHED = "已派单"
STATUS_CLOSED = "已闭环"
STATUSES: tuple[str, ...] = (STATUS_NEW, STATUS_ACKED, STATUS_MUTED, STATUS_DISPATCHED, STATUS_CLOSED)

#: 这些类型的告警描述的是**持续状态**，本轮不再命中就该自动闭环；
#: ``spc`` 描述的是**某一次**命中，历史上发生过就不会"消失"，只能人工关闭。
#: ``supplier_spc`` 的判异明细也是事件型，但其“窗口”是滚动的：一次偏移随
#: 窗口滑出后被自动闭环比钉死在“红灯”更贴近现场（旧数据长期占着红灯，真红灯
#: 反而被淹没）。
AUTO_RESOLVE_KINDS: tuple[str, ...] = ("cpk", "equipment", "rectify", "supplier",
                                      "supplier_spc", "ts_limit")

#: 计划种子文件
PLAN_FILE = Path(__file__).resolve().parents[1] / "conf" / "inspect_plans.json"

_TASK_COLS = (
    "task_id, kind, name, cron, enabled, params, last_run_at, last_status, "
    "last_ms, last_hits, last_watermark, updated_at"
)
_ALARM_COLS = (
    "alarm_id, fingerprint, kind, level, source, subject, title, detail, rule_code, "
    "rule_name, metric, value, threshold, first_seen_at, last_seen_at, occur_count, "
    "miss_count, status, ack_by, ack_note, ack_at, mute_until, rw_no, closed_at, "
    "run_id, payload"
)


# ============================================================
# 小工具
# ============================================================
def _text(value: Any) -> str:
    return (nn(value) or "").strip()


def _json(value: Any, default: Any) -> Any:
    """JSON 列 → dict/list（pymysql 对 JSON 列有时给 str）。"""
    if value is None or value == "":
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _now_str() -> str:
    return fmt_time(now())


def _fingerprint(finding: dict[str, Any]) -> str:
    """``kind|subject|rule|bucket`` 的 SHA1 —— 幂等根。"""
    raw = "|".join([
        _text(finding.get("kind")),
        _text(finding.get("subject")),
        _text(finding.get("rule_code")),
        _text(finding.get("bucket")),
    ])
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


def _alarm_id(finding: dict[str, Any], fingerprint: str) -> str:
    return f"ALM-{_text(finding.get('kind')).upper()}-{fingerprint[:10]}"


def slot_of(cron: str, at: datetime | None = None) -> datetime:
    """把"现在"对齐到 cron 的时间槽（秒/微秒归零，``*/N`` 分钟再向下取整）。

    对齐后 ``scheduled_at`` 才具有幂等意义：同一分钟被调度两次只算一次。
    """
    base = (at or now()).replace(second=0, microsecond=0)
    parts = (_text(cron) or "").split()
    if len(parts) != 5:
        return base
    first = parts[0]
    if first.startswith("*/"):
        try:
            step = max(1, int(first[2:]))
        except ValueError:
            return base
        base = base.replace(minute=(base.minute // step) * step)
    return base


def check_cron(cron: str) -> str:
    """校验 5 段 cron 并返回规整后的文本；非法时抛 ``bad_param``。

    为什么不能只数段数：``/5 * * * *``（少写 ``*``）、``60 * * * *``（分
    超界）、``x y z w v`` 都是 5 段，存进库里 apscheduler 解析时才抛
    ``ValueError``。后果不是"这条计划不跑"，而是 ``reload_jobs()`` 整轮
    抛异常 —— **所有**计划的排期对账一起停摆，且只有日志里留一行 warn，
    属于最难查的静默降级。所以在写库前让 apscheduler 真正解析一次。

    ``next_run_at`` 仍保持宽松（解析失败返回 ``None``）：列表页不该因为
    历史脏数据整页 500，脏数据要在写入口就挡住。
    """
    text = _text(cron)
    if len(text.split()) != 5:
        from core.api_errors import bad_param

        raise bad_param("cron 必须是 5 段表达式（分 时 日 月 周）", detail={"cron": text})
    try:
        from zoneinfo import ZoneInfo

        from apscheduler.triggers.cron import CronTrigger

        CronTrigger.from_crontab(text, timezone=ZoneInfo("Asia/Shanghai"))
    except ImportError:  # pragma: no cover - 生产环境一定装了 apscheduler
        pass
    except Exception as exc:  # noqa: BLE001 - 统一转成 400，不暴露内部异常
        from core.api_errors import bad_param

        raise bad_param(
            "cron 表达式无法解析",
            detail={"cron": text, "reason": str(exc)},
        ) from exc
    return text


def next_run_at(cron: str, after: datetime | None = None) -> str | None:
    """下一次触发时间（依赖 apscheduler 的 cron 解析；缺库时返回 ``None``）。"""
    if not _text(cron):
        return None
    try:
        from apscheduler.triggers.cron import CronTrigger
        from zoneinfo import ZoneInfo

        tz = ZoneInfo("Asia/Shanghai")
        trigger = CronTrigger.from_crontab(_text(cron), timezone=tz)
        base = after or datetime.now(tz)
        nxt = trigger.get_next_fire_time(None, base)
        return fmt_time(nxt) if nxt else None
    except Exception:  # noqa: BLE001 - 没装 apscheduler 或 cron 写错，不该拖垮列表页
        return None


# ============================================================
# 计划种子
# ============================================================
def load_plan_seed() -> list[dict[str, Any]]:
    """读 ``conf/inspect_plans.json`` 的计划列表（缺失返回空表）。"""
    try:
        payload = json.loads(PLAN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("巡检计划种子读取失败 %s: %s", PLAN_FILE, exc)
        return []
    plans = payload.get("plans") if isinstance(payload, dict) else payload
    out: list[dict[str, Any]] = []
    for raw in plans or []:
        task_id = _text(raw.get("task_id"))
        kind = _text(raw.get("kind"))
        if not task_id or kind not in scanners.SCANNERS:
            logger.warning("跳过非法巡检计划: %r", raw)
            continue
        out.append({
            "task_id": task_id,
            "kind": kind,
            "name": _text(raw.get("name")) or task_id,
            "cron": _text(raw.get("cron")),
            "enabled": 1 if raw.get("enabled", 1) else 0,
            "params": raw.get("params") or {},
        })
    return out


def init_inspect_tables() -> dict[str, Any]:
    """**启动钩子**：把种子计划幂等同步到 ``jac_inspect_task``。

    只补缺失的行，不覆盖已有配置 —— 运行期真源是 DB：
    用户在前端改过 cron/阈值后，重启不该被种子文件回滚。

    不用 MySQL 的 ``INSERT IGNORE``：GaussDB 没有这个语法（整条报 42601，
    启动时种子全部进不去）。改成「先查后插 + 并发撞键当已存在」，两边都成立。
    """
    from core import db_driver  # noqa: PLC0415 - 与其它函数保持同样的懒导入

    plans = load_plan_seed()
    inserted = 0
    for plan in plans:
        if dao_base.query_one(
            "SELECT task_id FROM jac_inspect_task WHERE task_id = %s",
            [plan["task_id"]],
        ):
            continue
        try:
            affected = dao_base.execute(
                "INSERT INTO jac_inspect_task "
                "(task_id, kind, name, cron, enabled, params) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    plan["task_id"], plan["kind"], plan["name"], plan["cron"],
                    plan["enabled"],
                    json.dumps(plan["params"], ensure_ascii=False),
                ],
            )
            inserted += 1 if affected else 0
        except Exception as exc:  # noqa: BLE001
            # 多进程同时启动时可能撞主键：当作已存在，不让种子同步拖垮启动
            if db_driver.is_duplicate_key(exc):
                continue
            raise
    logger.info("巡检计划种子同步完成 | 共 %d 条，新增 %d 条", len(plans), inserted)
    return {"plans": len(plans), "inserted": inserted}


# ============================================================
# 计划读写
# ============================================================
def _task_row(raw: dict[str, Any]) -> dict[str, Any]:
    cron = _text(raw.get("cron"))
    enabled = bool(raw.get("enabled"))
    return {
        "taskId": _text(raw.get("task_id")),
        "kind": _text(raw.get("kind")),
        "kindName": KINDS.get(_text(raw.get("kind")), _text(raw.get("kind"))),
        "name": _text(raw.get("name")),
        "cron": cron,
        "enabled": enabled,
        "params": _json(raw.get("params"), {}),
        "lastRunAt": fmt_time(raw.get("last_run_at")),
        "lastStatus": _text(raw.get("last_status")),
        "lastMs": int(raw.get("last_ms") or 0),
        "lastHits": int(raw.get("last_hits") or 0),
        "lastWatermark": fmt_time(raw.get("last_watermark")),
        "updatedAt": fmt_time(raw.get("updated_at")),
        "nextRunAt": next_run_at(cron) if enabled else None,
    }


def list_tasks(*, enabled_only: bool = False) -> list[dict[str, Any]]:
    """全部巡检计划（按 task_id 排序）。"""
    sql = f"SELECT {_TASK_COLS} FROM jac_inspect_task"
    if enabled_only:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY task_id"
    return [_task_row(raw) for raw in dao_base.query(sql, limit=200)]


def _raw_task(task_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_TASK_COLS} FROM jac_inspect_task WHERE task_id = %s", [_text(task_id)],
    )


def get_task(task_id: str) -> dict[str, Any] | None:
    raw = _raw_task(task_id)
    return _task_row(raw) if raw else None


def update_task(
    task_id: str,
    *,
    cron: str | None = None,
    enabled: bool | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """改排期/启停/阈值（前端 PATCH）。没给的字段保持原值。"""
    raw = _raw_task(task_id)
    if raw is None:
        from core.api_errors import not_found

        raise not_found(f"巡检计划 {task_id} 不存在")

    sets: list[str] = []
    args: list[Any] = []
    if cron is not None:
        cron_text = check_cron(cron)  # 非法 cron 一律 400，不许写库
        sets.append("cron = %s")
        args.append(cron_text)
    if enabled is not None:
        sets.append("enabled = %s")
        args.append(1 if enabled else 0)
    if params is not None:
        merged = {**_json(raw.get("params"), {}), **params}
        sets.append("params = %s")
        args.append(json.dumps(merged, ensure_ascii=False))
    if sets:
        args.append(_text(task_id))
        dao_base.execute(f"UPDATE jac_inspect_task SET {', '.join(sets)} WHERE task_id = %s", args)
        clear_all()
    return get_task(task_id) or {}


# ============================================================
# 批次台账
# ============================================================
def _open_run(
    task_id: str,
    kind: str,
    trigger_mode: str,
    slot: datetime,
) -> dict[str, Any] | None:
    """登记一条 running 批次；时间槽已存在 → 返回 ``None``（幂等跳过）。"""
    slot_text = slot.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    if dao_base.query_one(
        "SELECT run_id FROM jac_inspect_run WHERE task_id = %s AND scheduled_at = %s",
        [task_id, slot_text],
    ):
        logger.debug("巡检批次幂等跳过 | task=%s slot=%s", task_id, slot_text)
        return None
    run_id = f"RUN-{slot.strftime('%Y%m%dT%H%M%S')}-{kind.upper()}"
    try:
        dao_base.execute(
            "INSERT INTO jac_inspect_run "
            "(run_id, task_id, kind, trigger_mode, scheduled_at, status) "
            "VALUES (%s, %s, %s, %s, %s, 'running')",
            [run_id, task_id, kind, trigger_mode, slot_text],
        )
    except Exception as exc:  # noqa: BLE001 - 并发下靠唯一键兜底
        if "Duplicate" in str(exc):
            logger.debug("巡检批次并发重复，跳过 | task=%s run_id=%s", task_id, run_id)
            return None
        raise
    logger.debug("巡检批次已写入 running | task=%s run_id=%s", task_id, run_id)
    return {"runId": run_id, "slot": slot_text, "startedAt": _now_str()}


def _close_run(
    run_id: str,
    *,
    status: str,
    scanned: int,
    hits: int,
    new_hits: int,
    duration_ms: int,
    error_text: str = "",
    meta: dict[str, Any] | None = None,
) -> None:
    dao_base.execute(
        "UPDATE jac_inspect_run SET status=%s, finished_at=%s, duration_ms=%s, "
        "scanned=%s, hits=%s, new_hits=%s, error_text=%s, meta=%s WHERE run_id=%s",
        [
            status, _now_str(), int(duration_ms), int(scanned), int(hits), int(new_hits),
            (error_text or "")[:500] or None,
            json.dumps(meta or {}, ensure_ascii=False) if meta else None,
            run_id,
        ],
    )
    logger.debug(
        "巡检批次收口 | run_id=%s status=%s duration_ms=%d scanned=%d hits=%d new=%d error=%s",
        run_id, status, int(duration_ms), int(scanned), int(hits), int(new_hits),
        (error_text or "-")[:200],
    )


# ============================================================
# 告警实例落库
# ============================================================
_UPSERT_ALARM = (
    "INSERT INTO jac_alarm_event "
    "(alarm_id, fingerprint, kind, level, source, subject, title, detail, rule_code, "
    " rule_name, metric, value, threshold, first_seen_at, last_seen_at, occur_count, "
    " miss_count, status, run_id, payload) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, 0, %s, %s, %s) "
    "ON DUPLICATE KEY UPDATE "
    " level=VALUES(level), source=VALUES(source), title=VALUES(title), detail=VALUES(detail), "
    " rule_code=VALUES(rule_code), rule_name=VALUES(rule_name), metric=VALUES(metric), "
    " value=VALUES(value), threshold=VALUES(threshold), last_seen_at=VALUES(last_seen_at), "
    " occur_count=occur_count+1, miss_count=0, run_id=VALUES(run_id), payload=VALUES(payload)"
)


def apply_findings(
    *,
    kind: str,
    findings: Sequence[dict[str, Any]],
    run_id: str,
    occurred_at: str,
) -> dict[str, Any]:
    """把 Finding 写成告警实例，并做滞后恢复。

    Returns:
        ``{"hits": n, "newHits": n, "resolved": n, "pushed": n}``
    """
    new_hits = 0
    seen: list[str] = []
    alarm_ids: list[str] = []
    for finding in findings:
        fp = _fingerprint(finding)
        seen.append(fp)
        aid = _alarm_id(finding, fp)
        alarm_ids.append(aid)
        affected = dao_base.execute(_UPSERT_ALARM, [
            aid,
            fp,
            _text(finding.get("kind")) or kind,
            _text(finding.get("level")),
            _text(finding.get("source")),
            _text(finding.get("subject")),
            _text(finding.get("title")),
            _text(finding.get("detail")),
            _text(finding.get("rule_code")),
            _text(finding.get("rule_name")),
            _text(finding.get("metric")),
            _num(finding.get("value")),
            _num(finding.get("threshold")),
            _text(finding.get("occurred_at")) or occurred_at,
            occurred_at,
            STATUS_NEW,
            run_id,
            json.dumps(finding.get("payload") or {}, ensure_ascii=False),
        ])
        # MySQL 语义：插入=1，更新=2（有实际变更），无变更=0
        if affected == 1:
            new_hits += 1

    resolved = _resolve_stale(kind, seen)
    # 检测信号 → 预警工单（人工闭环的唯一写模型）。建单失败不能拖垮巡检。
    try:
        from services import warning as warning_service  # noqa: PLC0415

        for aid in dict.fromkeys(alarm_ids):
            try:
                warning_service.ensure_ticket_for_alarm(aid)
            except Exception:  # noqa: BLE001
                logger.info("预警工单生成失败（不影响巡检）| alarm_id=%s", aid, exc_info=True)
    except Exception:  # noqa: BLE001
        logger.info("预警工单模块不可用（跳过建单）", exc_info=True)
    # 供应商风险与供应商 SPC 判异都要"同步推送整改任务至责任方"（docx 1.4.5）
    pushed = _push_supplier(findings) if kind in ("supplier", "supplier_spc") else 0
    return {"hits": len(findings), "newHits": new_hits, "resolved": resolved, "pushed": pushed}


def _resolve_stale(kind: str, seen: Sequence[str]) -> int:
    """本轮不再命中的持续型告警 → 自动闭环（滞后恢复）。

    这里只关闭检测信号；已生成的人工预警工单仍保持未闭环，另写
    ``signal_recovered_at`` 作为“信号已恢复”提示，避免绕过处置说明。
    """
    if kind not in AUTO_RESOLVE_KINDS:
        return 0
    where = "kind=%s AND status IN (%s, %s)"
    args: list[Any] = [kind, STATUS_NEW, STATUS_ACKED]
    if seen:
        marks = ", ".join(["%s"] * len(seen))
        where += f" AND fingerprint NOT IN ({marks})"
        args.extend(seen)
    stale_ids = [
        _text(r.get("alarm_id"))
        for r in dao_base.query(
            f"SELECT alarm_id FROM jac_alarm_event WHERE {where}", args, limit=5000
        )
    ]
    affected = int(dao_base.execute(
        "UPDATE jac_alarm_event SET status=%s, closed_at=%s, miss_count=miss_count+1 "
        f"WHERE {where}",
        [STATUS_CLOSED, _now_str(), *args],
    ) or 0)
    if stale_ids:
        try:
            from services import warning as warning_service  # noqa: PLC0415

            for aid in stale_ids:
                warning_service.mark_signal_recovered(aid)
        except Exception:  # noqa: BLE001
            logger.debug("写预警工单信号恢复标记失败", exc_info=True)
    return affected


def _push_supplier(findings: Sequence[dict[str, Any]]) -> int:
    """命中供应商 → 规则引擎判级 → ``jac_supplier_alert`` 推送记录。

    这里刻意**不**直接抄 Finding 的标题：一条 Finding 只说明"这家供应商本轮
    命中"，而真正要推给责任人的是"命中了哪几条规则、阈值多少、要求做什么"。
    这些全部来自 ``conf/supplier_alert_rules.json``（:mod:`services.supplier_alert`），
    所以调阈值不用改代码。

    ``alert_id`` 仍是 ``{snapshot_date}-{code}``，与 ``GET /supplier/alerts`` 的
    投影 id 对齐 —— 否则前端拿着列表里的 id 去派单会 404。
    """
    from services import supplier as supplier_service
    from services import supplier_alert as alert_service
    from services import supplier_score as score_service

    # 同一家供应商可能在多条 Finding 里出现（风险 + SPC 判异），去重后再判一次
    targets: set[str] = set()
    for finding in findings:
        payload = finding.get("payload") or {}
        code = _text(payload.get("code"))
        if code and payload.get("push"):
            targets.add(code)

    pushed = 0
    latest = ""
    for code in sorted(targets):
        try:
            # 一律按**最新**快照取算分卡：巡检永远是"现在"的视角，SPC 判异发生在
            # 哪天不影响它归属哪一期复评。用判异日期当 alert 日期会让同一家供应商
            # 在同一批里裂成多条记录，且刚写就被 close_superseded 关掉。
            card = score_service.scorecard(code)
            date_part = _text(card.get("snapshotDate"))[:10] or None
            hits = alert_service.evaluate(
                card, spc_rules=_open_spc_rules(code), only_push=True
            )
            if not hits:
                continue
            record = alert_service.push(
                card,
                hits,
                date_part=date_part,
                target_person=supplier_service.owner_of(code),
            )
        except Exception as exc:  # noqa: BLE001 - 单家失败不该拖垮整轮巡检
            logger.warning("供应商 %s 预警推送失败：%s", code, exc)
            continue
        if record:
            pushed += 1
            try:
                from services.evidence import auto_submit
                alert_id = _text(record.get("alert_id"))
                if alert_id:
                    auto_submit("supplier", alert_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("供应商预警自动上链失败（不影响巡检）：%s", exc)
            latest = max(latest, _text(record.get("snapshot_date"))[:10])
    if latest:
        try:
            alert_service.close_superseded(latest)
        except Exception as exc:  # noqa: BLE001
            logger.warning("供应商预警自动闭环失败：%s", exc)
    return pushed


def _open_spc_rules(code: str) -> list[str]:
    """该供应商当前未闭环的 SPC 判异规则码（``R1``..``R8``）。"""
    try:
        rows = dao_base.query(
            "SELECT DISTINCT rule_code FROM jac_supplier_spc_violation "
            "WHERE supplier_code=%s AND status='open'",
            [code],
            limit=64,
        )
    except Exception:  # noqa: BLE001 - 表未建/查询失败按"无判异"处理
        return []
    return sorted({_text(r.get("rule_code")) for r in rows if _text(r.get("rule_code"))})



def _write_violations(rows: Sequence[dict[str, Any]]) -> int:
    """判异明细写 ``jac_spc_violation``（point+规则+时间 幂等）。"""
    if not rows:
        return 0
    lo = min(_text(r.get("occurred_at")) for r in rows)
    existing = {
        (
            _text(r.get("point_id")),
            _text(r.get("rule_code")),
            fmt_time(r.get("occurred_at")),
        )
        for r in dao_base.query(
            "SELECT point_id, rule_code, occurred_at FROM jac_spc_violation "
            "WHERE occurred_at >= %s",
            [lo],
            limit=5000,
        )
    }
    fresh = [
        r for r in rows
        if (_text(r.get("point_id")), _text(r.get("rule_code")),
            _text(r.get("occurred_at"))) not in existing
    ]
    if not fresh:
        return 0
    before_id = int(dao_base.scalar(
        "SELECT COALESCE(MAX(id), 0) FROM jac_spc_violation", None, 0
    ) or 0)
    dao_base.executemany(
        "INSERT INTO jac_spc_violation "
        "(point_id, param_name, rule_code, rule_name, occurred_at, sample_value, "
        " severity, detail) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        [
            [
                r.get("point_id"), r.get("param_name") or "measure_value", r.get("rule_code"),
                r.get("rule_name"), r.get("occurred_at"), r.get("sample_value"),
                r.get("severity") or "warn", r.get("detail"),
            ]
            for r in fresh
        ],
    )
    try:
        from services.evidence import auto_submit
        rows = dao_base.query(
            "SELECT id, point_id, rule_code FROM jac_spc_violation "
            "WHERE id > %s ORDER BY id LIMIT 500",
            [before_id],
        ) or []
        for row in rows:
            rid = row.get("id")
            if rid is not None:
                auto_submit(
                    "spc", rid,
                    summary=f"SPC 判异 {row.get('point_id') or '-'} {row.get('rule_code') or ''}".strip(),
                )
    except Exception as exc:  # noqa: BLE001 - 存证失败不影响巡检
        logger.warning("SPC 判异自动上链失败（不影响巡检）：%s", exc)
    return len(fresh)


# ============================================================
# 执行
# ============================================================
def _invalidate(kind: str) -> None:
    """巡检写库后只清相关缓存，避免 5 分钟任务把全站缓存打穿。"""
    from core.cache import clear_prefix
    if kind in ("ts_limit", "ts_anomaly", "ts_snapshot", "ts_summary"):
        clear_prefix("services.snapshot")
        clear_prefix("services.pdm")
    elif kind in ("equipment", "health_daily_etl"):
        clear_prefix("services.snapshot.health")
        clear_prefix("services.equipment")
        clear_prefix("services.pdm")
    else:
        clear_all()


def cleanup_runs(keep_days: int = 30, *, batch: int = 500) -> dict[str, Any]:
    """删除超过保留期的批次台账（每轮只清一批，避免长事务）。

    **两步走**：先 ``SELECT run_id … LIMIT`` 再 ``DELETE … WHERE run_id IN``——
    MySQL 不允许 ``DELETE … WHERE id IN (SELECT … FROM 同一表)``，
    GaussDB 不支持 ``DELETE … LIMIT``，只有这个写法两边都能跑。
    """
    try:
        days = int(keep_days)
    except (TypeError, ValueError):
        days = 30
    days = max(1, min(days, 3650))
    try:
        size = int(batch)
    except (TypeError, ValueError):
        size = 500
    size = max(1, min(size, 2000))
    cutoff = (now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    # LIMIT 用已校验过的 int 直接拼：MySQL 的 LIMIT '500' 在部分驱动/方言下
    # 会被当成字符串字面量而报错，这里 size 已经 clamp 成 1..2000 的整数。
    rows = dao_base.query(
        f"SELECT run_id FROM jac_inspect_run WHERE started_at < %s "
        f"ORDER BY started_at LIMIT {size}",
        [cutoff],
    )
    ids = [_text(row.get("run_id")) for row in rows or [] if _text(row.get("run_id"))]
    if not ids:
        return {"deleted": 0, "cutoff": cutoff, "keepDays": days}
    placeholders = ", ".join(["%s"] * len(ids))
    deleted = dao_base.execute(
        f"DELETE FROM jac_inspect_run WHERE run_id IN ({placeholders})", ids,
    )
    logger.info(
        "巡检批次清理完成 | cutoff=%s deleted=%d keep_days=%d",
        cutoff, int(deleted or 0), days,
    )
    return {"deleted": int(deleted or 0), "cutoff": cutoff, "keepDays": days}


def run_task(
    task: dict[str, Any] | str,
    *,
    trigger_mode: str = "manual",
    slot: datetime | None = None,
    write: bool = True,
) -> dict[str, Any]:
    """执行一次巡检。

    Args:
        task: ``jac_inspect_task`` 行（dict）或 ``task_id``。
        trigger_mode: ``cron`` / ``manual`` / ``backfill``。
        slot: 时间槽；``None`` 时 cron 触发按 cron 对齐，手动触发用"现在"。
        write: ``False`` = dry-run，只算不写（``--dry-run`` 与单测用）。

    Returns:
        ``{taskId, kind, runId, status, scanned, hits, newHits, durationMs, ...}``
    """
    raw = _raw_task(task) if isinstance(task, str) else task
    if raw is None:
        from core.api_errors import not_found

        raise not_found(f"巡检计划 {task} 不存在")

    task_id = _text(raw.get("task_id"))
    kind = _text(raw.get("kind"))
    scanner = scanners.SCANNERS.get(kind)
    if scanner is None:
        from core.api_errors import bad_param

        raise bad_param(f"未知巡检类型 {kind}", detail={"known": sorted(scanners.SCANNERS)})

    params = _json(raw.get("params"), {})
    begin = time.monotonic()
    logger.info(
        "巡检执行开始 | task=%s kind=%s trigger=%s write=%s slot=%s params_keys=%s",
        task_id, kind, trigger_mode, write,
        slot.strftime("%Y-%m-%d %H:%M:%S") if slot else "-",
        sorted(params.keys()),
    )
    # 关键参数单列一行：追日志时不用再从 params_keys 猜这轮到底扫了哪些
    # 设备/产线/工位/点位，直接把范围写进日志。
    logger.info(
        "巡检参数 | task=%s kind=%s points=%s entities=%s devices=%s lines=%s "
        "stations=%s metrics=%s methods=%s target_date=%s window_minutes=%s run_state=%s",
        task_id, kind,
        params.get("points") or "全部", params.get("entities") or "全部",
        params.get("devices") or params.get("equipment") or "全部",
        params.get("lines") or params.get("line") or "全部",
        params.get("stations") or params.get("station") or "全部",
        params.get("metrics") or "全部", params.get("methods") or "默认",
        params.get("target_date") or "默认", params.get("window_minutes") or "-",
        params.get("run_state", 1),
    )

    # --- dry-run：不登记批次、不写告警 ---
    if not write:
        res = scanner(params)
        elapsed = int((time.monotonic() - begin) * 1000)
        logger.info(
            "巡检 dry-run 完成 | task=%s kind=%s scanned=%s findings=%d elapsed_ms=%d",
            task_id, kind, res.get("scanned"), len(res.get("findings") or []), elapsed,
        )
        # dry-run 也要把命中明细打全，方便上线前先看一轮日志确认扫描范围对不对
        _log_finding_items(kind, res.get("findings") or [], task_id=task_id, run_id=None)
        return {
            "taskId": task_id,
            "kind": kind,
            "runId": None,
            "status": "dry-run",
            "scanned": int(res.get("scanned") or 0),
            "hits": len(res.get("findings") or []),
            "newHits": 0,
            "resolved": 0,
            "pushed": 0,
            "durationMs": elapsed,
            "watermark": res.get("watermark"),
            "note": res.get("note") or "",
            "levels": _level_counts(res.get("findings") or []),
        }

    # 健康日快照是「每轮例行重算并覆盖」：precheck 只拦 disabled / 配置缺失 /
    # ETL 库不可达；“今天算过了”“数据还没齐”都不再阻断，否则目标日会被
    # 过早的一次计算钉死，覆盖率永远补不上来。覆盖率保护在 persist 里做
    # （incoming < existing * preserve_ratio → skipped，不 DELETE）。
    if kind == "health_daily_etl":
        from services import health_daily_etl

        try:
            pre = health_daily_etl.precheck(params)
        except Exception as exc:  # noqa: BLE001 - 预检本身异常要留痕
            duration = int((time.monotonic() - begin) * 1000)
            logger.exception(
                "健康日快照预检异常 | task=%s duration_ms=%d", task_id, duration,
            )
            return {
                "taskId": task_id, "kind": kind, "runId": None, "status": "failed",
                "error": f"{type(exc).__name__}: {exc}", "durationMs": duration,
            }
        if pre.get("status") != "ready":
            duration = int((time.monotonic() - begin) * 1000)
            failed = pre.get("status") == "error"
            logger.info(
                "巡检预检跳过 | task=%s kind=%s status=%s target=%s reason=%s duration_ms=%d",
                task_id, kind, pre.get("status"), pre.get("targetDate"),
                pre.get("reason"), duration,
            )
            out = {
                "taskId": task_id,
                "kind": kind,
                "runId": None,
                "status": "failed" if failed else "skipped",
                "reason": pre.get("reason") or pre.get("status"),
                "targetDate": pre.get("targetDate"),
                "scanned": 0,
                "hits": 0,
                "newHits": 0,
                "durationMs": duration,
                "precheck": pre,
            }
            if failed:
                out["error"] = pre.get("reason") or "预检失败"
            return out
        logger.info(
            "健康日快照预检通过 | task=%s target=%s existing=%s data_ready=%s last_ts=%s",
            task_id, pre.get("targetDate"), pre.get("existing"),
            (pre.get("dataInfo") or {}).get("ready"),
            (pre.get("dataInfo") or {}).get("lastTs"),
        )

    # 手动巡检的"时间槽"用真实时钟（含微秒）：JAC_NOW 只固定数据窗口，
    # 若手动触发也用它，同一秒内的两次重扫会撞 uk_task_slot 被误判为"已执行"。
    manual_at = datetime.now() if trigger_mode == "manual" else now()
    at = slot or (manual_at if trigger_mode != "cron" else slot_of(_text(raw.get("cron"))))
    opened = _open_run(task_id, kind, trigger_mode, at)
    if opened is None:
        logger.info(
            "巡检跳过 | task=%s kind=%s trigger=%s slot=%s reason=该时间槽已执行过",
            task_id, kind, trigger_mode, fmt_time(at),
        )
        return {
            "taskId": task_id,
            "kind": kind,
            "runId": None,
            "status": "skipped",
            "reason": "该时间槽已执行过（uk_task_slot 幂等）",
            "scanned": 0,
            "hits": 0,
            "newHits": 0,
            "durationMs": 0,
        }

    run_id = opened["runId"]
    logger.info(
        "巡检批次已登记 | task=%s kind=%s run_id=%s trigger=%s slot=%s",
        task_id, kind, run_id, trigger_mode, opened.get("slot"),
    )
    watermark = raw.get("last_watermark") if kind == "spc" else None
    snapshot_meta = None
    try:
        scan_started = time.monotonic()
        logger.info(
            "巡检扫描开始 | task=%s run_id=%s kind=%s watermark=%s",
            task_id, run_id, kind, fmt_time(watermark) if watermark else "-",
        )
        if kind == "spc":
            res = scanner(params, watermark=watermark)
        else:
            res = scanner(params)
        logger.info(
            "巡检扫描完成 | task=%s run_id=%s scanned=%s findings=%d elapsed_ms=%.1f",
            task_id, run_id, res.get("scanned"), len(res.get("findings") or []),
            (time.monotonic() - scan_started) * 1000,
        )
        # 逐条命中明细（设备号 / 工位号 / 指标 / 值 / 阈值）：批次汇总只给条数，
        # 故障追查需要知道“具体哪台设备哪个工位哪一条”。
        _log_finding_items(kind, res.get("findings") or [], task_id=task_id, run_id=run_id)
        if res.get("note"):
            logger.info(
                "巡检扫描备注 | task=%s run_id=%s kind=%s note=%s",
                task_id, run_id, kind, res.get("note"),
            )
        if kind == "ts_snapshot":
            from services import ts_snapshot
            snapshot_meta = ts_snapshot.write_snapshot(
                run_id, res, params=params, snapshot_at=fmt_time(at),
                source=trigger_mode,
            )
            logger.info(
                "巡检快照写入 | task=%s run_id=%s meta_keys=%s",
                task_id, run_id, sorted((snapshot_meta or {}).keys()),
            )
        elif kind == "ts_summary":
            from services import ts_snapshot
            snapshot_meta = ts_snapshot.write_summary(
                run_id, res.get("summary") or {},
                hours=int(res.get("hours") or params.get("hours") or 24),
                methods=",".join(res.get("methods") or params.get("methods") or ["limit"]),
                snapshot_at=fmt_time(at),
            )
            logger.info(
                "巡检汇总写入 | task=%s run_id=%s hours=%s methods=%s",
                task_id, run_id, res.get("hours") or params.get("hours"),
                res.get("methods") or params.get("methods"),
            )
            # 低峰轮次顺带做一次小批量保留期清理；不阻塞本轮巡检
            try:
                snapshot_meta["cleanup"] = ts_snapshot.cleanup()
                logger.info(
                    "巡检快照清理完成 | task=%s run_id=%s cleanup=%s",
                    task_id, run_id, snapshot_meta["cleanup"],
                )
            except Exception as exc:  # noqa: BLE001
                snapshot_meta["cleanupError"] = type(exc).__name__
                logger.exception(
                    "巡检快照清理失败（不影响本轮）| task=%s run_id=%s", task_id, run_id,
                )
        elif kind == "equipment":
            from services import health_snapshot
            snapshot_meta = health_snapshot.write_latest(run_id=run_id)
            logger.info(
                "设备健康快照写入 | task=%s run_id=%s meta=%s",
                task_id, run_id, snapshot_meta,
            )
        elif kind == "health_daily_etl":
            from services import health_daily_etl

            target_day = res.get("targetDate") or params.get("target_date")
            persist_meta = health_daily_etl.persist(
                res.get("healthRows") or [],
                target_date=target_day,
                run_id=run_id,
                params=params,
            )
            snapshot_meta = {"persist": persist_meta}
            logger.info(
                "健康日快照落库 | task=%s run_id=%s target=%s meta=%s",
                task_id, run_id, target_day, persist_meta,
            )
            if persist_meta.get("skipped"):
                # 只向上覆盖：本轮数据不全（coverage_regressed）或无可写行时，
                # 不删已有的好结果，批次记 skipped 而不是 failed。
                reason = _text(persist_meta.get("reason")) or "skipped"
                duration = int((time.monotonic() - begin) * 1000)
                _close_run(
                    run_id, status="skipped",
                    scanned=int(res.get("scanned") or 0), hits=0, new_hits=0,
                    duration_ms=duration, error_text=reason,
                    meta={
                        "persist": persist_meta,
                        "note": res.get("note") or "",
                        "mask": {
                            "enabled": bool(res.get("maskEnabled")),
                            "version": res.get("maskVersion"),
                            "nonProductionCount": int(res.get("nonProductionCount") or 0),
                            "nonProductionDevices": res.get("nonProductionDevices") or [],
                            "wouldExcludeCount": int(res.get("wouldExcludeCount") or 0),
                        },
                    },
                )
                _touch_task(task_id, status="skipped", ms=duration, hits=0, watermark=None)
                logger.warning(
                    "健康日快照本轮不写（保留上一轮结果） | task=%s run_id=%s "
                    "target=%s reason=%s incoming=%s existing=%s",
                    task_id, run_id, target_day, reason,
                    persist_meta.get("incoming"), persist_meta.get("existing"),
                )
                return {
                    "taskId": task_id,
                    "kind": kind,
                    "runId": run_id,
                    "status": "skipped",
                    "reason": reason,
                    "scanned": int(res.get("scanned") or 0),
                    "hits": 0,
                    "newHits": 0,
                    "durationMs": duration,
                    "note": res.get("note") or "",
                    "snapshot": snapshot_meta,
                }
            if persist_meta.get("written"):
                # 归档是派生动作：失败不回滚 MES，也不把本轮判 failed；
                # 下一轮 INS-EQ-10M 仍会把最新 MES 日复制到归档表。
                try:
                    snapshot_meta["archive"] = health_daily_etl.archive(
                        target_day, run_id=run_id,
                        mask_rows=res.get("healthRows") or [],
                    )
                except Exception as exc:  # noqa: BLE001
                    snapshot_meta["archiveError"] = f"{type(exc).__name__}: {exc}"
                    logger.exception(
                        "健康日快照归档失败（MES 已写入，不回滚）| task=%s run_id=%s target=%s",
                        task_id, run_id, target_day,
                    )
                coverage = res.get("coverage") or {}
                try:
                    min_coverage = float(params.get("min_coverage") or 0.8)
                except (TypeError, ValueError):
                    min_coverage = 0.8
                ratio = float(coverage.get("ratio") or 0)
                if coverage and ratio < min_coverage:
                    logger.warning(
                        "健康日快照覆盖率偏低 | task=%s run_id=%s target=%s "
                        "scored=%s expected=%s ratio=%.2f min_coverage=%.2f idle=%s reasons=%s",
                        task_id, run_id, target_day, coverage.get("scored"),
                        coverage.get("expected"), ratio, min_coverage,
                        coverage.get("idle"), res.get("skipReasonCounts"),
                    )
                # 顺带清一批过期批次台账；失败不影响本轮结果
                try:
                    try:
                        retention = int(params.get("retention_days") or 30)
                    except (TypeError, ValueError):
                        retention = 30
                    snapshot_meta["cleanup"] = cleanup_runs(retention)
                except Exception as exc:  # noqa: BLE001
                    snapshot_meta["cleanupError"] = f"{type(exc).__name__}: {exc}"
                    logger.exception(
                        "巡检批次清理失败（不影响本轮）| task=%s run_id=%s",
                        task_id, run_id,
                    )
    except Exception as exc:  # noqa: BLE001 - 单任务失败要留痕，不能吞
        duration = int((time.monotonic() - begin) * 1000)
        _close_run(run_id, status="failed", scanned=0, hits=0, new_hits=0,
                   duration_ms=duration, error_text=f"{type(exc).__name__}: {exc}")
        _touch_task(task_id, status="failed", ms=duration, hits=0, watermark=None)
        logger.exception(
            "巡检失败 | task=%s run_id=%s kind=%s duration_ms=%d",
            task_id, run_id, kind, duration,
        )
        return {"taskId": task_id, "kind": kind, "runId": run_id, "status": "failed",
                "error": f"{type(exc).__name__}: {exc}", "durationMs": duration}

    findings = res.get("findings") or []
    stats = apply_findings(
        kind=kind, findings=findings, run_id=run_id, occurred_at=_now_str(),
    )
    logger.info(
        "巡检告警落库 | task=%s run_id=%s kind=%s hits=%d new=%d resolved=%d pushed=%d",
        task_id, run_id, kind, stats["hits"], stats["newHits"],
        stats["resolved"], stats["pushed"],
    )
    written = _write_violations(res.get("violations") or []) if kind == "spc" else 0
    logger.info(
        "巡检判异明细落库 | task=%s run_id=%s violations=%d", task_id, run_id, written,
    )
    duration = int((time.monotonic() - begin) * 1000)

    new_wm = res.get("watermark") or raw.get("last_watermark")
    _close_run(
        run_id,
        status="ok",
        scanned=int(res.get("scanned") or 0),
        hits=stats["hits"],
        new_hits=stats["newHits"],
        duration_ms=duration,
        meta={
            "levels": _level_counts(findings),
            "violationsWritten": written,
            "resolved": stats["resolved"],
            "pushed": stats["pushed"],
            "watermarkFrom": fmt_time(raw.get("last_watermark")),
            "watermarkTo": fmt_time(new_wm) if new_wm else None,
            "note": res.get("note") or "",
            "snapshot": snapshot_meta,
            "mask": {
                "enabled": bool(res.get("maskEnabled")),
                "version": res.get("maskVersion"),
                "nonProductionCount": int(res.get("nonProductionCount") or 0),
                "nonProductionDevices": res.get("nonProductionDevices") or [],
                "wouldExcludeCount": int(res.get("wouldExcludeCount") or 0),
            },
        },
    )
    _touch_task(task_id, status="ok", ms=duration, hits=stats["hits"], watermark=new_wm)
    _invalidate(kind)
    try:
        from services.evidence import auto_submit
        auto_submit(
            "inspect", run_id,
            summary=f"巡检批次 {run_id} 命中 {stats['hits']} 条（新增 {stats['newHits']}）",
            occurred_at=_now_str(),
        )
        if kind in ("ts_snapshot", "ts_summary"):
            snaps = dao_base.query(
                "SELECT snapshot_key FROM jac_ts_anomaly_snapshot "
                "WHERE run_id = %s AND verdict NOT IN ('normal', 'unknown') "
                "ORDER BY window_stop_ms DESC LIMIT 200",
                [run_id],
            ) or []
            for snap in snaps:
                key = _text(snap.get("snapshot_key"))
                if key:
                    auto_submit("ts", key, summary=f"时序异常快照 {key[:12]}")
    except Exception as exc:  # noqa: BLE001 - 存证失败不影响巡检
        logger.warning("巡检结果自动上链失败（不影响巡检）：%s", exc)
    logger.info(
        "巡检执行完成 | task=%s kind=%s run_id=%s status=ok scanned=%s hits=%d "
        "new=%d resolved=%d pushed=%d violations=%d duration_ms=%d",
        task_id, kind, run_id, res.get("scanned"), stats["hits"],
        stats["newHits"], stats["resolved"], stats["pushed"], written, duration,
    )

    return {
        "taskId": task_id,
        "kind": kind,
        "runId": run_id,
        "status": "ok",
        "scanned": int(res.get("scanned") or 0),
        "hits": stats["hits"],
        "newHits": stats["newHits"],
        "resolved": stats["resolved"],
        "pushed": stats["pushed"],
        "violationsWritten": written,
        "durationMs": duration,
        "watermark": fmt_time(new_wm) if new_wm else None,
        "note": res.get("note") or "",
        "levels": _level_counts(findings),
        "snapshot": snapshot_meta,
    }


def _touch_task(task_id: str, *, status: str, ms: int, hits: int, watermark: Any) -> None:
    """回写计划的"最近一次执行"摘要（前端列表直接展示）。"""
    dao_base.execute(
        "UPDATE jac_inspect_task SET last_run_at=%s, last_status=%s, last_ms=%s, "
        "last_hits=%s, last_watermark=%s WHERE task_id=%s",
        [_now_str(), status, int(ms), int(hits), watermark if watermark else None, task_id],
    )


def _log_finding_items(
    kind: str,
    findings: Sequence[dict[str, Any]],
    *,
    task_id: str,
    run_id: str | None,
    limit: int = 50,
) -> None:
    """逐条打印命中明细：设备号 / 设备名 / 产线 / 工位号 / 指标 / 值 / 阈值。

    批次汇总只能回答“命中多少条”，事后追故障日志需要“哪台设备、哪个工位、
    哪个参数、什么时候”。``limit`` 之后只给条数，避免一次刷屏上万行。
    """
    for item in list(findings)[:limit]:
        payload = item.get("payload") or {}
        device = (
            _text(payload.get("equipment")) or _text(payload.get("deviceCode"))
            or _text(payload.get("rw")) or _text(payload.get("code"))
            or _text(item.get("subject")) or "-"
        )
        name = _text(payload.get("name")) or _text(payload.get("deviceName")) or ""
        line = _text(payload.get("line")) or _text(payload.get("lineName")) or ""
        station = (
            _text(payload.get("station")) or _text(payload.get("area"))
            or _text(payload.get("areaName")) or ""
        )
        extra = ""
        if _text(item.get("kind")) in ("spc", "cpk"):
            extra = f" point={payload.get('pointId') or item.get('subject')}"
        elif _text(item.get("kind")) == "supplier_spc":
            extra = (
                f" material={payload.get('materialNo') or '-'}"
                f" batch={payload.get('batchNo') or '-'}"
            )
        logger.info(
            "巡检命中明细 | task=%s run_id=%s kind=%s level=%s device=%s name=%s "
            "line=%s station=%s metric=%s value=%s threshold=%s rule=%s "
            "occurred=%s title=%s%s",
            task_id, run_id or "-", kind, item.get("level"), device or "-",
            name or "-", line or "-", station or "-", item.get("metric") or "-",
            item.get("value"), item.get("threshold"), item.get("rule_code") or "-",
            item.get("occurred_at") or "-", item.get("title"), extra,
        )
    if len(findings) > limit:
        logger.info(
            "巡检命中明细已截断 | task=%s run_id=%s kind=%s shown=%d total=%d",
            task_id, run_id or "-", kind, limit, len(findings),
        )


def _level_counts(findings: Iterable[dict[str, Any]]) -> dict[str, int]:
    out = {lvl: 0 for lvl in LEVELS}
    for f in findings:
        lvl = _text(f.get("level"))
        if lvl in out:
            out[lvl] += 1
    return out


def run_all(
    *,
    trigger_mode: str = "manual",
    write: bool = True,
    kinds: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """跑全部（或指定类型的）启用计划；单任务异常不影响其它。"""
    wanted = {k for k in (kinds or []) if k}
    results: list[dict[str, Any]] = []
    for task in list_tasks(enabled_only=True):
        if wanted and task["kind"] not in wanted:
            continue
        try:
            results.append(run_task(task["taskId"], trigger_mode=trigger_mode, write=write))
        except Exception as exc:  # noqa: BLE001
            logger.exception("巡检任务异常 | %s", task["taskId"])
            results.append({
                "taskId": task["taskId"], "kind": task["kind"], "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            })
    return results


def dry_run(kinds: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """只算不写（``tools/inspect_cli.py --dry-run`` 用）。"""
    return run_all(trigger_mode="manual", write=False, kinds=kinds)


# ============================================================
# 批次 / 告警查询
# ============================================================
def _run_row(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "runId": _text(raw.get("run_id")),
        "taskId": _text(raw.get("task_id")),
        "kind": _text(raw.get("kind")),
        "kindName": KINDS.get(_text(raw.get("kind")), _text(raw.get("kind"))),
        "triggerMode": _text(raw.get("trigger_mode")),
        "scheduledAt": fmt_time(raw.get("scheduled_at")),
        "startedAt": fmt_time(raw.get("started_at")),
        "finishedAt": fmt_time(raw.get("finished_at")),
        "durationMs": int(raw.get("duration_ms") or 0),
        "status": _text(raw.get("status")),
        "scanned": int(raw.get("scanned") or 0),
        "hits": int(raw.get("hits") or 0),
        "newHits": int(raw.get("new_hits") or 0),
        "errorText": _text(raw.get("error_text")) or None,
        "meta": _json(raw.get("meta"), {}),
    }


def list_runs(
    *,
    task_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    exclude_task_ids: Sequence[str] | None = None,
    keep_failed: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """批次列表（新→旧）。

    Args:
        exclude_task_ids: 要折叠掉的高频计划（前端按 cron 间隔判定后传入）。
        keep_failed: 折叠时仍保留这些计划的 ``failed`` 批次（折叠为压噪，不是藏事故）。
    """
    page_no, size = normalize_page(page, page_size)
    where: list[str] = []
    args: list[Any] = []
    if _text(task_id):
        where.append("task_id = %s")
        args.append(_text(task_id))
    if _text(kind):
        where.append("kind = %s")
        args.append(_text(kind))
    if _text(status):
        where.append("status = %s")
        args.append(_text(status))
    excluded = [
        _text(x) for x in (exclude_task_ids or []) if _text(x)
    ]
    # 去重保序，并限制 IN 的规模（占位符数量随参数增长，太长的 SQL 不划算）
    excluded = list(dict.fromkeys(excluded))[:50]
    if excluded and not _text(task_id):
        marks = ", ".join(["%s"] * len(excluded))
        if keep_failed:
            where.append(f"(task_id NOT IN ({marks}) OR status = 'failed')")
        else:
            where.append(f"task_id NOT IN ({marks})")
        args.extend(excluded)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    rows, total = dao_base.paginate(
        f"SELECT * FROM jac_inspect_run{clause} ORDER BY started_at DESC, id DESC",
        args, page=page_no, page_size=size,
    )
    return [_run_row(r) for r in rows], total


def _alarm_row(raw: dict[str, Any]) -> dict[str, Any]:
    payload = _json(raw.get("payload"), {})
    kind = _text(raw.get("kind"))
    subject = _text(raw.get("subject"))
    rw_no = _text(raw.get("rw_no")) or None
    meta: dict[str, Any] = {}
    if kind in ("spc", "cpk"):
        try:
            from services import points as points_service

            meta = points_service.get_point(subject) or {}
        except Exception:  # noqa: BLE001
            meta = {}
    status = _text(raw.get("status"))
    mute_until = fmt_time(raw.get("mute_until"))
    return {
        "id": _text(raw.get("alarm_id")),
        "alarmId": _text(raw.get("alarm_id")),
        "kind": kind,
        "kindName": KINDS.get(kind) or _EXTRA_KIND_NAMES.get(kind) or kind,
        "level": _text(raw.get("level")),
        "source": _text(raw.get("source")),
        "title": _text(raw.get("title")),
        "detail": _text(raw.get("detail")),
        "subject": subject,
        "point": subject if kind in ("spc", "cpk") else None,
        "part": meta.get("part"),
        "station": meta.get("station"),
        "tool": meta.get("tool"),
        "metric": _text(raw.get("metric")),
        "value": _num(raw.get("value")),
        "threshold": _num(raw.get("threshold")),
        "ruleCode": _text(raw.get("rule_code")) or None,
        "ruleName": _text(raw.get("rule_name")) or None,
        "time": fmt_time(raw.get("last_seen_at")),
        "firstSeen": fmt_time(raw.get("first_seen_at")),
        "lastSeen": fmt_time(raw.get("last_seen_at")),
        "occurCount": int(raw.get("occur_count") or 0),
        "missCount": int(raw.get("miss_count") or 0),
        "status": status,
        "muted": status == STATUS_MUTED and bool(mute_until),
        "muteUntil": mute_until,
        "ackBy": _text(raw.get("ack_by")) or None,
        "ackNote": _text(raw.get("ack_note")) or None,
        "ackAt": fmt_time(raw.get("ack_at")),
        "rw": rw_no,
        "closedAt": fmt_time(raw.get("closed_at")),
        "runId": _text(raw.get("run_id")) or None,
        "payload": payload,
        # 与既有报警弹窗（AlarmModal.vue）对齐的三个子对象
        "rootCause": {
            "dim": "SPC判异" if kind == "spc" else KINDS.get(kind, kind),
            "certainty": "已观测" if kind in ("spc", "equipment", "rectify") else "推断",
            "supplier": payload.get("name") if kind == "supplier" else None,
            "cause": _text(raw.get("rule_name")) or _text(raw.get("source")),
            "evidence": _text(raw.get("detail")),
        },
        "trace": None,
        "action": {
            "rw": rw_no,
            "dept": None,
            "measure": None,
            "result": None,
            "closed": status == STATUS_CLOSED,
        } if rw_no else None,
    }


def list_alarms(
    *,
    kind: str | None = None,
    level: str | None = None,
    status: str | None = None,
    subject: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """告警实例列表（新→旧）。"""
    page_no, size = normalize_page(page, page_size)
    where: list[str] = []
    args: list[Any] = []
    if _text(kind):
        where.append("kind = %s")
        args.append(_text(kind))
    if _text(level):
        where.append("level = %s")
        args.append(_text(level))
    if _text(status):
        where.append("status = %s")
        args.append(_text(status))
    if _text(subject):
        where.append("subject = %s")
        args.append(_text(subject))
    if _text(keyword):
        # 派单号（rw_no）与告警号也要能搜到，否则「按工单查告警」走不通
        where.append(
            "(title LIKE %s OR detail LIKE %s OR subject LIKE %s "
            " OR rw_no LIKE %s OR alarm_id LIKE %s)"
        )
        like = f"%{_text(keyword)}%"
        args.extend([like, like, like, like, like])
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    rows, total = dao_base.paginate(
        f"SELECT {_ALARM_COLS} FROM jac_alarm_event{clause} ORDER BY last_seen_at DESC, id DESC",
        args, page=page_no, page_size=size,
    )
    return [_alarm_row(r) for r in rows], total


def get_alarm(alarm_id: str) -> dict[str, Any] | None:
    raw = dao_base.query_one(
        f"SELECT {_ALARM_COLS} FROM jac_alarm_event WHERE alarm_id = %s", [_text(alarm_id)],
    )
    return _alarm_row(raw) if raw else None


def all_alarm_rows(limit: int = 500) -> list[dict[str, Any]]:
    """全部告警实例（映射后，新→旧），供 ``/api/v1/alarm/list`` 合并展示。"""
    rows = dao_base.query(
        f"SELECT {_ALARM_COLS} FROM jac_alarm_event ORDER BY last_seen_at DESC, id DESC",
        limit=max(1, int(limit)),
    )
    return [_alarm_row(r) for r in rows]


#: 报警中心的 ``source``（文案）→ 巡检 ``kind``
_ADOPT_KIND: dict[str, str] = {
    "SPC判异": "spc",
    "缺陷": "spc",
    "预测维护": "equipment",
    "能力不足": "cpk",
    "整改超期": "rectify",
    "供应商风险": "supplier",
}


def adopt_alarm(alarm: dict[str, Any], *, operator: str = "系统") -> dict[str, Any]:
    """把「报警中心里有、``jac_alarm_event`` 里没有」的历史报警**收养**为告警实例。

    为什么必须有这一步：报警中心的两类行（``ALM-S*`` 剧本 / ``ALM-B*`` 事件）是
    ``poc_ground_truth`` + ``mes_spc_event`` **推导**出来的只读展示，从未落库，
    所以对它们调 ``ack`` / ``dispatch`` 等于往空气里写。

    收养是**幂等**的：按 ``alarm_id`` 判断，已存在直接返回现有实例。之后的
    ``/alarm/{id}/ack|dispatch`` 就有真实的行可以更新，``/alarm/list`` 也会把
    两池合成一条（状态取实例那份，见 ``services.alarm.all_alarms``）。
    """
    alarm_id = _text(alarm.get("id") or alarm.get("alarmId"))
    if not alarm_id:
        from core.api_errors import bad_param

        raise bad_param("报警缺少 id，无法确认 / 派单")

    existing = dao_base.query_one(
        f"SELECT {_ALARM_COLS} FROM jac_alarm_event WHERE alarm_id = %s", [alarm_id],
    )
    if existing:
        return _alarm_row(existing)

    level = _text(alarm.get("level"))
    if level not in LEVELS:
        level = "预警"
    source = _text(alarm.get("source")) or "SPC判异"
    subject = _text(alarm.get("point") or alarm.get("equipment") or alarm.get("subject"))
    seen = fmt_time(alarm.get("time")) or _now_str()
    payload = {
        "adopted": True,
        "origin": _text(alarm.get("kind")) or None,
        "eventId": _text(alarm.get("eventId")) or None,
        "gtId": _text(alarm.get("gtId")) or None,
        "adoptedBy": _text(operator) or "系统",
        "adoptedAt": _now_str(),
    }
    fingerprint = hashlib.sha1(
        f"adopt|{alarm_id}".encode("utf-8"), usedforsecurity=False
    ).hexdigest()
    try:
        dao_base.execute(
            "INSERT INTO jac_alarm_event (alarm_id, fingerprint, kind, level, source, "
            "subject, title, detail, rule_code, rule_name, metric, value, threshold, "
            "first_seen_at, last_seen_at, occur_count, status, payload) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s)",
            [
                alarm_id,
                fingerprint,
                _ADOPT_KIND.get(source, "spc"),
                level,
                source,
                subject[:64],
                (_text(alarm.get("title")) or alarm_id)[:255],
                (_text(alarm.get("detail")) or _text(alarm.get("disposition"))
                 or "由报警中心历史报警收养生成的告警实例")[:1024],
                (_text(alarm.get("ruleCode")) or "")[:8],
                (_text(alarm.get("ruleName")) or "")[:64],
                (_text(alarm.get("metric")) or "")[:32],
                alarm.get("value"),
                alarm.get("threshold"),
                seen,
                seen,
                STATUS_NEW,
                json.dumps(payload, ensure_ascii=False),
            ],
        )
    except Exception:  # noqa: BLE001 - 并发收养撞 uk_alarm_id 时回读即可
        row = dao_base.query_one(
            f"SELECT {_ALARM_COLS} FROM jac_alarm_event WHERE alarm_id = %s", [alarm_id],
        )
        if row is None:
            raise
        return _alarm_row(row)
    clear_all()
    return get_alarm(alarm_id) or {}


def alarm_stats() -> dict[str, Any]:
    """告警计数（按状态 / 等级 / 类型）。"""
    rows = dao_base.query(
        "SELECT kind, level, status, COUNT(*) AS n, MAX(last_seen_at) AS latest "
        "FROM jac_alarm_event GROUP BY kind, level, status",
        limit=500,
    )
    by_status = {s: 0 for s in STATUSES}
    by_level = {lvl: 0 for lvl in LEVELS}
    by_kind = {k: 0 for k in KINDS}
    total = 0
    latest: str | None = None
    for row in rows:
        n = int(row.get("n") or 0)
        total += n
        st = _text(row.get("status"))
        by_status[st] = by_status.get(st, 0) + n
        lvl = _text(row.get("level"))
        by_level[lvl] = by_level.get(lvl, 0) + n
        kd = _text(row.get("kind"))
        by_kind[kd] = by_kind.get(kd, 0) + n
        stamp = fmt_time(row.get("latest"))
        if stamp and (latest is None or stamp > latest):
            latest = stamp
    return {
        "total": total,
        "byStatus": by_status,
        "byLevel": by_level,
        "byKind": by_kind,
        "pending": by_status.get(STATUS_NEW, 0),
        "latestSeen": latest,
        "generatedAt": _now_str(),
    }


# ============================================================
# 闭环动作
# ============================================================
def _require_alarm(alarm_id: str) -> dict[str, Any]:
    raw = dao_base.query_one(
        f"SELECT {_ALARM_COLS} FROM jac_alarm_event WHERE alarm_id = %s", [_text(alarm_id)],
    )
    if raw is None:
        from core.api_errors import not_found

        raise not_found(f"告警 {alarm_id} 不存在")
    return raw


def ack_alarm(alarm_id: str, *, operator: str, note: str = "") -> dict[str, Any]:
    """确认告警（同时把静默清掉）。"""
    _require_alarm(alarm_id)
    dao_base.execute(
        "UPDATE jac_alarm_event SET status=%s, ack_by=%s, ack_note=%s, ack_at=%s, "
        "mute_until=NULL WHERE alarm_id=%s",
        [STATUS_ACKED, _text(operator) or "未知", _text(note)[:500] or None,
         _now_str(), _text(alarm_id)],
    )
    clear_all()
    return get_alarm(alarm_id) or {}


def mute_alarm(alarm_id: str, *, operator: str, minutes: int = 60,
               note: str = "") -> dict[str, Any]:
    """静默 N 分钟（期间不再出现在"待处理"里）。"""
    _require_alarm(alarm_id)
    # 注意：不能用 ``minutes or 60`` —— 0 是合法的"立即"值，会被 or 吞成 60 分钟
    span = max(1, min(int(60 if minutes is None else minutes), 60 * 24 * 30))
    until = (now() + timedelta(minutes=span)).strftime("%Y-%m-%d %H:%M:%S")
    dao_base.execute(
        "UPDATE jac_alarm_event SET status=%s, ack_by=%s, ack_note=%s, ack_at=%s, "
        "mute_until=%s WHERE alarm_id=%s",
        [STATUS_MUTED, _text(operator) or "未知",
         (_text(note) or f"静默 {span} 分钟")[:500], _now_str(), until, _text(alarm_id)],
    )
    clear_all()
    return get_alarm(alarm_id) or {}


def close_alarm(alarm_id: str, *, operator: str, note: str = "") -> dict[str, Any]:
    """人工闭环（SPC 这类"历史已发生"告警只能人工关）。"""
    _require_alarm(alarm_id)
    dao_base.execute(
        "UPDATE jac_alarm_event SET status=%s, closed_at=%s, ack_by=%s, ack_note=%s, "
        "ack_at=COALESCE(ack_at, %s), mute_until=NULL WHERE alarm_id=%s",
        [STATUS_CLOSED, _now_str(), _text(operator) or "未知",
         _text(note)[:500] or None, _now_str(), _text(alarm_id)],
    )
    clear_all()
    return get_alarm(alarm_id) or {}


def _next_rw_no(alarm_id: str) -> str:
    """派单号：``RW-INS-<告警指纹前 8 位>``，天然唯一且可反查来源。"""
    suffix = hashlib.sha1(
        _text(alarm_id).encode("utf-8"), usedforsecurity=False
    ).hexdigest()[:8].upper()
    return f"RW-INS-{suffix}"


def dispatch_alarm(
    alarm_id: str,
    *,
    operator: str,
    dept: str,
    person: str = "",
    measure: str = "",
    plan_finish: str | None = None,
) -> dict[str, Any]:
    """派单：写 ``jac_rectify_ticket`` 并把告警置为"已派单"。

    走归档库而不是 MES 的 ``mes_rectify_order`` —— MES 库本服务只读。
    整改中心已经 UNION 了 ``jac_rectify_ticket``，所以派出去的工单
    会立刻出现在 ``/api/v1/rectify/list`` 里，不需要额外同步。
    """
    raw = _require_alarm(alarm_id)
    if _text(raw.get("status")) == STATUS_CLOSED:
        from core.api_errors import bad_param

        raise bad_param("已闭环的告警不能再次派单", detail={"alarmId": alarm_id})
    if _text(raw.get("kind")) == "rectify":
        from core.api_errors import bad_param  # noqa: PLC0415

        # 整改超期告警由既有工单派生，派单只能回链原工单，绝不新建整改单（防止自循环）。
        payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
        target_rw = _text(raw.get("subject")) or _text(payload.get("rw"))
        try:
            from services import rectify as rectify_service  # noqa: PLC0415
            hit = rectify_service.detail(target_rw) if target_rw else None
        except Exception:  # noqa: BLE001
            hit = None
        if not hit:
            raise bad_param(
                "整改超期告警未关联到既有整改工单，不能生成自循环新工单",
                detail={"alarmId": alarm_id, "rw": target_rw or None},
            )
        dao_base.execute(
            "UPDATE jac_alarm_event SET status=%s, rw_no=%s WHERE alarm_id=%s",
            [STATUS_DISPATCHED, target_rw, _text(alarm_id)],
        )
        clear_all()
        return {"alarm": get_alarm(alarm_id), "rwNo": target_rw}
    rw_no = _text(raw.get("rw_no")) or _next_rw_no(alarm_id)
    plan = _text(plan_finish) or (now() + timedelta(days=3)).strftime("%Y-%m-%d")
    dao_base.upsert(
        "jac_rectify_ticket",
        {
            "rw_no": rw_no,
            "source": _text(raw.get("source")) or KINDS.get(_text(raw.get("kind")), "巡检"),
            "problem_desc": _text(raw.get("title"))[:500],
            "resp_dept": _text(dept) or "质量部",
            "resp_person": _text(person),  # NOT NULL 列，不能用 None
            "create_time": _now_str(),
            "measure": _text(measure) or _text(raw.get("detail"))[:500] or None,
            "plan_finish": plan,
            # 必须落在 services.rectify.STATUSES 里，否则整改中心的
            # status 过滤器与 byStatus 统计都会漏掉这张单
            "status": "待处理",
            "feedback_kb": "否",
            "link_type": "alarm",
            "link_ref": _text(alarm_id),
        },
        update_columns=["resp_dept", "resp_person", "measure", "plan_finish"],
    )
    dao_base.execute(
        "UPDATE jac_alarm_event SET status=%s, rw_no=%s WHERE alarm_id=%s",
        [STATUS_DISPATCHED, rw_no, _text(alarm_id)],
    )
    dao_base.execute(
        "INSERT INTO jac_rectify_event (rw_no, at, action, actor, note) "
        "VALUES (%s, %s, %s, %s, %s)",
        [rw_no, _now_str(), "created", _text(operator) or "系统",
         f"由巡检告警 {alarm_id} 派单生成，责任部门 {_text(dept) or '质量部'}"],
    )
    clear_all()
    try:
        from services.evidence import auto_submit
        auto_submit("rectify", rw_no, summary=f"告警 {alarm_id} 派单生成整改工单 {rw_no}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("派单自动上链失败（不影响业务）：%s", exc)
    return {"alarm": get_alarm(alarm_id), "rwNo": rw_no}


# ============================================================
# 总览
# ============================================================
def overview() -> dict[str, Any]:
    """巡检中心顶部指标 + 最近/下次执行 + 24h 命中。"""
    tasks = list_tasks()
    enabled = [t for t in tasks if t["enabled"]]
    stats = alarm_stats()

    last_run = dao_base.query_one(
        "SELECT * FROM jac_inspect_run ORDER BY started_at DESC, id DESC"
    )
    upcoming = sorted(
        (t for t in enabled if t.get("nextRunAt")), key=lambda t: t["nextRunAt"] or "",
    )
    next_task = upcoming[0] if upcoming else None

    since = (now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    hits_24h = int(dao_base.scalar(
        "SELECT COALESCE(SUM(hits), 0) FROM jac_inspect_run WHERE started_at >= %s",
        [since], 0,
    ) or 0)
    new_24h = int(dao_base.scalar(
        "SELECT COALESCE(SUM(new_hits), 0) FROM jac_inspect_run WHERE started_at >= %s",
        [since], 0,
    ) or 0)
    runs_24h = int(dao_base.scalar(
        "SELECT COUNT(*) FROM jac_inspect_run WHERE started_at >= %s", [since], 0,
    ) or 0)
    failed_24h = int(dao_base.scalar(
        "SELECT COUNT(*) FROM jac_inspect_run WHERE started_at >= %s AND status = 'failed'",
        [since], 0,
    ) or 0)

    # 近 7 天命中趋势（按天聚合，前端画折线）
    # 说明：DATE_SUB(CURDATE(), INTERVAL 6 DAY) 在 M 兼容库里**是能跑的**
    # （探针 dt_04 PASS）。这里仍然让 Python 算起始日，是为了同时满足
    # A/PG 兼容库（那边不认 DATE_SUB/CURDATE）；DATE() 同理换成标准
    # CAST(... AS DATE)。属于「更严格的公共子集」，不是兼容性缺陷。
    days: list[dict[str, Any]] = []
    since_day = (now() - timedelta(days=6)).strftime("%Y-%m-%d")
    rows = dao_base.query(
        "SELECT CAST(started_at AS DATE) AS d, SUM(hits) AS hits, "
        "SUM(new_hits) AS new_hits, COUNT(*) AS runs FROM jac_inspect_run "
        "WHERE started_at >= %s "
        "GROUP BY CAST(started_at AS DATE) ORDER BY d",
        [since_day],
        limit=30,
    )
    by_day = {fmt_time(r.get("d"))[:10]: r for r in rows}
    today = now()
    for offset in range(6, -1, -1):
        day = (today - timedelta(days=offset)).strftime("%Y-%m-%d")
        row = by_day.get(day) or {}
        days.append({
            "date": day,
            "hits": int(row.get("hits") or 0),
            "newHits": int(row.get("new_hits") or 0),
            "runs": int(row.get("runs") or 0),
        })

    return {
        "taskTotal": len(tasks),
        "taskEnabled": len(enabled),
        "lastRun": _run_row(last_run) if last_run else None,
        "nextRun": {
            "taskId": next_task["taskId"],
            "name": next_task["name"],
            "kind": next_task["kind"],
            "at": next_task["nextRunAt"],
        } if next_task else None,
        "runs24h": runs_24h,
        "failed24h": failed_24h,
        "hits24h": hits_24h,
        "newHits24h": new_24h,
        "alarms": stats,
        "pending": stats["pending"],
        "trend": days,
        "serverTime": _now_str(),
        "timezone": "Asia/Shanghai",
    }
