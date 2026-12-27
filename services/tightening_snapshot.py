# -*- coding: utf-8 -*-
"""services.tightening_snapshot —— ToolsNet 本地身份/结果快照与增量同步。

TS-04 的核心落点：
* 身份快照：枪 → 业务标识 / 最近控制器 / IP / 额定扭矩；
* 结果快照：只同步 `scope_defaults.serials` 白名单工具的近期记录，带 Job/程序/控制器/IP；
* 程序限值快照：供本地计算规格限，不再每屏访问 ToolsNet；
* 同步只走 `tightening_gateway`，默认每 5 分钟增量拉取，首次按时间窗回填。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Iterable, Sequence

from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now, parse_time
from services import tightening_gateway as gw

logger = logging.getLogger("jac_s800.tightening_snapshot")

ROOT = Path(__file__).resolve().parents[1]
LIMITS_FILE = ROOT / "conf" / "tightening_limits.json"

__all__ = [
    "snapshot_mode",
    "has_snapshot",
    "has_serial",
    "local_window",
    "snapshot_tools",
    "identity_for",
    "label_of",
    "result_rows",
    "detail_page",
    "stats_values",
    "program_limits",
    "tool_capacity",
    "sync_all",
    "backfill",
    "prune",
]


# ============================================================
# 配置
# ============================================================
def _limits_cfg() -> dict[str, Any]:
    try:
        with LIMITS_FILE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def scope_serials() -> list[str]:
    raw = ((_limits_cfg().get("scope_defaults") or {}).get("serials") or [])
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def snapshot_mode() -> str:
    raw = (os.environ.get("JAC_TOOLSNET_SNAPSHOT_MODE") or "").strip().lower()
    if raw in ("auto", "snapshot", "live"):
        return raw
    raw = str(gw.policy().get("snapshotMode") or "auto").strip().lower()
    return raw if raw in ("auto", "snapshot", "live") else "auto"


def _live_fallback() -> bool:
    return bool(gw.policy().get("liveFallback", True)) and snapshot_mode() != "snapshot"


# ============================================================
# 快照读取
# ============================================================
def has_snapshot() -> bool:
    try:
        return int(dao_base.scalar(
            "SELECT COUNT(*) FROM jac_tightening_result_snapshot", default=0
        ) or 0) > 0
    except Exception:  # noqa: BLE001
        return False


def has_serial(serial: str) -> bool:
    key = str(serial or "").strip()
    if not key:
        return False
    try:
        row = dao_base.query_one(
            "SELECT 1 AS hit FROM jac_tightening_result_snapshot WHERE serial=%s LIMIT 1",
            [key],
        )
        return bool(row)
    except Exception:  # noqa: BLE001
        return False


def local_window() -> dict[str, Any] | None:
    try:
        row = dao_base.query_one(
            "SELECT MIN(result_ts) AS mn, MAX(result_ts) AS mx, COUNT(*) AS n "
            "FROM jac_tightening_result_snapshot"
        ) or {}
    except Exception:  # noqa: BLE001
        return None
    if not row.get("mx"):
        return None
    return {
        "min": fmt_time(row.get("mn")),
        "max": fmt_time(row.get("mx")),
        "count": int(row.get("n") or 0),
        "defaultHours": int((_limits_cfg().get("series") or {}).get("defaultHours") or 24),
        "anchor": "max(result_ts)",
        "source": "snapshot",
    }


def _identity_dto(row: dict[str, Any]) -> dict[str, Any]:
    serial = str(row.get("serial") or "")
    ip = str(row.get("ip") or "")
    unit = str(row.get("unit_name") or "")
    ident = str(row.get("tool_identifier") or "")
    name = str(row.get("tool_name") or "")
    if ip and unit:
        primary = f"{ip} · {unit}"
    elif ip:
        primary = ip
    elif ident:
        primary = ident
    elif unit:
        primary = unit
    else:
        primary = serial
    return {
        "serial": serial,
        "ip": ip,
        "unitName": unit,
        "toolIdentifier": ident,
        "toolName": name,
        "maxTorque": None if row.get("max_torque") is None else round(float(row["max_torque"]), 3),
        "primaryLabel": primary,
        "secondaryLabel": f"SN {serial}" if serial else "",
        "lastTs": fmt_time(row.get("last_result_ts")),
        "label": primary,
    }


def snapshot_tools() -> list[dict[str, Any]]:
    try:
        rows = dao_base.query(
            "SELECT i.*, c.n AS n, "
            "       (SELECT rs.job_no FROM jac_tightening_result_snapshot rs "
            "        WHERE rs.serial=i.serial ORDER BY rs.result_ts DESC, rs.result_id DESC LIMIT 1) AS latest_job_no "
            "FROM jac_tightening_identity_snapshot i "
            "LEFT JOIN (SELECT serial, COUNT(*) AS n, MAX(result_ts) AS mx "
            "           FROM jac_tightening_result_snapshot GROUP BY serial) c "
            "ON c.serial=i.serial ORDER BY COALESCE(c.n,0) DESC, i.serial ASC",
            limit=500,
        )
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in rows:
        dto = _identity_dto(r)
        dto["name"] = str(r.get("tool_name") or r.get("tool_identifier") or dto["serial"])
        dto["n"] = int(r.get("n") or 0)
        dto["lastTs"] = fmt_time(r.get("mx")) or dto.get("lastTs")
        dto["latestJobNo"] = str(r.get("latest_job_no") or "")
        out.append(dto)
    return out


def identity_for(serial: str) -> dict[str, Any] | None:
    key = str(serial or "").strip()
    if not key:
        return None
    try:
        row = dao_base.query_one(
            "SELECT * FROM jac_tightening_identity_snapshot WHERE serial=%s", [key]
        )
    except Exception:  # noqa: BLE001
        return None
    return _identity_dto(row) if row else None


def identity_map() -> dict[str, dict[str, Any]]:
    return {d["serial"]: d for d in snapshot_tools()}


def label_of(serial: str) -> str:
    ident = identity_for(serial)
    return ident["primaryLabel"] if ident else str(serial or "")


def result_rows(serial: str, start: Any, end: Any, limit: int | None = None) -> list[dict[str, Any]]:
    """按时间升序返回快照结果；内部先取最近 N 条再反转，与源库语义一致。"""
    lim = int(limit or 20000)
    sql = (
        "SELECT * FROM ("
        "  SELECT result_id AS rid, result_ts AS ts, torque, angle, rundown, "
        "         status_const AS statusConst, unit_name AS unitName, ip, "
        "         job_no AS jobNo, job_sequence AS jobSequence, job_start_at AS jobStart, "
        "         program_id AS programId, program_identifier AS programIdentifier, "
        "         program_name AS programName, program_number AS programNumber, "
        "         bolt_number AS boltNumber, bolt_name AS boltName, position_name AS positionName "
        "  FROM jac_tightening_result_snapshot "
        "  WHERE serial=%s AND result_ts>=%s AND result_ts<=%s "
        "  ORDER BY result_ts DESC, result_id DESC LIMIT %s"
        ") recent ORDER BY ts ASC, rid ASC"
    )
    try:
        return dao_base.query(sql, [str(serial), parse_time(start), parse_time(end), lim])
    except Exception:  # noqa: BLE001
        logger.warning("读取拧紧结果快照失败 | serial=%s", serial, exc_info=True)
        return []


def detail_page(
    serial: str,
    start: Any,
    end: Any,
    status_key: str,
    ok: Sequence[str],
    nok: Sequence[str],
    page: int,
    size: int,
) -> tuple[list[dict[str, Any]], int]:
    where = ["serial=%s", "result_ts>=%s", "result_ts<=%s"]
    params: list[Any] = [str(serial), parse_time(start), parse_time(end)]
    if status_key == "ok" and ok:
        marks = ",".join(["%s"] * len(ok))
        where.append(f"status_const IN ({marks})")
        params.extend(ok)
    elif status_key == "nok" and nok:
        marks = ",".join(["%s"] * len(nok))
        where.append(f"status_const IN ({marks})")
        params.extend(nok)
    clause = " AND ".join(where)
    total = int(dao_base.scalar(
        f"SELECT COUNT(*) FROM jac_tightening_result_snapshot WHERE {clause}", params, 0
    ) or 0)
    offset = max(0, (int(page) - 1) * int(size))
    rows = dao_base.query(
        "SELECT result_id AS id, result_ts AS ts, serial, "
        "       torque, angle, rundown, status_const AS statusConst, "
        "       unit_name AS unitName, ip, job_no AS jobNo, job_sequence AS jobSequence, "
        "       program_id AS programId, program_identifier AS programIdentifier, "
        "       program_name AS programName, program_number AS programNumber, "
        "       bolt_number AS boltNumber, bolt_name AS boltName, position_name AS positionName "
        "FROM jac_tightening_result_snapshot "
        f"WHERE {clause} ORDER BY result_ts DESC, result_id DESC LIMIT %s OFFSET %s",
        params + [int(size), offset],
    )
    return rows, total


def stats_values(serial: str, start: Any, end: Any, metric: str) -> list[dict[str, Any]]:
    field = {"torque": "torque", "angle": "angle", "rundown": "rundown"}.get(metric)
    if not field:
        return []
    try:
        return dao_base.query(
            f"SELECT result_ts AS ts, {field} AS value, status_const AS statusConst "
            "FROM jac_tightening_result_snapshot "
            "WHERE serial=%s AND result_ts>=%s AND result_ts<=%s "
            f"AND {field} IS NOT NULL ORDER BY result_ts ASC, result_id ASC",
            [str(serial), parse_time(start), parse_time(end)],
        )
    except Exception:  # noqa: BLE001
        return []


def program_limits(
    serial: str,
    type_ids: Sequence[int],
    start: Any,
    end: Any,
) -> dict[str, Any] | None:
    """本地快照中的 Program 限值加权均值；无快照/无数据返回 None。"""
    if not type_ids or not has_serial(serial):
        return None
    marks = ",".join(["%s"] * len(type_ids))
    sql = (
        "SELECT COUNT(*) AS n, "
        "       SUM(CASE WHEN pl.program_id IS NULL THEN 0 ELSE 1 END) AS nWithLimit, "
        "       AVG(pl.limit_low) AS lsl, AVG(pl.limit_high) AS usl, "
        "       AVG(pl.param_value) AS target, COUNT(DISTINCT rs.program_id) AS programs "
        "FROM jac_tightening_result_snapshot rs "
        "LEFT JOIN jac_tightening_program_limit_snapshot pl "
        "  ON pl.program_id=rs.program_id AND pl.param_type_id IN (" + marks + ") "
        "WHERE rs.serial=%s AND rs.result_ts>=%s AND rs.result_ts<=%s"
    )
    row = dao_base.query_one(
        sql, [*type_ids, str(serial), parse_time(start), parse_time(end)]
    ) or {}
    return {
        "n": int(row.get("n") or 0),
        "nWithLimit": int(row.get("nWithLimit") or 0),
        "lsl": None if row.get("lsl") is None else float(row["lsl"]),
        "usl": None if row.get("usl") is None else float(row["usl"]),
        "target": None if row.get("target") is None else float(row["target"]),
        "programs": int(row.get("programs") or 0),
    }


def tool_capacity(serial: str) -> float | None:
    ident = identity_for(serial)
    return None if not ident or ident.get("maxTorque") is None else float(ident["maxTorque"])


# ============================================================
# 同步
# ============================================================
def _src_rows(sql: str, params: Sequence[Any], *, template: str, serial: str = "") -> list[dict[str, Any]]:
    return gw.query_all(
        sql, tuple(params), caller="tightening_sync", template=template, serial=serial
    ) or []


def _upsert_many(table: str, rows: Sequence[dict[str, Any]], keys: Sequence[str]) -> int:
    if not rows:
        return 0
    cols = list(rows[0].keys())
    update = [c for c in cols if c not in keys]
    marks = ", ".join(["%s"] * len(cols))
    upd_sql = ", ".join(f"`{c}`=VALUES(`{c}`)" for c in update)
    sql = (
        f"INSERT INTO `{table}` ({', '.join(f'`{c}`' for c in cols)}) "
        f"VALUES ({marks})"
        + (f" ON DUPLICATE KEY UPDATE {upd_sql}" if upd_sql else "")
    )
    with dao_base.transaction() as cur:
        cur.executemany(sql, [[r[c] for c in cols] for r in rows])
    return len(rows)


def _sync_identity(serial: str) -> dict[str, Any] | None:
    tool = gw.query_one(
        "SELECT TOP 1 tl.ID AS tool_id, tl.SerialNumber AS serial, "
        "       tl.Identifier AS tool_identifier, tl.MaxTorque AS max_torque "
        "FROM ACDC.Tool tl WHERE tl.SerialNumber = ?",
        (serial,),
        caller="tightening_sync", template="identity.tool", serial=serial,
    ) or {}
    if not tool:
        return None
    latest = gw.query_one(
        "SELECT TOP 1 r.UnitID AS unit_id, u.Name AS unit_name, u.IPAddress AS ip, "
        "       r.ResultDateTime AS last_result_ts "
        "FROM ACDC.Result r "
        "JOIN ACDC.ResultToTool rtt ON rtt.ResultID = r.ID "
        "JOIN ACDC.Tool tl ON tl.ID = rtt.ToolID "
        "LEFT JOIN ACDC.Unit u ON u.ID = r.UnitID "
        "WHERE tl.SerialNumber = ? ORDER BY r.ResultDateTime DESC",
        (serial,),
        caller="tightening_sync", template="identity.latest_result", serial=serial,
    ) or {}
    if not latest.get("ip") and not latest.get("unit_name"):
        fallback = gw.query_one(
            "SELECT TOP 1 u.Name AS unit_name, u.IPAddress AS ip "
            "FROM ACDC.Tool tl JOIN ACDC.ToolToUnit ttu ON ttu.ToolID = tl.ID "
            "LEFT JOIN ACDC.Unit u ON u.ID = ttu.UnitID "
            "WHERE tl.SerialNumber = ? ORDER BY ttu.ValidFromDateTime DESC",
            (serial,),
            caller="tightening_sync", template="identity.tool_unit", serial=serial,
        ) or {}
        latest.update(fallback)
    row = {
        "serial": serial,
        "tool_id": tool.get("tool_id"),
        "tool_identifier": str(tool.get("tool_identifier") or ""),
        "tool_name": str(tool.get("tool_identifier") or ""),
        "max_torque": tool.get("max_torque"),
        "unit_id": latest.get("unit_id"),
        "unit_name": str(latest.get("unit_name") or "").strip(),
        "ip": str(latest.get("ip") or "").strip(),
        "last_result_ts": parse_time(latest.get("last_result_ts")),
        "updated_at": now(),
    }
    _upsert_many("jac_tightening_identity_snapshot", [row], ["serial"])
    return row


def _sync_result_batch(serial: str, last_id: int, cutoff, batch: int) -> list[dict[str, Any]]:
    sql = (
        "SELECT TOP (?) r.ID AS rid, r.ResultDateTime AS ts, "
        "       rt.FinalTorque AS torque, rt.FinalAngle AS angle, rt.RundownAngle AS rundown, "
        "       ISNULL(st.LanguageConstant, '') AS statusConst, "
        "       r.JobResultID AS direct_job_id, jr.ID AS job_id, "
        "       jr.JobResultIdentifier AS job_no, jr.SequenceNumber AS job_seq, "
        "       jr.JobStartTime AS job_start, "
        "       p.ID AS program_id, p.ProgramIdentifier AS program_identifier, "
        "       p.Name AS program_name, p.Number AS program_number, "
        "       r.UnitID AS unit_id, u.Name AS unit_name, u.IPAddress AS ip, "
        "       r.BoltNumber AS bolt_number, r.BoltName AS bolt_name, pos.Name AS position_name "
        "FROM ACDC.Result r "
        "JOIN ACDC.ResultToTool rtt ON rtt.ResultID = r.ID "
        "JOIN ACDC.Tool tl ON tl.ID = rtt.ToolID "
        "LEFT JOIN ACDC.ResultTightening rt ON rt.ResultID = r.ID "
        "LEFT JOIN ACDC.ResultStatusType st ON st.ID = r.ResultStatusTypeID "
        "LEFT JOIN ACDC.ResultToJobResult r2j ON r2j.ResultID = r.ID "
        "LEFT JOIN ACDC.JobResult jr ON jr.ID = COALESCE(r.JobResultID, r2j.JobResultID) "
        "LEFT JOIN ACDC.Program p ON p.ID = COALESCE(jr.ProgramID, r.ProgramID) "
        "LEFT JOIN ACDC.Unit u ON u.ID = r.UnitID "
        "LEFT JOIN ACDC.Position pos ON pos.ID = r.PositionID "
        "WHERE tl.SerialNumber = ? AND r.ID > ? AND r.ResultDateTime >= ? "
        "ORDER BY r.ID ASC"
    )
    rows = gw.query(
        sql, (int(batch), serial, int(last_id), cutoff),
        limit=int(batch), caller="tightening_sync", template="results.incremental",
        serial=serial, allow_live=True,
    ) or []
    out = []
    for r in rows:
        job_no = str(r.get("job_no") or "").strip()
        if not job_no and r.get("job_seq") is not None:
            job_no = str(r["job_seq"])
        out.append({
            "result_id": int(r["rid"]),
            "serial": serial,
            "result_ts": parse_time(r.get("ts")),
            "torque": r.get("torque"),
            "angle": r.get("angle"),
            "rundown": r.get("rundown"),
            "status_const": str(r.get("statusConst") or ""),
            "unit_id": r.get("unit_id"),
            "unit_name": str(r.get("unit_name") or "").strip(),
            "ip": str(r.get("ip") or "").strip(),
            "job_result_id": r.get("job_id"),
            "job_no": job_no[:128],
            "job_sequence": r.get("job_seq"),
            "job_start_at": parse_time(r.get("job_start")),
            "program_id": r.get("program_id"),
            "program_identifier": str(r.get("program_identifier") or "")[:255],
            "program_name": str(r.get("program_name") or "")[:255],
            "program_number": str(r.get("program_number") or "")[:64],
            "bolt_number": r.get("bolt_number"),
            "bolt_name": str(r.get("bolt_name") or "")[:128],
            "position_name": str(r.get("position_name") or "")[:128],
            "synced_at": now(),
        })
    return out


def _sync_program_limits() -> int:
    rows = dao_base.query(
        "SELECT DISTINCT program_id FROM jac_tightening_result_snapshot "
        "WHERE program_id IS NOT NULL ORDER BY program_id",
        limit=5000,
    )
    ids = [int(r["program_id"]) for r in rows if r.get("program_id") is not None]
    if not ids:
        return 0
    type_ids = [1, 2, 8]
    total = 0
    for i in range(0, len(ids), 150):
        chunk = ids[i:i + 150]
        marks = ",".join(["?"] * len(chunk))
        tmarks = ",".join(["?"] * len(type_ids))
        sql = (
            "SELECT ProgramID AS program_id, ProgramParameterTypeID AS param_type_id, "
            "       AVG(LimitLow) AS limit_low, AVG(LimitHigh) AS limit_high, "
            "       AVG(ParameterValue) AS param_value "
            "FROM ACDC.ProgramParameter "
            f"WHERE ProgramID IN ({marks}) AND ProgramParameterTypeID IN ({tmarks}) "
            "GROUP BY ProgramID, ProgramParameterTypeID"
        )
        src = _src_rows(sql, [*chunk, *type_ids], template="program_limits")
        out = [{
            "program_id": r.get("program_id"),
            "param_type_id": r.get("param_type_id"),
            "limit_low": r.get("limit_low"),
            "limit_high": r.get("limit_high"),
            "param_value": r.get("param_value"),
            "synced_at": now(),
        } for r in src]
        total += _upsert_many(
            "jac_tightening_program_limit_snapshot", out,
            ["program_id", "param_type_id"],
        )
    return total


def prune(days: int | None = None) -> int:
    keep = int(days or gw.policy().get("snapshotDays") or 30)
    from datetime import timedelta
    cutoff = now() - timedelta(days=max(1, keep))
    try:
        return int(dao_base.execute(
            "DELETE FROM jac_tightening_result_snapshot WHERE result_ts < %s", [cutoff]
        ) or 0)
    except Exception:  # noqa: BLE001
        return 0


def _acquire_sync_lease(seconds: int = 600) -> bool:
    """多 worker 下只允许一个同步者；租约过期自动接管。"""
    from datetime import timedelta
    at = now()
    until = at + timedelta(seconds=seconds)
    try:
        with dao_base.transaction() as cur:
            cur.execute(
                "SELECT lease_until FROM jac_tightening_sync_state WHERE name='result_sync' FOR UPDATE"
            )
            row = cur.fetchone()
            if isinstance(row, dict) and row.get("lease_until"):
                cur_until = parse_time(row.get("lease_until"))
                if cur_until and cur_until > at:
                    return False
            if isinstance(row, dict):
                cur.execute(
                    "UPDATE jac_tightening_sync_state SET lease_until=%s, last_started_at=%s, "
                    "updated_at=%s WHERE name='result_sync'",
                    (until, at, at),
                )
            else:
                cur.execute(
                    "INSERT INTO jac_tightening_sync_state "
                    "(name, lease_until, last_started_at, updated_at) VALUES "
                    "('result_sync', %s, %s, %s)",
                    (until, at, at),
                )
        return True
    except Exception:  # noqa: BLE001 - 租约表异常时退化为当前进程自己执行
        return True


def _finish_sync_lease(result: str, *, ok: bool = True) -> None:
    at = now()
    try:
        dao_base.execute(
            "UPDATE jac_tightening_sync_state SET lease_until=NULL, last_finished_at=%s, "
            "last_result=%s, updated_at=%s WHERE name='result_sync'",
            (at, (result or "")[:500], at),
        )
    except Exception:  # noqa: BLE001
        pass


def sync_all(*, serials: Sequence[str] | None = None, initial: bool = False,
             max_batches: int = 20, days_override: int | None = None) -> dict[str, Any]:
    """增量同步身份 + 结果 + 程序限值；多 worker 场景由外层 scheduler 租约保护。"""
    if not gw.policy().get("syncEnabled", True):
        return {"enabled": False, "serials": 0, "rows": 0}
    interval = max(60, int(gw.policy().get("syncIntervalSeconds") or 300))
    if not _acquire_sync_lease(seconds=interval * 2):
        return {"enabled": True, "skipped": True, "reason": "lease_held",
                "serials": 0, "rows": 0}
    try:
        return _sync_all_locked(serials=serials, max_batches=max_batches,
                                days_override=days_override)
    except Exception as exc:
        _finish_sync_lease(f"error:{type(exc).__name__}: {exc}", ok=False)
        raise


def _sync_all_locked(*, serials: Sequence[str] | None = None,
                     max_batches: int = 20, days_override: int | None = None) -> dict[str, Any]:
    scope = list(serials or scope_serials())
    if not scope:
        _finish_sync_lease("empty_scope")
        return {"enabled": True, "serials": 0, "rows": 0}
    pol = gw.policy()
    batch = max(100, min(int(pol.get("syncBatchRows") or 5000), 20000))
    days = max(1, int(days_override or pol.get("snapshotDays") or 30))
    from datetime import timedelta

    cutoff = now() - timedelta(days=days)
    total_rows = 0
    identities = 0
    for serial in scope:
        try:
            if _sync_identity(serial):
                identities += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("同步拧紧身份失败 | serial=%s err=%s", serial, exc)
            continue
        last_id = int(dao_base.scalar(
            "SELECT COALESCE(MAX(result_id), 0) FROM jac_tightening_result_snapshot WHERE serial=%s",
            [serial], 0,
        ) or 0)
        if last_id == 0:
            # 首次按数据最大时间往前推 snapshotDays，避免误拉全历史。
            try:
                mx = gw.query_one(
                    "SELECT MAX(ResultDateTime) AS mx FROM ACDC.Result WHERE ResultDateTime >= ?",
                    (cutoff,),
                    caller="tightening_sync", template="results.cutoff",
                ) or {}
                cutoff = parse_time(mx.get("mx")) - timedelta(days=days) if mx.get("mx") else cutoff
            except Exception:  # noqa: BLE001
                pass
        for _ in range(max_batches):
            try:
                rows = _sync_result_batch(serial, last_id, cutoff, batch)
            except Exception as exc:  # noqa: BLE001
                logger.warning("同步拧紧结果失败 | serial=%s err=%s", serial, exc)
                break
            if not rows:
                break
            _upsert_many("jac_tightening_result_snapshot", rows, ["result_id"])
            total_rows += len(rows)
            last_id = max(int(r["result_id"]) for r in rows)
            if len(rows) < batch:
                break
    try:
        _sync_program_limits()
    except Exception as exc:  # noqa: BLE001
        logger.warning("同步拧紧程序限值失败 | err=%s", exc)
    pruned = prune(days_override or days)
    result = {"enabled": True, "serials": len(scope), "identities": identities,
              "rows": total_rows, "pruned": pruned, "at": fmt_time(now())}
    _finish_sync_lease(json.dumps(result, ensure_ascii=False))
    return result


def backfill(*, days: int | None = None, serials: Sequence[str] | None = None) -> dict[str, Any]:
    """管理员手动回填（可扩时间窗），仍经过网关预算。"""
    return sync_all(serials=serials, initial=True, days_override=days)
