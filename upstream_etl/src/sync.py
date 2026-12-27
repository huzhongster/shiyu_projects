"""采集主流程：水位窗口、分页入库、去重丢弃、游标与运行记录。"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import date, datetime, time as dtime, timedelta
from typing import Any

from . import db

logger = logging.getLogger("upstream_etl.sync")

DT_FMT = "%Y-%m-%d %H:%M:%S"
DATE_FMT = "%Y-%m-%d"
TABLE_INTERNAL_COLUMNS = {"local_etl_time"}
_TS_LIKE_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2})?(\.\d+)?)?")


def _clip(text: Any, limit: int = 900) -> str:
    s = str(text)
    return s if len(s) <= limit else s[:limit] + "..."


def _has_per_api_token(api_key: str) -> bool:
    import os

    return bool(os.environ.get(f"JAC_UPSTREAM_TOKEN_{api_key.upper()}"))


def parse_dt(value: Any, time_format: str = "datetime") -> datetime:
    """解析命令行传入的时间字符串。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, dtime.min)
    text = str(value).strip()
    for fmt in (DT_FMT, "%Y-%m-%dT%H:%M:%S", DATE_FMT):
        try:
            dt = datetime.strptime(text, fmt)
            if fmt == DATE_FMT and time_format != "date":
                return dt
            return dt
        except ValueError:
            continue
    raise ValueError(f"无法解析时间：{value!r}，支持 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS")


def compute_window(
    time_format: str,
    last_end: datetime | None,
    now: datetime,
    overlap_minutes: int,
    backfill_days: int,
) -> dict[str, Any]:
    """根据水位计算本次调用时间区间。

    - datetime 接口：start = 上次 end - 回看分钟（首次 = now - 回补天数），end = now
    - date 接口：按自然日；start = 上次 end 的日期 - 1 天（有回看时），end = 今天
    """
    if time_format == "date":
        end_date = now.date()
        if last_end is not None:
            last_date = last_end.date() if isinstance(last_end, datetime) else last_end
            start_date = last_date - timedelta(days=1 if overlap_minutes > 0 else 0)
        else:
            start_date = end_date - timedelta(days=max(1, backfill_days))
        if start_date > end_date:
            start_date = end_date
        start_dt = datetime.combine(start_date, dtime.min)
        end_dt = datetime.combine(end_date, dtime(23, 59, 59))
        return {
            "start_dt": start_dt,
            "end_dt": end_dt,
            "start_str": start_dt.strftime(DATE_FMT),
            "end_str": end_dt.strftime(DATE_FMT),
            "cursor_end": end_dt,
        }

    end_dt = now.replace(microsecond=0)
    overlap = timedelta(minutes=max(0, overlap_minutes))
    if last_end is not None:
        start_dt = last_end - overlap
    else:
        start_dt = end_dt - timedelta(days=max(0, backfill_days))
    if start_dt >= end_dt:
        start_dt = end_dt - timedelta(minutes=max(1, overlap_minutes))
    return {
        "start_dt": start_dt,
        "end_dt": end_dt,
        "start_str": start_dt.strftime(DT_FMT),
        "end_str": end_dt.strftime(DT_FMT),
        "cursor_end": end_dt,
    }


def build_window(
    api: dict[str, Any],
    last_end: datetime | None,
    now: datetime,
    cfg,
    start: Any = None,
    end: Any = None,
) -> dict[str, Any]:
    """计算窗口；传入 start/end 时以手动区间为准。"""
    time_format = api.get("time_format", "datetime")
    if start is None and end is None:
        return compute_window(
            time_format, last_end, now, cfg.overlap_minutes, cfg.initial_backfill_days
        )
    if start is None or end is None:
        raise ValueError("--start 与 --end 必须同时提供")
    start_dt = parse_dt(start, time_format)
    end_dt = parse_dt(end, time_format)
    if end_dt < start_dt:
        raise ValueError(f"结束时间早于开始时间：{start} ~ {end}")
    if time_format == "date":
        start_dt = datetime.combine(start_dt.date(), dtime.min)
        end_dt = datetime.combine(end_dt.date(), dtime(23, 59, 59))
        return {
            "start_dt": start_dt,
            "end_dt": end_dt,
            "start_str": start_dt.strftime(DATE_FMT),
            "end_str": end_dt.strftime(DATE_FMT),
            "cursor_end": end_dt,
        }
    return {
        "start_dt": start_dt,
        "end_dt": end_dt,
        "start_str": start_dt.strftime(DT_FMT),
        "end_str": end_dt.strftime(DT_FMT),
        "cursor_end": end_dt,
    }


def _log_field_alignment(api_key: str, table: str, columns: list[str], row: dict[str, Any]) -> None:
    """首次入库前对比接口返回记录字段与数据库表字段，定位字段名不一致问题。"""
    api_fields = [str(k) for k in row.keys()]
    col_set = set(columns)
    api_set = set(api_fields)
    extra = [f for f in api_fields if f not in col_set]
    missing = [c for c in columns if c not in api_set and c not in TABLE_INTERNAL_COLUMNS]
    logger.info(
        "[字段对齐] api=%s table=%s 接口字段数=%d 表字段数=%d 匹配数=%d 匹配字段=%s",
        api_key, table, len(api_fields), len(columns), len(api_set & col_set),
        [f for f in api_fields if f in col_set],
    )
    if extra:
        samples = {f: _clip(row.get(f), 80) for f in extra[:30]}
        logger.warning(
            "[字段不一致-接口多出] api=%s table=%s 接口返回但表中不存在(入库忽略)字段=%s 示例=%s",
            api_key, table, extra, json.dumps(samples, ensure_ascii=False, default=str),
        )
    if missing:
        logger.warning(
            "[字段不一致-接口缺少] api=%s table=%s 表中存在但接口首页未返回(入库为NULL)字段=%s",
            api_key, table, missing,
        )
    # 名称写法近似（大小写/下划线不同）的字段单独提示，便于修正建表语句
    normalized_cols = {c.lower().replace("_", ""): c for c in columns}
    for f in api_fields:
        if f in col_set:
            continue
        matched = normalized_cols.get(f.lower().replace("_", ""))
        if matched:
            logger.warning(
                "[字段不一致-疑似同名字段] api=%s table=%s 接口字段=%s ≈ 表中字段=%s（仅大小写/下划线不同，入库会忽略接口值）",
                api_key, table, f, matched,
            )


def _warn_once(warned: set[tuple[str, str]], kind: str, column: str, message: str, *args: Any) -> None:
    key = (kind, column)
    if key in warned:
        return
    warned.add(key)
    logger.warning(message, *args)


def _normalize_value(
    value: Any,
    data_type: str,
    *,
    api_key: str = "",
    column: str = "",
    warned: set[tuple[str, str]] | None = None,
) -> Any:
    if warned is None:
        warned = set()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        value = 1 if value else 0
    dt_l = (data_type or "").lower()
    is_temporal = "timestamp" in dt_l or dt_l == "date"
    if value == "" and is_temporal:
        return None
    if value is None:
        return None
    if any(k in dt_l for k in ("int", "numeric", "double", "real", "decimal")):
        if isinstance(value, (int, float)):
            return value
        text = str(value).strip()
        if text == "":
            return None
        try:
            num = float(text)
            return int(num) if num.is_integer() and "int" in dt_l else num
        except ValueError:
            _warn_once(
                warned, "numeric", column,
                "[入库-字段值异常] api=%s 数值字段 column=%s type=%s value=%r 无法解析，置为 NULL",
                api_key, column, data_type, text,
            )
            return None
    if is_temporal and isinstance(value, str):
        text = value.strip()
        if not _TS_LIKE_RE.match(text):
            _warn_once(
                warned, "temporal", column,
                "[入库-字段值异常] api=%s 时间字段 column=%s type=%s value=%r 非标准日期格式，可能入库失败",
                api_key, column, data_type, text,
            )
        elif dt_l == "date" and len(text) > 10:
            _warn_once(
                warned, "date_has_time", column,
                "[入库-字段值提示] api=%s DATE 字段 column=%s value=%r 含时间部分，建议确认表字段类型",
                api_key, column, text,
            )
    return value


def _persist_page(
    conn,
    table: str,
    columns: list[str],
    type_map: dict[str, str],
    rows: list[dict[str, Any]],
    now: datetime,
    chunk_size: int,
    *,
    api_key: str = "",
    warned: set[tuple[str, str]] | None = None,
) -> tuple[int, int, int]:
    """单页去重入库：重复/页内重复/无主键行丢弃，仅插入缺失行。返回 (fetched, inserted, duplicated)。"""
    fetched = len(rows)
    if warned is None:
        warned = set()
    cur = conn.cursor()
    try:
        prepared: list[tuple[int, dict[str, Any]]] = []
        seen: set[int] = set()
        dup = 0
        for row in rows:
            raw_id = row.get("id")
            try:
                rid = int(raw_id)
            except (TypeError, ValueError):
                _warn_once(
                    warned, "missing_id", "id",
                    "[入库] api=%s 记录缺少有效主键 id，丢弃 row=%s",
                    api_key, _clip(row, 200),
                )
                dup += 1
                continue
            if rid in seen:
                dup += 1
                continue
            seen.add(rid)
            prepared.append((rid, row))

        existing = db.existing_ids(cur, table, [rid for rid, _ in prepared])
        if prepared:
            logger.info(
                "[入库去重] api=%s table=%s 本页有效记录=%d 库中已存在=%d 待插入=%d",
                api_key, table, len(prepared), len(existing), len(prepared) - len(existing),
            )
        to_insert: list[list[Any]] = []
        local_idx = columns.index("local_etl_time") if "local_etl_time" in columns else None
        for rid, row in prepared:  # noqa: B007
            if rid in existing:
                dup += 1
                continue
            values = [
                _normalize_value(
                    row.get(col), type_map.get(col, ""),
                    api_key=api_key, column=col, warned=warned,
                )
                for col in columns
            ]
            if local_idx is not None:
                values[local_idx] = now
            to_insert.append(values)

        if to_insert:
            db.insert_rows(cur, table, columns, to_insert, chunk_size, api_key=api_key)
            logger.info(
                "[入库完成] api=%s table=%s inserted=%d duplicated=%d chunk_size=%d",
                api_key, table, len(to_insert), dup, chunk_size,
            )
        conn.commit()
        return fetched, len(to_insert), dup
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def _read_cursor(conn, api_key: str) -> datetime | None:
    cur = conn.cursor()
    try:
        cur.execute("SELECT last_end_time FROM etl_sync_cursor WHERE api_key = %s", (api_key,))
        row = cur.fetchone()
        if not row or row[0] is None:
            return None
        return row[0]
    finally:
        cur.close()


def _write_cursor(conn, api_key: str, cursor_end: datetime, now: datetime) -> None:
    cur = conn.cursor()
    try:
        cur.execute("UPDATE etl_sync_cursor SET last_end_time = %s, last_success_time = %s, updated_time = %s WHERE api_key = %s",
                    (cursor_end, now, now, api_key))
        if getattr(cur, "rowcount", 0) == 0:
            cur.execute(
                "INSERT INTO etl_sync_cursor (api_key, last_end_time, last_success_time, updated_time) VALUES (%s, %s, %s, %s)",
                (api_key, cursor_end, now, now),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def _insert_run(conn, run_row: dict[str, Any]) -> None:
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO etl_sync_run (run_id, batch_id, api_key, api_name, table_name, window_start, window_end, "
            "pages, fetched, inserted, duplicated, status, error_msg, elapsed_ms, started_time, finished_time) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                run_row["run_id"], run_row["batch_id"], run_row["api_key"], run_row["api_name"],
                run_row["table_name"], run_row["window_start"], run_row["window_end"],
                run_row.get("pages", 0), run_row.get("fetched", 0), run_row.get("inserted", 0),
                run_row.get("duplicated", 0), run_row["status"], run_row.get("error_msg"),
                run_row.get("elapsed_ms"), run_row["started_time"], run_row.get("finished_time"),
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()


def _finish_run(conn, run_row: dict[str, Any]) -> None:
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE etl_sync_run SET window_start=%s, window_end=%s, pages=%s, fetched=%s, inserted=%s, "
            "duplicated=%s, status=%s, error_msg=%s, elapsed_ms=%s, finished_time=%s WHERE run_id=%s",
            (
                run_row["window_start"], run_row["window_end"], run_row["pages"], run_row["fetched"],
                run_row["inserted"], run_row["duplicated"], run_row["status"], run_row.get("error_msg"),
                run_row["elapsed_ms"], run_row["finished_time"], run_row["run_id"],
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("[运行记录] 写入失败 run_id=%s", run_row.get("run_id"))
    finally:
        cur.close()


def sync_api(
    conn,
    cfg,
    client,
    api: dict[str, Any],
    now: datetime | None = None,
    *,
    batch_id: str | None = None,
    start: Any = None,
    end: Any = None,
    token: str | None = None,
) -> dict[str, Any]:
    """同步单个接口；单接口失败不影响其他接口。"""
    now = (now or datetime.now()).replace(microsecond=0)
    batch_id = batch_id or now.strftime("%Y%m%d%H%M%S")
    api_key = api["key"]
    table = api["table"]
    started = time.monotonic()
    run_id = f"{api_key}-{now.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"

    result: dict[str, Any] = {
        "key": api_key,
        "name": api.get("name", api_key),
        "table": table,
        "status": "FAILED",
        "run_id": run_id,
        "window_start": None,
        "window_end": None,
        "pages": 0,
        "fetched": 0,
        "inserted": 0,
        "duplicated": 0,
        "error": None,
        "elapsed_ms": 0,
    }
    run_row: dict[str, Any] = {
        "run_id": run_id,
        "batch_id": batch_id,
        "api_key": api_key,
        "api_name": api.get("name", api_key),
        "table_name": table,
        "window_start": now,
        "window_end": now,
        "pages": 0,
        "fetched": 0,
        "inserted": 0,
        "duplicated": 0,
        "status": "RUNNING",
        "error_msg": None,
        "elapsed_ms": None,
        "started_time": now,
        "finished_time": None,
    }

    try:
        # 读取表结构与水位
        cur = conn.cursor()
        try:
            meta = db.table_column_meta(cur, cfg.schema, table)
        finally:
            cur.close()
        if not meta:
            raise RuntimeError(f"目标表不存在或无字段：{cfg.schema}.{table}，请先执行建表脚本")
        columns = [name for name, _ in meta]
        type_map = dict(meta)
        if "id" not in columns:
            raise RuntimeError(f"目标表缺少主键列 id：{table}")
        logger.info(
            "[表结构] api=%s table=%s 字段数=%d 字段=%s",
            api_key, table, len(columns), columns,
        )
        if "local_etl_time" not in columns:
            logger.warning("[表结构] table=%s 缺少 local_etl_time 字段，将不记录采集时间", table)

        last_end = _read_cursor(conn, api_key)
        window = build_window(api, last_end, now, cfg, start=start, end=end)
        run_row["window_start"] = window["start_dt"]
        run_row["window_end"] = window["end_dt"]
        result["window_start"] = window["start_str"]
        result["window_end"] = window["end_str"]
        logger.info(
            "[接口开始] api=%s table=%s run_id=%s 上次水位=%s 本次窗口=%s ~ %s path=%s",
            api_key, table, run_id, last_end, window["start_str"], window["end_str"], api.get("path"),
        )
        _insert_run(conn, run_row)

        if token is None:
            token = cfg.token_for(api)
        logger.info(
            "[鉴权] api=%s token来源=%s token长度=%d",
            api_key,
            f"JAC_UPSTREAM_TOKEN_{api_key.upper()}" if _has_per_api_token(api_key) else api.get("token_env", ""),
            len(token or ""),
        )

        counters = {"pages": 0, "fetched": 0, "inserted": 0, "duplicated": 0}
        warned: set[tuple[str, str]] = set()
        field_checked = {"done": False}

        def on_page(page_no: int, rows: list[dict[str, Any]]) -> None:
            if not field_checked["done"] and rows:
                field_checked["done"] = True
                _log_field_alignment(api_key, table, columns, rows[0])
            fetched, inserted, duplicated = _persist_page(
                conn, table, columns, type_map, rows, now, cfg.insert_chunk_size,
                api_key=api_key, warned=warned,
            )
            counters["pages"] += 1
            counters["fetched"] += fetched
            counters["inserted"] += inserted
            counters["duplicated"] += duplicated
            logger.info(
                "[分页入库] api=%s page=%d fetched=%d inserted=%d duplicated=%d",
                api_key, page_no, fetched, inserted, duplicated,
            )

        pages, fetched = client.fetch_pages(
            api, token, window["start_str"], window["end_str"], on_page,
            max_pages=int(api.get("max_pages", 500)),
        )
        counters["pages"] = max(counters["pages"], pages)
        counters["fetched"] = max(counters["fetched"], fetched)

        # 推进水位（不后退）
        cursor_end = window["cursor_end"]
        if last_end is None or cursor_end > last_end:
            _write_cursor(conn, api_key, cursor_end, now)
            logger.info("[水位推进] api=%s %s -> %s", api_key, last_end, cursor_end)
        else:
            logger.info("[水位保持] api=%s 当前水位=%s 本次结束=%s 不推进", api_key, last_end, cursor_end)

        result.update(
            status="SUCCESS",
            pages=counters["pages"],
            fetched=counters["fetched"],
            inserted=counters["inserted"],
            duplicated=counters["duplicated"],
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        run_row.update(
            pages=counters["pages"],
            fetched=counters["fetched"],
            inserted=counters["inserted"],
            duplicated=counters["duplicated"],
            status="SUCCESS",
            elapsed_ms=result["elapsed_ms"],
            finished_time=datetime.now().replace(microsecond=0),
        )
        _finish_run(conn, run_row)
        logger.info(
            "[接口完成] api=%s window=%s~%s pages=%d fetched=%d inserted=%d duplicated=%d elapsed_ms=%d",
            api_key, window["start_str"], window["end_str"], result["pages"], result["fetched"],
            result["inserted"], result["duplicated"], result["elapsed_ms"],
        )
        return result

    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        err = _clip(exc, cfg.max_error_len)
        result["error"] = err
        result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        run_row.update(
            status="FAILED",
            error_msg=err,
            elapsed_ms=result["elapsed_ms"],
            finished_time=datetime.now().replace(microsecond=0),
        )
        try:
            _finish_run(conn, run_row)
        except Exception:
            pass
        logger.error(
            "[接口失败] api=%s window=%s~%s error=%s elapsed_ms=%d（水位不推进）",
            api_key, result.get("window_start"), result.get("window_end"), err, result["elapsed_ms"],
        )
        return result


def run_sync(
    conn,
    cfg,
    client,
    apis: list[dict[str, Any]],
    now: datetime | None = None,
    *,
    batch_id: str | None = None,
    start: Any = None,
    end: Any = None,
) -> list[dict[str, Any]]:
    """顺序同步多个接口，单接口失败隔离。"""
    now = (now or datetime.now()).replace(microsecond=0)
    batch_id = batch_id or now.strftime("%Y%m%d%H%M%S")
    results: list[dict[str, Any]] = []
    for api in apis:
        try:
            res = sync_api(conn, cfg, client, api, now, batch_id=batch_id, start=start, end=end)
        except Exception as exc:  # 兜底：sync_api 理论上已捕获
            logger.exception("[接口异常] api=%s", api.get("key"))
            res = {
                "key": api.get("key"), "name": api.get("name"), "table": api.get("table"),
                "status": "FAILED", "error": _clip(exc, cfg.max_error_len),
                "pages": 0, "fetched": 0, "inserted": 0, "duplicated": 0, "elapsed_ms": 0,
            }
        results.append(res)
    return results
