# -*- coding: utf-8 -*-
"""供应商画像指标实时钻取（ODS 原始明细查询，只读）。

设计要点
--------
* **口径与快照一致**：来料 4 项指标的计算全部复用 ``supplier_profile_rules``
  （与 ``upstream_etl/profile/metrics.py`` 同口径），不良明细按自身日期窗口取数
  后用 ``fb_id`` 关联检验主表；供应商身份用与上游相同的 ``SupplierResolver``
  解析（而不是简单 SQL ``supplier_code = ?``），并保持学习顺序：
  inspections → process_param refs → reject refs → quality_issue。
* **字段完整**：返回的每一行都是 ODS 表原始字段（原样保留列顺序），额外上下文
  只挂在 ``_drilldown`` 下，不覆盖、不删减任何原始列。
* **数据量保护**：单表读取上限沿用权重配置 ``limits.max_rows_per_table``；
  超限/缺表/查询失败以 warnings 形式透出，不抛 500。
* **导出**：CSV 带 UTF-8 BOM，原始列在前，``_drilldown_*`` 追溯列在后；文件名
  同时提供中文名与 ASCII 回退名。

本模块不写数据库，也不依赖 ``upstream_etl/`` 目录（Docker 运行镜像不拷贝它）。
"""
from __future__ import annotations

import base64
import csv
import io
import json
import logging
import math
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable

from core.api_errors import bad_param, bad_time_range
from dao import base as dao
from services import supplier_profile_metrics as live_metrics
from services import supplier_profile_rules as rules

logger = logging.getLogger("jac_s800.supplier_profile_detail")

__all__ = [
    "DATASET_SPECS",
    "METRIC_ALIASES",
    "MAX_PAGE_SIZE",
    "MAX_EXPORT_ROWS",
    "summary",
    "records",
    "export_csv",
]

INCOMING_KEYS = (
    "iqc_pass_rate",
    "iqc_ppm",
    "iqc_critical_cnt",
    "iqc_repeat_rate",
)

DATASET_SPECS: dict[str, dict[str, Any]] = {
    "inspection": {
        "table": "ods_qms_incoming_inspection",
        "label": "来料检验主表",
        "dateRule": "COALESCE(inspector_date, created_time)",
        "supportedMetrics": ["all", "pass_rate", "ppm", "critical", "repeat"],
        "supportsLevel": True,
        "supportsNg": True,
    },
    "badness": {
        "table": "ods_qms_incoming_badness",
        "label": "来料不良明细",
        "dateRule": "COALESCE(bad_entry_time, created_time)",
        "supportedMetrics": ["all", "pass_rate", "ppm", "critical", "repeat"],
        "supportsLevel": True,
        "supportsNg": True,
    },
    "reject": {
        "table": "ods_qms_reject_disposition",
        "label": "不合格品处置单",
        "dateRule": "COALESCE(checkout_data, created_time)",
        "supportedMetrics": [
            "all", "critical", "repeat",
            "chg_cnt", "chg_material_cnt", "claim_cnt", "claim_amount",
        ],
        "supportsLevel": True,
        "supportsNg": False,
    },
    "quality_issue": {
        "table": "ods_srm_quality_issue",
        "label": "质量改进问题单",
        "dateRule": "COALESCE(issue_date, create_time)",
        "supportedMetrics": [
            "all", "rw_close_rate", "rw_overdue",
            "rw_8d_ontime_rate", "rw_recurrence", "claim_amount",
        ],
        "supportsLevel": False,
        "supportsNg": False,
    },
    "process_param": {
        "table": "ods_srm_process_param",
        "label": "过程参数主表",
        "dateRule": "COALESCE(check_date, create_time)",
        "supportedMetrics": ["all"],
        "supportsLevel": False,
        "supportsNg": False,
    },
    "process_detail": {
        "table": "ods_srm_process_param_detail",
        "label": "过程参数明细",
        "dateRule": "继承主表 check_date",
        "supportedMetrics": [
            "all", "cpk_min", "spc_red", "spc_judge", "cpk_ok_pct",
        ],
        "supportsLevel": False,
        "supportsNg": False,
    },
    "delivery": {
        "table": "mes_supplier_delivery",
        "label": "交付履约记录",
        "dateRule": "CAST(actual_date AS DATE)",
        "supportedMetrics": ["all", "otd_rate", "avg_delay_days", "shortage_rate"],
        "supportsLevel": False,
        "supportsNg": False,
    },
}

DIMENSION_DATASETS: dict[str, tuple[str, ...]] = {
    "incoming": ("inspection", "badness", "reject", "quality_issue"),
    "process": ("process_detail", "process_param"),
    "delivery": ("delivery",),
    "rectify": ("quality_issue",),
    "change_claim": ("reject", "quality_issue"),
}

DATASET_ALIASES = {
    "inspection": "inspection",
    "inspections": "inspection",
    "incoming": "inspection",
    "badness": "badness",
    "defect": "badness",
    "reject": "reject",
    "reject_disposition": "reject",
    "reject_dispositions": "reject",
    "quality_issue": "quality_issue",
    "quality_issues": "quality_issue",
    "rectify": "quality_issue",
    "process_param": "process_param",
    "process_params": "process_param",
    "process_detail": "process_detail",
    "process_details": "process_detail",
    "process": "process_detail",
    "delivery": "delivery",
    "deliveries": "delivery",
}

METRIC_ALIASES = {
    "": "all",
    "all": "all",
    "pass_rate": "pass_rate",
    "iqc_pass_rate": "pass_rate",
    "ppm": "ppm",
    "iqc_ppm": "ppm",
    "critical": "critical",
    "iqc_critical_cnt": "critical",
    "repeat": "repeat",
    "iqc_repeat_rate": "repeat",
    "cpk_min": "cpk_min",
    "spc_red": "spc_red",
    "spc_judge": "spc_judge",
    "cpk_ok_pct": "cpk_ok_pct",
    "otd_rate": "otd_rate",
    "avg_delay_days": "avg_delay_days",
    "shortage_rate": "shortage_rate",
    "rw_close_rate": "rw_close_rate",
    "rw_overdue": "rw_overdue",
    "rw_8d_ontime_rate": "rw_8d_ontime_rate",
    "rw_recurrence": "rw_recurrence",
    "chg_cnt": "chg_cnt",
    "chg_material_cnt": "chg_material_cnt",
    "claim_cnt": "claim_cnt",
    "claim_amount": "claim_amount",
}

METRIC_LABELS = {
    "all": "全部",
    "pass_rate": "批次合格率",
    "ppm": "不合格 PPM",
    "critical": "致命缺陷数",
    "repeat": "重复不合格率",
    "cpk_min": "最小 Cpk",
    "spc_red": "SPC 红灯数",
    "spc_judge": "判异次数",
    "cpk_ok_pct": "Cpk 达标特性占比",
    "otd_rate": "准时交付率",
    "avg_delay_days": "平均延迟天数",
    "shortage_rate": "缺件率",
    "rw_close_rate": "闭环率",
    "rw_overdue": "超期工单数",
    "rw_8d_ontime_rate": "8D 及时率",
    "rw_recurrence": "复发次数",
    "chg_cnt": "变更/让步接收批次",
    "chg_material_cnt": "涉及物料种类",
    "claim_cnt": "退货批次",
    "claim_amount": "质量损失金额",
}

_INDICATOR_META = dict(live_metrics.INDICATOR_META)

MAX_PAGE_SIZE = 500
DEFAULT_PAGE_SIZE = 50
MAX_EXPORT_ROWS = 10000
MAX_Q_LENGTH = 200
MAX_LEVEL_LENGTH = 64

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FILENAME_SAFE_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')

_CURSOR_COLS = (
    "api_key, last_end_time, last_success_time, updated_time"
)
_RUN_COLS = (
    "api_key, api_name, table_name, status, window_end, fetched, inserted, "
    "finished_time"
)
_SNAPSHOT_TABLE = "jac_supplier_profile_snapshot"
_SNAPSHOT_COLS = (
    "snapshot_date, supplier_code, supplier_name, metrics_json, "
    "window_start, window_end, computed_at, weights_version"
)


# ============================================================
# 基础工具
# ============================================================
def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _parse_ts(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    s = str(value).strip()
    if not s:
        return None
    try:
        parsed = datetime.fromisoformat(s.replace("Z", "+00:00").replace("T", " "))
        return parsed.replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(s[:26], fmt)
        except ValueError:
            continue
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def _fmt_ts(value: Any) -> str | None:
    parsed = _parse_ts(value)
    return parsed.strftime("%Y-%m-%d %H:%M:%S") if parsed else None


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _coerce_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    if not _DATE_RE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _coerce_date_str(value: Any) -> str | None:
    parsed = _coerce_date(value)
    return parsed.isoformat() if parsed else None


def _parse_date_arg(value: Any, label: str) -> date | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if not _DATE_RE.match(text):
        raise bad_param(f"{label}格式应为 YYYY-MM-DD，收到 {value!r}")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise bad_param(f"{label}不是有效日期：{value!r}") from exc


def _ensure_snapshot_date(value: Any) -> date | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "latest":
        return None
    return _parse_date_arg(text, "快照日")


def _json_value(value: Any) -> Any:
    """把数据库值转换为严格 JSON 安全的对象（保持 None，不吞 0/False）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        if value.is_nan() or value.is_infinite():
            return None
        f = float(value)
        return int(f) if f.is_integer() and abs(f) < 1e15 else f
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, (list, tuple, set)):
        return [_json_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (int, str)):
        return value
    if isinstance(value, timedelta):
        return str(value)
    return str(value)


def _serialize_row(row: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {}
    return {str(k): _json_value(v) for k, v in row.items()}


def _flag(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        try:
            return int(value) != 0
        except (OverflowError, ValueError):
            return bool(value)
    return str(value).strip().lower() in {
        "1", "true", "y", "yes", "是", "有", "on",
    }


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"", "0", "false", "no", "off", "n"}:
            return False
        if low in {"1", "true", "yes", "on", "y"}:
            return True
        return True
    return bool(value)


def _as_int(value: Any, name: str, default: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise bad_param(f"{name} 必须为整数，收到 {value!r}") from exc


def _num_or_none(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        f = float(value)
    else:
        try:
            f = float(str(value).strip())
        except (TypeError, ValueError):
            return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def _validate_code(code: Any) -> str:
    raw = _text(code)
    if not raw:
        raise bad_param("供应商编码不能为空")
    normalized = rules.norm_code(raw)
    if not normalized:
        raise bad_param(f"供应商编码不合法：{code!r}")
    return normalized


def _resolve_dimension(value: Any) -> str:
    raw = _text(value).lower() or "incoming"
    if raw in {"change", "claim", "change_claim", "change-claim"}:
        return "change_claim"
    if raw not in live_metrics.DIMENSIONS:
        allowed = " / ".join(live_metrics.DIMENSIONS)
        raise bad_param(f"不支持的画像维度：{value!r}", hint=f"可选：{allowed}")
    return raw


def _default_dataset_for_dimension(dimension: str) -> str:
    return live_metrics.DIMENSION_DEFAULT_DATASET.get(dimension, "inspection")


def _resolve_dataset(value: Any, dimension: str = "incoming") -> str:
    raw = _text(value).lower()
    if not raw:
        raw = _default_dataset_for_dimension(dimension)
    key = DATASET_ALIASES.get(raw)
    if not key:
        allowed = " / ".join(DATASET_SPECS.keys())
        raise bad_param(f"不支持的数据集：{value!r}", hint=f"可选：{allowed}")
    allowed_for_dim = DIMENSION_DATASETS.get(dimension) or ()
    if allowed_for_dim and key not in allowed_for_dim:
        raise bad_param(
            f"数据集 {DATASET_SPECS[key]['label']} 不属于维度 {live_metrics.DIMENSION_LABELS.get(dimension, dimension)}",
            hint=f"该维度可选数据集：{' / '.join(allowed_for_dim)}",
        )
    return key


def _resolve_metric(value: Any, dataset: str) -> tuple[str, str]:
    raw = _text(value)
    canonical = METRIC_ALIASES.get(raw.lower()) or METRIC_ALIASES.get(raw)
    if not canonical:
        allowed = " / ".join(METRIC_ALIASES.keys())
        raise bad_param(f"不支持的指标筛选：{value!r}", hint=f"可选：{allowed}")
    supported = DATASET_SPECS[dataset]["supportedMetrics"]
    if canonical not in supported:
        raise bad_param(
            f"数据集 {DATASET_SPECS[dataset]['label']} 不支持指标筛选 {raw or canonical!r}",
            hint=f"可选：{' / '.join(supported)}",
        )
    return canonical, raw or canonical


def _resolve_order(value: Any) -> str:
    order = (_text(value) or "desc").lower()
    if order not in {"asc", "desc"}:
        raise bad_param(f"排序方向只支持 asc / desc，收到 {value!r}")
    return order


def _limits(weights: dict[str, Any]) -> dict[str, int]:
    raw = (weights or {}).get("limits") or {}
    try:
        max_rows = int(raw.get("max_rows_per_table") or 200000)
    except (TypeError, ValueError):
        max_rows = 200000
    try:
        in_chunk = int(raw.get("max_in_query_ids") or 500)
    except (TypeError, ValueError):
        in_chunk = 500
    return {
        "maxRowsPerTable": max(1, max_rows),
        "maxInQueryIds": max(1, in_chunk),
        "maxExportRows": MAX_EXPORT_ROWS,
    }


# ============================================================
# 数据源加载（与 upstream_etl/profile/sources.py 同样的日期谓词与上限）
# ============================================================
def _latest_etl(rows: Iterable[Any]) -> str | None:
    best: datetime | None = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in ("local_etl_time", "etl_time"):
            parsed = _parse_ts(row.get(key))
            if parsed and (best is None or parsed > best):
                best = parsed
    return best.strftime("%Y-%m-%d %H:%M:%S") if best else None


def _source_meta(
    table: str,
    rows: list[dict[str, Any]],
    *,
    status: str = "ok",
    truncated: bool = False,
    error: str | None = None,
    query_mode: str | None = None,
) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "table": table,
        "rows": len(rows),
        "status": status,
        "truncated": truncated,
        "error": error,
        "latestEtlTime": _latest_etl(rows),
    }
    if query_mode:
        meta["queryMode"] = query_mode
    return meta


def _query_window_source(
    *,
    key: str,
    label: str,
    table: str,
    date_expr: str,
    max_rows: int,
    start: str,
    end: str,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, str]]]:
    sql = (
        f"SELECT * FROM {table} "
        f"WHERE CAST({date_expr} AS DATE) BETWEEN %s AND %s "
        "ORDER BY id"
    )
    try:
        fetched = dao.query(sql, (start, end), limit=max_rows)
    except Exception as exc:  # noqa: BLE001 - 缺表/权限/连接异常降级为告警
        message = str(exc)[:300]
        logger.warning("实时明细查询失败 | source=%s table=%s err=%s", key, table, message)
        warnings = [{
            "code": f"{key}_query_failed",
            "message": f"{label}查询失败：{message}",
        }]
        return [], _source_meta(table, [], status="failed", error=message), warnings
    rows = [r for r in (fetched or []) if isinstance(r, dict)]
    truncated = len(rows) >= max_rows
    if truncated:
        rows = rows[:max_rows]
    warnings: list[dict[str, str]] = []
    if truncated:
        warnings.append({
            "code": f"{key}_truncated",
            "message": f"{label}行数达到上限 {max_rows}，结果被截断",
        })
    return rows, _source_meta(table, rows, truncated=truncated), warnings


def _query_reference_source(
    *,
    key: str,
    label: str,
    table: str,
    date_expr: str,
    max_rows: int,
    start: str,
    end: str,
    include_supplier_id: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, str]]]:
    """只取供应商身份字段（code/name，可选 supplier_id），用于复刻解析器学习。

    注意：不同 ODS 表的供应商字段不同——``ods_srm_process_param`` 有
    ``supplier_id``，而 ``ods_qms_reject_disposition`` / 来料表只有
    ``supplier_code`` + ``supplier_name``，不能统一 SELECT supplier_id，
    否则生产会报 ``Column "supplier_id" does not exist``。

    先尝试按 ``MIN(id)`` 分组以接近上游按 id 行序的 first-wins 学习顺序；若
    数据库对 GROUP BY 文本列不兼容，则退回 DISTINCT 查询。
    """
    identity_cols = ["supplier_code", "supplier_name"]
    if include_supplier_id:
        identity_cols.append("supplier_id")
    select_cols = ", ".join(identity_cols)
    not_null = " OR ".join(f"{c} IS NOT NULL" for c in identity_cols)
    grouped_sql = (
        f"SELECT {select_cols}, MIN(id) AS first_id "
        f"FROM {table} "
        f"WHERE CAST({date_expr} AS DATE) BETWEEN %s AND %s "
        f"AND ({not_null}) "
        f"GROUP BY {select_cols} "
        "ORDER BY first_id"
    )
    distinct_sql = (
        f"SELECT DISTINCT {select_cols} "
        f"FROM {table} "
        f"WHERE CAST({date_expr} AS DATE) BETWEEN %s AND %s "
        f"AND ({not_null}) "
        f"ORDER BY {select_cols}"
    )
    mode = "grouped"
    error_message = ""
    rows: list[Any] | None = None
    try:
        rows = dao.query(grouped_sql, (start, end), limit=max_rows)
    except Exception as exc:  # noqa: BLE001
        first_error = str(exc)[:300]
        logger.warning(
            "参考表分组查询失败，尝试 DISTINCT 回退 | source=%s table=%s err=%s",
            key, table, first_error,
        )
        try:
            rows = dao.query(distinct_sql, (start, end), limit=max_rows)
            mode = "distinct"
        except Exception as exc2:  # noqa: BLE001
            error_message = str(exc2)[:300]
            logger.warning(
                "参考表查询失败 | source=%s table=%s err=%s",
                key, table, error_message,
            )
            return [], _source_meta(table, [], status="failed", error=error_message), [{
                "code": f"{key}_query_failed",
                "message": f"{label}参考数据查询失败：{error_message}",
            }]
    data = [r for r in (rows or []) if isinstance(r, dict)]
    truncated = len(data) >= max_rows
    if truncated:
        data = data[:max_rows]
    warnings: list[dict[str, str]] = []
    if truncated:
        warnings.append({
            "code": f"{key}_truncated",
            "message": f"{label}参考数据达到上限 {max_rows}，结果被截断",
        })
    return (
        data,
        _source_meta(
            table, data, truncated=truncated, query_mode=mode,
            error=None,
        ),
        warnings,
    )


# ============================================================
# 快照读取 + 时间窗口
# ============================================================
def _parse_snapshot_metrics(raw: Any, code: str) -> dict[str, float | None]:
    data: Any = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            data = {}
    if not isinstance(data, dict):
        data = {}
    if "metrics" in data and isinstance(data.get("metrics"), dict) and not any(
        k in data for k in INCOMING_KEYS
    ):
        data = data["metrics"]
    # 兼容按供应商编码嵌套的结构
    if code in data and isinstance(data.get(code), dict):
        data = data[code]
    return {
        key: _num_or_none(data.get(key))
        for key in live_metrics.ALL_METRIC_KEYS
    }


def _fetch_snapshot(target: str, snapshot_date: date | None) -> dict[str, Any]:
    try:
        if snapshot_date is not None:
            rows = dao.query(
                f"SELECT {_SNAPSHOT_COLS} FROM {_SNAPSHOT_TABLE} "
                "WHERE snapshot_date = %s AND supplier_code = %s",
                (snapshot_date.isoformat(), target),
                limit=1,
            )
        else:
            rows = dao.query(
                f"SELECT {_SNAPSHOT_COLS} FROM {_SNAPSHOT_TABLE} "
                "WHERE supplier_code = %s ORDER BY snapshot_date DESC",
                (target,),
                limit=1,
            )
    except Exception as exc:  # noqa: BLE001 - 快照表未初始化/数据库异常时忽略对比
        logger.info("读取画像快照失败（忽略快照对比）: %s", str(exc)[:200])
        return {
            "available": False,
            "reason": "snapshot_unavailable",
            "error": str(exc)[:200],
        }
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return {"available": False, "reason": "snapshot_not_found"}
    raw = rows[0]
    return {
        "available": True,
        "reason": None,
        "snapshotDate": _coerce_date_str(raw.get("snapshot_date")),
        "supplierName": _text(raw.get("supplier_name")),
        "window": {
            "start": _coerce_date_str(raw.get("window_start")),
            "end": _coerce_date_str(raw.get("window_end")),
        },
        "computedAt": _fmt_ts(raw.get("computed_at")),
        "weightsVersion": _text(raw.get("weights_version")),
        "metrics": _parse_snapshot_metrics(raw.get("metrics_json"), target),
    }


def _resolve_window(
    start: Any,
    end: Any,
    snapshot: dict[str, Any],
    weights: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    start_d = _parse_date_arg(start, "开始日期")
    end_d = _parse_date_arg(end, "结束日期")
    window_cfg = (weights or {}).get("window") or {}
    try:
        snapshot_days = int(window_cfg.get("snapshot_days") or 28)
    except (TypeError, ValueError):
        snapshot_days = 28
    span = max(0, snapshot_days - 1)

    snap_window = snapshot.get("window") if isinstance(snapshot, dict) else None
    snap_start = _coerce_date((snap_window or {}).get("start"))
    snap_end = _coerce_date((snap_window or {}).get("end"))
    snap_valid = bool(snap_start and snap_end and snap_start <= snap_end)

    if start_d is None and end_d is None:
        if snap_valid:
            start_d, end_d = snap_start, snap_end
            source = "snapshot"
        else:
            end_d = date.today()
            start_d = end_d - timedelta(days=span)
            source = "default"
    elif start_d is None:
        if snap_valid and snap_end == end_d:
            start_d = snap_start
        else:
            start_d = end_d - timedelta(days=span)
        source = "explicit"
    elif end_d is None:
        if snap_valid and snap_start == start_d:
            end_d = snap_end
        else:
            today = date.today()
            end_d = today if today >= start_d else start_d
        source = "explicit"
    else:
        source = "explicit"

    if start_d > end_d:
        raise bad_time_range(
            f"开始日期 {start_d.isoformat()} 不能晚于结束日期 {end_d.isoformat()}"
        )
    return {
        "start": start_d.isoformat(),
        "end": end_d.isoformat(),
        "days": (end_d - start_d).days + 1,
        "source": source,
    }, source


# ============================================================
# 准备上下文：加载数据源 + 构建 resolver + 来料指标
# ============================================================
def _resolver_meta(resolver: rules.SupplierResolver) -> dict[str, Any]:
    summary = resolver.summary()
    return {
        "codeByName": summary.get("codeByName", 0),
        "nameByCode": summary.get("nameByCode", 0),
        "codeBySupplierId": summary.get("codeBySupplierId", 0),
        "unresolvedCount": sum((summary.get("unresolved") or {}).values()),
    }


def _query_process_detail_rows(
    param_rows: list[dict[str, Any]],
    *,
    max_rows: int,
    max_chunk: int,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, str]]]:
    table = DATASET_SPECS["process_detail"]["table"]
    ids = [r.get("id") for r in param_rows if isinstance(r, dict) and r.get("id") is not None]
    if not ids:
        return [], _source_meta(table, [], status="ok"), []
    details: list[dict[str, Any]] = []
    remaining = max_rows
    truncated = False
    warnings: list[dict[str, str]] = []
    for i in range(0, len(ids), max_chunk):
        if remaining <= 0:
            truncated = True
            break
        chunk = ids[i:i + max_chunk]
        marks = ", ".join(["%s"] * len(chunk))
        sql = (
            f"SELECT * FROM {table} WHERE process_param_id IN ({marks}) "
            "ORDER BY id"
        )
        try:
            rows = dao.query(sql, tuple(chunk), limit=remaining)
        except Exception as exc:  # noqa: BLE001
            message = str(exc)[:300]
            logger.warning("实时明细查询失败 | source=process_details table=%s err=%s", table, message)
            warnings.append({
                "code": "process_details_query_failed",
                "message": f"过程参数明细查询失败：{message}",
            })
            return details, _source_meta(table, details, status="failed", error=message), warnings
        rows = [r for r in (rows or []) if isinstance(r, dict)]
        if len(rows) >= remaining:
            truncated = True
            details.extend(rows[:remaining])
            remaining = 0
            break
        details.extend(rows)
        remaining -= len(rows)
    if truncated:
        warnings.append({
            "code": "process_details_truncated",
            "message": f"过程参数明细行数达到上限 {max_rows}，结果被截断",
        })
    return (
        details,
        _source_meta(table, details, truncated=truncated),
        warnings,
    )


def _query_process_sources(
    target: str,
    *,
    snapshot_name: str,
    start: str,
    end: str,
    max_rows: int,
    max_chunk: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], dict[str, Any], list[dict[str, str]]]:
    table = DATASET_SPECS["process_param"]["table"]
    date_expr = "COALESCE(check_date, create_time)"
    sql = (
        f"SELECT * FROM {table} WHERE CAST({date_expr} AS DATE) BETWEEN %s AND %s "
        "AND UPPER(TRIM(supplier_code)) = %s ORDER BY id"
    )
    warnings: list[dict[str, str]] = []
    rows: list[dict[str, Any]] = []
    status = "ok"
    error = None
    try:
        fetched = dao.query(sql, (start, end, target), limit=max_rows)
        rows = [r for r in (fetched or []) if isinstance(r, dict)]
    except Exception as exc:  # noqa: BLE001
        status = "failed"
        error = str(exc)[:300]
        logger.warning("实时明细查询失败 | source=process_params table=%s err=%s", table, error)
        warnings.append({
            "code": "process_params_query_failed",
            "message": f"过程参数主表查询失败：{error}",
        })
    # 兼容只有供应商名称、编码为空/不一致的行：按规范化名称再查一次
    if status == "ok" and not rows and snapshot_name:
        norm_name = rules.norm_name(snapshot_name)
        if norm_name:
            try:
                fetched = dao.query(
                    f"SELECT * FROM {table} WHERE CAST({date_expr} AS DATE) BETWEEN %s AND %s "
                    "AND REPLACE(TRIM(supplier_name), ' ', '') = %s ORDER BY id",
                    (start, end, norm_name), limit=max_rows,
                )
                rows = [r for r in (fetched or []) if isinstance(r, dict)]
            except Exception as exc:  # noqa: BLE001
                logger.info("过程参数按名称回退查询失败（忽略）: %s", str(exc)[:200])
    truncated = len(rows) >= max_rows
    if truncated:
        rows = rows[:max_rows]
        warnings.append({
            "code": "process_params_truncated",
            "message": f"过程参数主表行数达到上限 {max_rows}，结果被截断",
        })
    params_meta = _source_meta(table, rows, status=status, truncated=truncated, error=error)
    details, details_meta, detail_warn = _query_process_detail_rows(
        rows, max_rows=max_rows, max_chunk=max_chunk,
    )
    warnings.extend(detail_warn)
    return rows, details, params_meta, details_meta, warnings


def _query_delivery_source(
    target: str,
    *,
    start: str,
    end: str,
    max_rows: int,
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, str]]]:
    table = DATASET_SPECS["delivery"]["table"]
    qualified = f"jac_paint_mes.{table}"
    cols = (
        "delivery_no, supplier_code, material_no, batch_no, order_no, "
        "order_qty, received_qty, promised_date, actual_date, delay_days, "
        "shortage_qty, transport_mode, premium_freight, status"
    )
    sql = (
        f"SELECT {cols} FROM {qualified} "
        "WHERE UPPER(TRIM(supplier_code)) = %s "
        "AND CAST(actual_date AS DATE) BETWEEN %s AND %s "
        "ORDER BY actual_date, delivery_no"
    )
    try:
        fetched = dao.query(sql, (target, start, end), limit=max_rows)
    except Exception as exc:  # noqa: BLE001
        message = str(exc)[:300]
        logger.warning("实时明细查询失败 | source=delivery table=%s err=%s", qualified, message)
        return [], _source_meta(table, [], status="failed", error=message), [{
            "code": "delivery_query_failed",
            "message": f"交付履约表查询失败：{message}",
        }]
    rows = [r for r in (fetched or []) if isinstance(r, dict)]
    truncated = len(rows) >= max_rows
    if truncated:
        rows = rows[:max_rows]
    warnings: list[dict[str, str]] = []
    if truncated:
        warnings.append({
            "code": "delivery_truncated",
            "message": f"交付履约记录行数达到上限 {max_rows}，结果被截断",
        })
    return rows, _source_meta(table, rows, truncated=truncated), warnings


def _prepare(
    code: Any,
    start: Any,
    end: Any,
    snapshot_date: Any,
    weights: dict[str, Any] | None,
    *,
    need_snapshot: bool,
    need_badness: bool,
    need_reject_rows: bool,
    need_quality_rows: bool,
    dimension: str = "incoming",
) -> dict[str, Any]:
    target = _validate_code(code)
    dimension = _resolve_dimension(dimension)
    w = weights if isinstance(weights, dict) else rules.load_weights()
    snap_d = _ensure_snapshot_date(snapshot_date)
    if need_snapshot or start in (None, "") or end in (None, ""):
        snapshot = _fetch_snapshot(target, snap_d)
    else:
        snapshot = {"available": False, "reason": "not_requested"}
    window, _ = _resolve_window(start, end, snapshot, w)
    limits = _limits(w)
    max_rows = limits["maxRowsPerTable"]
    max_chunk = limits["maxInQueryIds"]
    warnings: list[dict[str, str]] = []
    sources: dict[str, dict[str, Any]] = {}

    inspections: list[dict[str, Any]] = []
    badness: list[dict[str, Any]] = []
    process_rows: list[dict[str, Any]] = []
    process_details: list[dict[str, Any]] = []
    delivery_rows: list[dict[str, Any]] = []
    reject_rows: list[dict[str, Any]] = []
    quality_rows: list[dict[str, Any]] = []
    resolver = rules.SupplierResolver()
    cfg = rules.incoming_config(w)

    if dimension == "delivery":
        delivery_rows, delivery_meta, warn = _query_delivery_source(
            target, start=window["start"], end=window["end"], max_rows=max_rows,
        )
        sources["delivery"] = delivery_meta
        warnings.extend(warn)
        for key in ("inspections", "badness", "processRefs", "rejectDispositions", "qualityIssues"):
            sources[key] = _source_meta("-", [], status="skipped")
    elif dimension == "process":
        snap_name = (
            snapshot.get("supplierName")
            if isinstance(snapshot, dict) and snapshot.get("available")
            else ""
        ) or ""
        process_rows, process_details, params_meta, details_meta, warn = _query_process_sources(
            target, snapshot_name=snap_name, start=window["start"], end=window["end"],
            max_rows=max_rows, max_chunk=max_chunk,
        )
        sources["processParams"] = params_meta
        sources["processDetails"] = details_meta
        warnings.extend(warn)
        resolver.learn_rows(process_rows)
        for key in ("inspections", "badness", "rejectDispositions", "qualityIssues"):
            sources[key] = _source_meta("-", [], status="skipped")
    else:
        inspections, inspections_meta, warn = _query_window_source(
            key="inspections",
            label="来料检验(inspections)",
            table=DATASET_SPECS["inspection"]["table"],
            date_expr="COALESCE(inspector_date, created_time)",
            max_rows=max_rows,
            start=window["start"],
            end=window["end"],
        )
        sources["inspections"] = inspections_meta
        warnings.extend(warn)

        if need_badness:
            badness, badness_meta, warn = _query_window_source(
                key="badness",
                label="来料不良明细(badness)",
                table=DATASET_SPECS["badness"]["table"],
                date_expr="COALESCE(bad_entry_time, created_time)",
                max_rows=max_rows,
                start=window["start"],
                end=window["end"],
            )
            sources["badness"] = badness_meta
            warnings.extend(warn)
        else:
            sources["badness"] = _source_meta(
                DATASET_SPECS["badness"]["table"], [], status="skipped",
            )

        process_refs, process_meta, warn = _query_reference_source(
            key="process_refs",
            label="过程参数(process_params)",
            table="ods_srm_process_param",
            date_expr="COALESCE(check_date, create_time)",
            max_rows=max_rows,
            start=window["start"],
            end=window["end"],
            include_supplier_id=True,
        )
        sources["processRefs"] = process_meta
        warnings.extend(warn)

        reject_refs: list[dict[str, Any]] = []
        if need_reject_rows:
            reject_rows, reject_meta, warn = _query_window_source(
                key="reject_dispositions",
                label="不合格品处置单(reject_dispositions)",
                table=DATASET_SPECS["reject"]["table"],
                date_expr="COALESCE(checkout_data, created_time)",
                max_rows=max_rows,
                start=window["start"],
                end=window["end"],
            )
            sources["rejectDispositions"] = reject_meta
            warnings.extend(warn)
        else:
            reject_refs, reject_meta, warn = _query_reference_source(
                key="reject_refs",
                label="不合格品处置单(reject_dispositions)",
                table=DATASET_SPECS["reject"]["table"],
                date_expr="COALESCE(checkout_data, created_time)",
                max_rows=max_rows,
                start=window["start"],
                end=window["end"],
            )
            sources["rejectRefs"] = reject_meta
            warnings.extend(warn)

        if need_quality_rows:
            quality_rows, quality_meta, warn = _query_window_source(
                key="quality_issues",
                label="质量问题(quality_issues)",
                table=DATASET_SPECS["quality_issue"]["table"],
                date_expr="COALESCE(issue_date, create_time)",
                max_rows=max_rows,
                start=window["start"],
                end=window["end"],
            )
            sources["qualityIssues"] = quality_meta
            warnings.extend(warn)

        # 供应商解析器：学习顺序严格对齐 upstream_etl/profile/engine.py
        resolver.learn_rows(inspections)
        resolver.learn_rows(process_refs)
        if need_reject_rows:
            resolver.learn_rows(reject_rows)
        else:
            resolver.learn_rows(reject_refs)
        if need_quality_rows:
            resolver.learn_rows(quality_rows)

        for key in ("processParams", "processDetails", "delivery"):
            sources[key] = _source_meta("-", [], status="skipped")

    analysis = (
        rules.analyze_incoming(inspections, badness, resolver, w)
        if dimension == "incoming" and need_badness
        else None
    )
    process_analysis = (
        live_metrics.analyze_process(process_rows, process_details, resolver, w)
        if dimension == "process"
        else None
    )
    delivery_analysis = (
        live_metrics.analyze_delivery(delivery_rows)
        if dimension == "delivery"
        else None
    )
    as_of = _coerce_date(window["end"]) or date.today()
    rectify_analysis = (
        live_metrics.analyze_rectify(quality_rows, resolver, as_of, w)
        if dimension == "rectify"
        else None
    )
    change_claim_analysis = (
        live_metrics.analyze_change_claim(
            reject_rows, quality_rows, inspections, resolver, as_of, w,
        )
        if dimension == "change_claim"
        else None
    )

    source_rows_meta: dict[str, Any] = {
        "inspection": {
            "table": DATASET_SPECS["inspection"]["table"],
            "rows": len(inspections),
            "latestEtlTime": sources.get("inspections", {}).get("latestEtlTime"),
            "status": sources.get("inspections", {}).get("status"),
        },
        "badness": {
            "table": DATASET_SPECS["badness"]["table"],
            "rows": len(badness),
            "latestEtlTime": _latest_etl(badness),
            "status": sources["badness"].get("status"),
        },
        "reject": {
            "table": DATASET_SPECS["reject"]["table"],
            "rows": len(reject_rows),
            "latestEtlTime": _latest_etl(reject_rows),
            "status": (
                sources.get("rejectDispositions")
                or sources.get("rejectRefs")
                or {}
            ).get("status"),
        },
        "quality_issue": {
            "table": DATASET_SPECS["quality_issue"]["table"],
            "rows": len(quality_rows),
            "latestEtlTime": _latest_etl(quality_rows),
            "status": (sources.get("qualityIssues") or {}).get("status", "skipped"),
        },
        "process_param": {
            "table": DATASET_SPECS["process_param"]["table"],
            "rows": len(process_rows),
            "latestEtlTime": _latest_etl(process_rows),
            "status": sources.get("processParams", {}).get("status", "skipped"),
        },
        "process_detail": {
            "table": DATASET_SPECS["process_detail"]["table"],
            "rows": len(process_details),
            "latestEtlTime": _latest_etl(process_details),
            "status": sources.get("processDetails", {}).get("status", "skipped"),
        },
        "delivery": {
            "table": DATASET_SPECS["delivery"]["table"],
            "rows": len(delivery_rows),
            "latestEtlTime": None,
            "status": sources.get("delivery", {}).get("status", "skipped"),
        },
    }

    return {
        "target": target,
        "dimension": dimension,
        "weights": w,
        "snapshot": snapshot,
        "snapshotDate": snap_d,
        "window": window,
        "limits": limits,
        "warnings": warnings,
        "sources": sources,
        "sourceRowsMeta": source_rows_meta,
        "resolver": resolver,
        "cfg": cfg,
        "inspections": inspections,
        "badness": badness,
        "processRows": process_rows,
        "processDetails": process_details,
        "deliveryRows": delivery_rows,
        "rejectRows": reject_rows,
        "qualityRows": quality_rows,
        "analysis": analysis,
        "processAnalysis": process_analysis,
        "deliveryAnalysis": delivery_analysis,
        "rectifyAnalysis": rectify_analysis,
        "changeClaimAnalysis": change_claim_analysis,
    }


# ============================================================
# 新鲜度
# ============================================================
def _freshness(ctx: dict[str, Any]) -> dict[str, Any]:
    query_at = _now_str()
    cursors_raw: list[dict[str, Any]] = []
    runs_raw: list[dict[str, Any]] = []
    cursor_available = False
    run_available = False

    try:
        rows = dao.query(
            f"SELECT {_CURSOR_COLS} FROM etl_sync_cursor "
            "ORDER BY last_success_time DESC",
            None,
            limit=50,
        )
        cursors_raw = [r for r in (rows or []) if isinstance(r, dict)]
        cursor_available = True
    except Exception as exc:  # noqa: BLE001
        logger.info("读取 etl_sync_cursor 失败（忽略）: %s", str(exc)[:200])

    try:
        rows = dao.query(
            f"SELECT {_RUN_COLS} FROM etl_sync_run ORDER BY finished_time DESC",
            None,
            limit=20,
        )
        runs_raw = [r for r in (rows or []) if isinstance(r, dict)]
        run_available = True
    except Exception as exc:  # noqa: BLE001
        logger.info("读取 etl_sync_run 失败（忽略）: %s", str(exc)[:200])

    cursor_out: list[dict[str, Any]] = []
    for row in cursors_raw[:20]:
        cursor_out.append({
            "apiKey": _text(row.get("api_key")),
            "lastEndTime": _fmt_ts(row.get("last_end_time")),
            "lastSuccessTime": _fmt_ts(row.get("last_success_time")),
            "updatedTime": _fmt_ts(row.get("updated_time")),
        })

    run_out: list[dict[str, Any]] = []
    for row in runs_raw[:10]:
        run_out.append({
            "apiKey": _text(row.get("api_key")),
            "apiName": _text(row.get("api_name")),
            "tableName": _text(row.get("table_name")),
            "status": _text(row.get("status")),
            "windowEnd": _fmt_ts(row.get("window_end")),
            "fetched": _json_value(row.get("fetched")),
            "inserted": _json_value(row.get("inserted")),
            "finishedTime": _fmt_ts(row.get("finished_time")),
        })

    sync_candidates: list[datetime] = []
    watermark_candidates: list[datetime] = []
    for row in cursors_raw:
        for key in ("last_success_time", "updated_time"):
            parsed = _parse_ts(row.get(key))
            if parsed:
                sync_candidates.append(parsed)
        parsed_wm = _parse_ts(row.get("last_end_time"))
        if parsed_wm:
            watermark_candidates.append(parsed_wm)

    success_statuses = {"success", "ok", "succeeded", "done", "completed", "200"}
    for row in runs_raw:
        status = _text(row.get("status")).lower()
        if status and status not in success_statuses:
            continue
        parsed = _parse_ts(row.get("finished_time"))
        if parsed:
            sync_candidates.append(parsed)

    source_latest_out: dict[str, dict[str, Any]] = {}
    etl_candidates: list[datetime] = []
    for key, meta in (ctx.get("sourceRowsMeta") or {}).items():
        latest_text = meta.get("latestEtlTime")
        parsed = _parse_ts(latest_text)
        if parsed:
            etl_candidates.append(parsed)
        source_latest_out[key] = {
            "table": meta.get("table"),
            "rows": meta.get("rows"),
            "latestEtlTime": latest_text,
            "status": meta.get("status"),
        }

    latest_sync_dt = max(sync_candidates) if sync_candidates else None
    watermark_dt = max(watermark_candidates) if watermark_candidates else None
    data_candidates = [d for d in (latest_sync_dt, *etl_candidates) if d is not None]
    data_as_of_dt = max(data_candidates) if data_candidates else None

    return {
        "queryAt": query_at,
        "dataAsOf": (
            data_as_of_dt.strftime("%Y-%m-%d %H:%M:%S") if data_as_of_dt else None
        ),
        "latestSyncTime": (
            latest_sync_dt.strftime("%Y-%m-%d %H:%M:%S") if latest_sync_dt else None
        ),
        "watermarkTime": (
            watermark_dt.strftime("%Y-%m-%d %H:%M:%S") if watermark_dt else None
        ),
        "cursorAvailable": cursor_available,
        "runAvailable": run_available,
        "cursors": cursor_out,
        "recentRuns": run_out,
        "sources": source_latest_out,
    }


# ============================================================
# 数据集元信息 / 警告
# ============================================================
def _datasets_meta(
    ctx: dict[str, Any],
    target: str,
    *,
    current_dataset: str | None = None,
    current_count: int | None = None,
) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    dimension = ctx.get("dimension") or "incoming"
    analysis = ctx.get("analysis")
    if analysis is not None:
        counts["inspection"] = sum(
            1 for c in analysis.inspection_codes if c == target
        )
        counts["badness"] = sum(
            1 for m in analysis.badness_matches
            if m and m.get("supplier_code") == target
        )
    process_analysis = ctx.get("processAnalysis")
    if process_analysis is not None:
        counts["process_param"] = sum(
            1 for meta in process_analysis.param_meta.values()
            if meta.get("supplierCode") == target
        )
        counts["process_detail"] = sum(
            1 for fact in process_analysis.detail_facts
            if fact and fact.get("supplierCode") == target
        )
    delivery_analysis = ctx.get("deliveryAnalysis")
    if delivery_analysis is not None:
        counts["delivery"] = sum(
            1 for fact in delivery_analysis.facts
            if fact and fact.get("supplierCode") == target
        )
    rectify_analysis = ctx.get("rectifyAnalysis")
    if rectify_analysis is not None:
        counts["quality_issue"] = sum(
            1 for fact in rectify_analysis.facts
            if fact and fact.get("supplierCode") == target
        )
    cc_analysis = ctx.get("changeClaimAnalysis")
    if cc_analysis is not None:
        counts["reject"] = sum(
            1 for fact in cc_analysis.reject_facts
            if fact and fact.get("supplierCode") == target
        )
        counts["quality_issue"] = sum(
            1 for fact in cc_analysis.issue_facts
            if fact and fact.get("supplierCode") == target
        )
    if current_dataset and current_count is not None:
        counts[current_dataset] = current_count
    keys = DIMENSION_DATASETS.get(dimension) or tuple(DATASET_SPECS.keys())
    out: list[dict[str, Any]] = []
    for key in keys:
        spec = DATASET_SPECS.get(key)
        if not spec:
            continue
        out.append({
            "key": key,
            "label": spec["label"],
            "table": spec["table"],
            "dateRule": spec["dateRule"],
            "supportedMetrics": list(spec["supportedMetrics"]),
            "rowCount": counts.get(key),
            "supportsLevel": bool(spec.get("supportsLevel", False)),
            "supportsNg": bool(spec.get("supportsNg", False)),
        })
    return out


def _badness_diagnostics(
    analysis: rules.IncomingAnalysis | None,
    ctx: dict[str, Any],
    target: str,
) -> dict[str, Any]:
    if analysis is None:
        return {
            "rows": len(ctx.get("badness") or []),
            "matched": 0,
            "unmatched": 0,
            "matchedSupplierRows": 0,
            "badnessPresent": bool(ctx.get("badness")),
            "unmatchedWarning": False,
        }
    diag = analysis.bad_diag or {}
    unmatched = int(diag.get("unmatched") or 0)
    return {
        "rows": int(diag.get("badness_rows") or 0),
        "matched": int(diag.get("matched") or 0),
        "unmatched": unmatched,
        "matchedSupplierRows": sum(
            1 for m in analysis.badness_matches
            if m and m.get("supplier_code") == target
        ),
        "badnessPresent": bool(analysis.badness_present),
        "unmatchedWarning": unmatched > 0,
    }


def _collect_warnings(
    ctx: dict[str, Any],
    analysis: rules.IncomingAnalysis | None,
    *,
    extra: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    warnings = list(ctx.get("warnings") or [])
    if analysis is not None:
        unmatched = int((analysis.bad_diag or {}).get("unmatched") or 0)
        if unmatched > 0:
            warnings.append({
                "code": "badness_unmatched_fb_id",
                "message": (
                    f"不良明细中有 {unmatched} 行 fb_id 无法关联到检验主表，"
                    "按上游口径不归属任何供应商"
                ),
            })
    for item in extra or []:
        if item not in warnings:
            warnings.append(item)
    seen: set[tuple[str, str]] = set()
    deduped: list[dict[str, str]] = []
    for item in warnings:
        code = str(item.get("code") or "")
        message = str(item.get("message") or "")
        key = (code, message)
        if key in seen:
            continue
        seen.add(key)
        deduped.append({"code": code, "message": message})
    return deduped


# ============================================================
# 汇总
# ============================================================
def _values_equal(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    na, nb = _num_or_none(a), _num_or_none(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= 1e-6
    return str(a) == str(b)


def _snapshot_output(
    snapshot: dict[str, Any],
    metrics: dict[str, Any],
    window: dict[str, Any],
    *,
    dimension: str = "incoming",
) -> dict[str, Any]:
    if not snapshot or not snapshot.get("available"):
        return {
            "available": False,
            "reason": snapshot.get("reason") if snapshot else "not_requested",
            "sameWindow": None,
            "matchesLive": None,
            "comparison": [],
        }
    snap_metrics = snapshot.get("metrics") or {}
    snap_window = snapshot.get("window") or {}
    same_window = bool(
        snap_window.get("start") == window.get("start")
        and snap_window.get("end") == window.get("end")
    )
    comparison: list[dict[str, Any]] = []
    all_equal = True
    for key in live_metrics.DIMENSION_KEYS.get(dimension, INCOMING_KEYS):
        label, unit = _INDICATOR_META[key]
        live = metrics.get(key)
        snap = snap_metrics.get(key)
        equal = _values_equal(live, snap)
        if not equal:
            all_equal = False
        live_num, snap_num = _num_or_none(live), _num_or_none(snap)
        diff = (
            round(live_num - snap_num, 6)
            if live_num is not None and snap_num is not None
            else None
        )
        comparison.append({
            "key": key,
            "name": label,
            "unit": unit,
            "liveValue": live,
            "snapshotValue": snap,
            "diff": diff,
            "equal": equal,
        })
    return {
        "available": True,
        "reason": None,
        "dimension": dimension,
        "snapshotDate": snapshot.get("snapshotDate"),
        "supplierName": snapshot.get("supplierName"),
        "computedAt": snapshot.get("computedAt"),
        "weightsVersion": snapshot.get("weightsVersion"),
        "window": snap_window,
        "metrics": snap_metrics,
        "sameWindow": same_window,
        "matchesLive": bool(all_equal),
        "comparison": comparison,
    }


def _summary_cards(
    metrics: dict[str, Any],
    counts: dict[str, Any],
    definitions: dict[str, Any],
    cfg: dict[str, Any],
    badness_present: bool,
) -> list[dict[str, Any]]:
    formulas = {
        str(f.get("key")): f
        for f in (definitions.get("formulas") or [])
        if isinstance(f, dict)
    }

    def formula_of(key: str) -> tuple[str, str]:
        item = formulas.get(key) or {}
        return str(item.get("formula") or ""), str(item.get("rule") or "")

    specs = [
        {
            "key": "iqc_pass_rate",
            "name": "批次合格率",
            "unit": "%",
            "dataset": "inspection",
            "metric": "pass_rate",
            "numerator": counts.get("okLots"),
            "denominator": counts.get("totalLots"),
            "numeratorLabel": "合格批次",
            "denominatorLabel": "总批次",
            "extra": {},
        },
        {
            "key": "iqc_ppm",
            "name": "不合格 PPM",
            "unit": "PPM",
            "dataset": "inspection",
            "metric": "ppm",
            "numerator": counts.get("poorSum"),
            "denominator": counts.get("units"),
            "numeratorLabel": "不合格数量",
            "denominatorLabel": "检验数量",
            "extra": {
                "qualifiedSum": counts.get("qualifiedSum"),
                "aogSum": counts.get("aogSum"),
                "usedAog": counts.get("usedAog"),
            },
        },
        {
            "key": "iqc_critical_cnt",
            "name": "致命缺陷数",
            "unit": "项",
            "dataset": "badness",
            "metric": "critical",
            "numerator": counts.get("criticalLots"),
            "denominator": None,
            "numeratorLabel": "含致命缺陷批次",
            "denominatorLabel": None,
            "extra": {
                "criticalLevel": cfg.get("critical_level"),
                "badnessPresent": badness_present,
            },
        },
        {
            "key": "iqc_repeat_rate",
            "name": "重复不合格率",
            "unit": "%",
            "dataset": "inspection",
            "metric": "repeat",
            "numerator": counts.get("repeatLots"),
            "denominator": counts.get("ngLots"),
            "numeratorLabel": "重复不合格批次",
            "denominatorLabel": "不合格批次",
            "extra": {
                "repeatMinLots": cfg.get("repeat_min_lots"),
                "repeatGroups": counts.get("repeatGroups"),
            },
        },
    ]
    cards: list[dict[str, Any]] = []
    for spec in specs:
        formula, rule = formula_of(spec["key"])
        value = metrics.get(spec["key"])
        cards.append({
            **spec,
            "value": value,
            "available": value is not None,
            "formula": formula,
            "rule": rule,
        })
    return cards


def _dimension_cards(
    dimension: str,
    metrics: dict[str, Any],
    counts: dict[str, Any],
    definitions: dict[str, Any],
) -> list[dict[str, Any]]:
    formulas = {
        str(f.get("key")): f
        for f in (definitions.get("formulas") or [])
        if isinstance(f, dict)
    }

    def build(key: str, dataset: str, metric: str, **kwargs: Any) -> dict[str, Any]:
        name, unit = _INDICATOR_META.get(key, (key, ""))
        formula_item = formulas.get(key) or {}
        value = metrics.get(key)
        card = {
            "key": key,
            "name": name,
            "unit": unit,
            "dataset": dataset,
            "metric": metric,
            "value": value,
            "available": value is not None,
            "formula": str(formula_item.get("formula") or ""),
            "rule": str(formula_item.get("rule") or ""),
            "numerator": kwargs.pop("numerator", None),
            "denominator": kwargs.pop("denominator", None),
            "numeratorLabel": kwargs.pop("numeratorLabel", None),
            "denominatorLabel": kwargs.pop("denominatorLabel", None),
            "extra": kwargs.pop("extra", {}),
            "note": kwargs.pop("note", ""),
        }
        if value is None and not card["note"]:
            card["note"] = "窗口内无有效数据"
        return card

    if dimension == "process":
        return [
            build("cpk_min", "process_detail", "cpk_min",
                  numerator=counts.get("evaluableGroups"),
                  denominator=counts.get("groups"),
                  numeratorLabel="可评分分组", denominatorLabel="全部分组",
                  extra={"cpkThreshold": counts.get("cpkThreshold")}),
            build("spc_red", "process_detail", "spc_red",
                  numerator=counts.get("redCount"),
                  denominator=counts.get("detailRows"),
                  numeratorLabel="红灯点数", denominatorLabel="明细点数",
                  extra={}),
            build("spc_judge", "process_detail", "spc_judge",
                  numerator=counts.get("judgeCount"),
                  denominator=counts.get("detailRows"),
                  numeratorLabel="判异点数", denominatorLabel="明细点数",
                  extra={}),
            build("cpk_ok_pct", "process_detail", "cpk_ok_pct",
                  numerator=counts.get("cpkOkGroups"),
                  denominator=counts.get("evaluableGroups"),
                  numeratorLabel="Cpk 达标分组", denominatorLabel="可评分分组",
                  extra={"cpkThreshold": counts.get("cpkThreshold")}),
        ]
    if dimension == "delivery":
        return [
            build("otd_rate", "delivery", "otd_rate",
                  numerator=counts.get("onTimeRows"),
                  denominator=counts.get("rows"),
                  numeratorLabel="准时记录", denominatorLabel="总记录"),
            build("avg_delay_days", "delivery", "avg_delay_days",
                  numerator=counts.get("delaySum"),
                  denominator=counts.get("rows"),
                  numeratorLabel="延迟天数合计", denominatorLabel="总记录"),
            build("shortage_rate", "delivery", "shortage_rate",
                  numerator=counts.get("shortageQty"),
                  denominator=counts.get("orderQty"),
                  numeratorLabel="缺件数量", denominatorLabel="订单数量"),
        ]
    if dimension == "rectify":
        rec_min = counts.get("recurrenceMinCount")
        return [
            build("rw_close_rate", "quality_issue", "rw_close_rate",
                  numerator=counts.get("closed"),
                  denominator=counts.get("total"),
                  numeratorLabel="已闭环", denominatorLabel="总问题单"),
            build("rw_overdue", "quality_issue", "rw_overdue",
                  numerator=counts.get("overdue"),
                  denominator=counts.get("total"),
                  numeratorLabel="超期未闭环", denominatorLabel="总问题单"),
            build("rw_8d_ontime_rate", "quality_issue", "rw_8d_ontime_rate",
                  numerator=counts.get("ontime8d"),
                  denominator=counts.get("closed"),
                  numeratorLabel="8D 按期", denominatorLabel="已闭环"),
            build("rw_recurrence", "quality_issue", "rw_recurrence",
                  numerator=counts.get("recurrenceGroups"),
                  denominator=None,
                  numeratorLabel="复发分组",
                  extra={"recurrenceMinCount": rec_min}),
        ]
    if dimension == "change_claim":
        source = counts.get("claimAmountSource")
        if source == "srm":
            amount_yuan = counts.get("srmClaimYuan")
            amount_label = "SRM 索赔金额（元）"
            note = "金额来源：SRM 质量问题 claim_amount"
        elif source == "reject":
            amount_yuan = counts.get("rejectClaimYuan")
            amount_label = "推导索赔金额（元）"
            note = "金额来源：处置单不良数量 × 缺陷等级单价"
        else:
            amount_yuan = None
            amount_label = "索赔金额（元）"
            note = ""
        return [
            build("chg_cnt", "reject", "chg_cnt",
                  numerator=counts.get("chgBatches"), denominator=None,
                  numeratorLabel="让步接收批次"),
            build("chg_material_cnt", "reject", "chg_material_cnt",
                  numerator=counts.get("chgMaterials"), denominator=None,
                  numeratorLabel="涉及物料种类"),
            build("claim_cnt", "reject", "claim_cnt",
                  numerator=counts.get("claimBatches"), denominator=None,
                  numeratorLabel="退货批次"),
            build("claim_amount", "reject", "claim_amount",
                  numerator=amount_yuan, denominator=None,
                  numeratorLabel=amount_label,
                  extra={
                      "claimAmountSource": source,
                      "srmClaimYuan": counts.get("srmClaimYuan"),
                      "rejectClaimYuan": counts.get("rejectClaimYuan"),
                      "claimBatches": counts.get("claimBatches"),
                  },
                  note=note),
        ]
    return []


def summary(
    code: Any,
    *,
    start: Any = None,
    end: Any = None,
    snapshot_date: Any = None,
    weights: dict[str, Any] | None = None,
    dimension: Any = "incoming",
) -> dict[str, Any]:
    """实时汇总：活库口径指标 + 快照对比 + 数据新鲜度 + 口径说明。"""
    dim = _resolve_dimension(dimension)
    ctx = _prepare(
        code, start, end, snapshot_date, weights,
        dimension=dim,
        need_snapshot=True,
        need_badness=dim == "incoming",
        need_reject_rows=dim == "change_claim",
        need_quality_rows=dim in ("rectify", "change_claim"),
    )
    target = ctx["target"]
    w = ctx["weights"]
    snap_available = bool(ctx["snapshot"].get("available"))
    snap_name = ctx["snapshot"].get("supplierName") if snap_available else ""

    if dim == "incoming":
        analysis: rules.IncomingAnalysis = ctx["analysis"]
        cfg = ctx["cfg"]
        raw_metrics = analysis.metrics.get(target) or {}
        metrics = {key: raw_metrics.get(key) for key in INCOMING_KEYS}
        facts = analysis.lot_facts.get(target) or {
            "okLots": 0,
            "ngLots": 0,
            "totalLots": 0,
            "poorSum": 0.0,
            "qualifiedSum": 0.0,
            "aogSum": 0.0,
            "units": 0.0,
            "usedAog": False,
            "criticalLots": 0,
            "repeatLots": 0,
            "repeatMinLots": cfg.get("repeat_min_lots"),
        }
        exists = target in analysis.lots_by_supplier
        inspection_count = sum(
            1 for c in analysis.inspection_codes if c == target
        )
        badness_diag = _badness_diagnostics(analysis, ctx, target)
        repeat_groups = 0
        if analysis.badness_present:
            groups = analysis.group_lots.get(target) or {}
            repeat_groups = sum(
                1 for ls in groups.values()
                if len(ls) >= int(cfg.get("repeat_min_lots") or 2)
            )
        counts = {
            "totalLots": int(facts.get("totalLots") or 0),
            "okLots": int(facts.get("okLots") or 0),
            "ngLots": int(facts.get("ngLots") or 0),
            "poorSum": _json_value(facts.get("poorSum") or 0.0),
            "qualifiedSum": _json_value(facts.get("qualifiedSum") or 0.0),
            "aogSum": _json_value(facts.get("aogSum") or 0.0),
            "units": _json_value(facts.get("units") or 0.0),
            "usedAog": bool(facts.get("usedAog")),
            "criticalLots": int(facts.get("criticalLots") or 0),
            "repeatLots": int(facts.get("repeatLots") or 0),
            "repeatGroups": repeat_groups,
            "repeatMinLots": int(cfg.get("repeat_min_lots") or 2),
            "inspectionRows": inspection_count,
            "badnessRows": badness_diag["matchedSupplierRows"],
            "existsInWindow": exists,
        }
        supplier_name = (
            analysis.display_name(target)
            or ctx["resolver"].name_for(target)
            or snap_name
            or ""
        )
        definitions = live_metrics.dimension_definitions("incoming", w)
        cards = _summary_cards(
            metrics, counts, definitions, cfg, analysis.badness_present,
        )
        extra_warnings: list[dict[str, str]] = []
        if not exists:
            extra_warnings.append({
                "code": "supplier_not_found_in_incoming",
                "message": (
                    f"统计窗口 {ctx['window']['start']}~{ctx['window']['end']} 内"
                    f"未找到供应商 {target} 的来料检验记录"
                ),
            })
        warnings = _collect_warnings(ctx, analysis, extra=extra_warnings)
    else:
        metrics = {key: None for key in live_metrics.DIMENSION_KEYS[dim]}
        counts = {}
        supplier_name = snap_name or ctx["resolver"].name_for(target) or ""
        exists = False
        analyses = {
            "process": ctx.get("processAnalysis"),
            "delivery": ctx.get("deliveryAnalysis"),
            "rectify": ctx.get("rectifyAnalysis"),
            "change_claim": ctx.get("changeClaimAnalysis"),
        }
        current = analyses.get(dim)
        if current is not None:
            raw_metrics = current.metrics.get(target) or {}
            metrics = {
                key: raw_metrics.get(key)
                for key in live_metrics.DIMENSION_KEYS[dim]
            }
            counts = dict((current.counts or {}).get(target) or {})
            display = getattr(current, "display_name", lambda _c: None)(target)
            supplier_name = display or supplier_name
            if dim == "process":
                facts = [
                    f for f in (getattr(current, "detail_facts", None) or [])
                    if f and f.get("supplierCode") == target
                ]
                counts["detailRows"] = len(facts)
                exists = bool(facts)
            elif dim == "delivery":
                facts = [
                    f for f in (getattr(current, "facts", None) or [])
                    if f and f.get("supplierCode") == target
                ]
                counts["rows"] = len(facts)
                exists = bool(facts)
            elif dim == "rectify":
                facts = [
                    f for f in (getattr(current, "facts", None) or [])
                    if f and f.get("supplierCode") == target
                ]
                counts["total"] = counts.get("total", len(facts))
                exists = bool(facts)
            else:
                reject_facts = [
                    f for f in (getattr(current, "reject_facts", None) or [])
                    if f and f.get("supplierCode") == target
                ]
                issue_facts = [
                    f for f in (getattr(current, "issue_facts", None) or [])
                    if f and f.get("supplierCode") == target
                ]
                exists = bool(reject_facts or issue_facts)
        counts["existsInWindow"] = exists
        definitions = live_metrics.dimension_definitions(dim, w)
        cards = _dimension_cards(dim, metrics, counts, definitions)
        badness_diag = _badness_diagnostics(None, ctx, target)
        extra_warnings = []
        if not exists:
            label = live_metrics.DIMENSION_LABELS.get(dim, dim)
            extra_warnings.append({
                "code": f"supplier_not_found_in_{dim}",
                "message": (
                    f"统计窗口 {ctx['window']['start']}~{ctx['window']['end']} 内"
                    f"未找到供应商 {target} 的{label}相关记录"
                ),
            })
        warnings = _collect_warnings(ctx, None, extra=extra_warnings)

    snapshot_out = _snapshot_output(
        ctx["snapshot"], metrics, ctx["window"], dimension=dim,
    )
    freshness = _freshness(ctx)
    return {
        "supplier": {"code": target, "name": supplier_name},
        "dimension": dim,
        "window": ctx["window"],
        "metricSource": "live_ods",
        "queryAt": freshness.get("queryAt"),
        "metrics": metrics,
        "cards": cards,
        "counts": counts,
        "definitions": definitions,
        "badnessDiagnostics": badness_diag,
        "datasets": _datasets_meta(ctx, target),
        "freshness": freshness,
        "snapshot": snapshot_out,
        "warnings": warnings,
        "sources": ctx["sources"],
        "resolver": _resolver_meta(ctx["resolver"]),
        "limits": ctx["limits"],
    }


# ============================================================
# 明细记录（按数据集/指标/搜索/等级筛选 + 分页）
# ============================================================
def _repeat_groups_for_lot(
    analysis: rules.IncomingAnalysis,
    target: str,
    lk: str,
    repeat_min: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    groups = analysis.group_lots.get(target) or {}
    for key, lot_set in groups.items():
        if lk not in lot_set or len(lot_set) < repeat_min:
            continue
        material, _, dtype = str(key).partition("\u0001")
        out.append({
            "material": material,
            "defectType": dtype or "未知",
            "lotCount": len(lot_set),
        })
    out.sort(key=lambda g: (g["material"], g["defectType"]))
    return out


def _inspection_entries(
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    analysis: rules.IncomingAnalysis = ctx["analysis"]
    cfg = ctx["cfg"]
    ok_kw = cfg["ok_keywords"]
    ng_kw = cfg["ng_keywords"]
    repeat_min = int(cfg["repeat_min_lots"])
    inspections = ctx["inspections"]
    codes = analysis.inspection_codes
    lots_keys = analysis.inspection_lots
    critical_lots = analysis.critical_lots.get(target) or set()
    repeat_lots = analysis.repeat_lots.get(target) or set()

    levels_by_lot: dict[str, set[str]] = {}
    count_by_lot: dict[str, int] = {}
    count_by_insp: dict[str, int] = {}
    for match in analysis.badness_matches:
        if not match or match.get("supplier_code") != target:
            continue
        lk = match["lot_key"]
        levels_by_lot.setdefault(lk, set()).add(str(match["normalized_level"]))
        count_by_lot[lk] = count_by_lot.get(lk, 0) + 1
        iid = str(match.get("inspection_id") or "")
        count_by_insp[iid] = count_by_insp.get(iid, 0) + 1

    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for idx, row in enumerate(inspections):
        if not isinstance(row, dict):
            continue
        code = codes[idx] if idx < len(codes) else None
        if code != target:
            continue
        lk = lots_keys[idx] if idx < len(lots_keys) else None
        if not lk:
            continue
        info = analysis.lots.get(lk)
        if not info:
            continue
        is_ok = bool(info.get("is_ok"))
        is_ng = not is_ok
        poor_sum = float(info.get("poor") or 0.0)
        qual_sum = float(info.get("qualified") or 0.0)
        aog_sum = float(info.get("aog") or 0.0)
        row_poor = rules.to_num(row.get("poor_number")) or 0.0
        row_verdict = rules.judge_ok(row.get("final_judgment"), ok_kw, ng_kw)
        is_critical_lot = lk in critical_lots
        is_repeat_lot = lk in repeat_lots
        tags: list[str] = []
        if is_ng:
            tags.append("pass_rate")
        if row_poor > 0:
            tags.append("ppm")
        if is_critical_lot:
            tags.append("critical")
        if is_repeat_lot:
            tags.append("repeat")
        defect_levels = sorted(levels_by_lot.get(lk, set()))
        facts: dict[str, Any] = {
            "dataset": "inspection",
            "rawTable": DATASET_SPECS["inspection"]["table"],
            "supplierCode": target,
            "supplierName": info.get("name") or "",
            "lotKey": info.get("lot_key"),
            "material": info.get("material"),
            "rowVerdict": row_verdict,
            "lotVerdicts": list(info.get("verdicts") or []),
            "lotIsOk": is_ok,
            "lotIsNg": is_ng,
            "lotPoorNumber": poor_sum,
            "lotQualifiedNumber": qual_sum,
            "lotAogNumber": aog_sum,
            "lotUnits": (
                (qual_sum + poor_sum)
                if (qual_sum + poor_sum) > 0 or not (
                    cfg["use_aog_when_zero"] and aog_sum > 0
                )
                else (aog_sum + poor_sum)
            ),
            "hasCriticalDefect": is_critical_lot,
            "isRepeatLot": is_repeat_lot,
            "repeatGroups": _repeat_groups_for_lot(
                analysis, target, lk, repeat_min,
            ),
            "defectTypes": sorted(analysis.lot_defect_types.get(lk, set())),
            "defectLevels": defect_levels,
            "badnessRowsInLot": count_by_lot.get(lk, 0),
            "linkedBadnessRows": count_by_insp.get(
                str(row.get("id") or ""), 0,
            ),
            "metricTags": tags,
        }
        entries.append((row, facts))
    return entries


def _compact_inspection(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    keys = (
        "id",
        "form_no",
        "final_judgment",
        "supplier_code",
        "supplier_name",
        "code",
        "name",
        "delivery_number",
        "inspection_number",
        "inspector_date",
        "created_time",
        "poor_number",
        "qualified_number",
        "aog_number",
    )
    return {k: _json_value(raw[k]) for k in keys if k in raw}


def _badness_entries(
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    analysis: rules.IncomingAnalysis = ctx["analysis"]
    cfg = ctx["cfg"]
    repeat_min = int(cfg["repeat_min_lots"])
    repeat_lots = analysis.repeat_lots.get(target) or set()
    inspections = ctx["inspections"]
    insp_by_id: dict[str, dict[str, Any]] = {}
    for row in inspections:
        if isinstance(row, dict) and row.get("id") is not None:
            insp_by_id[str(row.get("id"))] = row

    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for raw, match in zip(ctx["badness"], analysis.badness_matches):
        if not isinstance(raw, dict) or not match:
            continue
        if match.get("supplier_code") != target:
            continue
        lk = match.get("lot_key")
        info = analysis.lots.get(lk) if lk else None
        if not info:
            continue
        is_ng = not bool(info.get("is_ok"))
        is_repeat_lot = lk in repeat_lots
        is_critical = bool(match.get("is_critical"))
        lot_poor = float(info.get("poor") or 0.0)
        tags: list[str] = []
        if is_ng:
            tags.append("pass_rate")
        if lot_poor > 0:
            tags.append("ppm")
        if is_critical:
            tags.append("critical")
        if is_repeat_lot:
            tags.append("repeat")
        linked_raw = insp_by_id.get(str(match.get("inspection_id") or ""))
        facts: dict[str, Any] = {
            "dataset": "badness",
            "rawTable": DATASET_SPECS["badness"]["table"],
            "matched": True,
            "fbId": _json_value(match.get("fb_id")),
            "inspectionId": match.get("inspection_id"),
            "supplierCode": target,
            "supplierName": info.get("name") or "",
            "lotKey": info.get("lot_key"),
            "material": info.get("material"),
            "normalizedLevel": match.get("normalized_level"),
            "isCritical": is_critical,
            "defectType": match.get("defect_type"),
            "lotIsOk": bool(info.get("is_ok")),
            "lotIsNg": is_ng,
            "lotPoorNumber": lot_poor,
            "lotQualifiedNumber": float(info.get("qualified") or 0.0),
            "lotAogNumber": float(info.get("aog") or 0.0),
            "isRepeatLot": is_repeat_lot,
            "repeatGroups": _repeat_groups_for_lot(
                analysis, target, lk, repeat_min,
            ),
            "metricTags": tags,
            "_linkedRaw": linked_raw,
        }
        entries.append((raw, facts))
    return entries


def _process_param_entries(
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    analysis = ctx.get("processAnalysis")
    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for raw in ctx.get("processRows") or []:
        if not isinstance(raw, dict):
            continue
        pid = raw.get("id")
        meta = (analysis.param_meta.get(str(pid)) if analysis and pid is not None else None) or {}
        if meta.get("supplierCode") != target:
            continue
        facts: dict[str, Any] = {
            "dataset": "process_param",
            "rawTable": DATASET_SPECS["process_param"]["table"],
            "supplierCode": target,
            "supplierName": meta.get("supplierName") or "",
            "paramId": pid,
            "processParamNo": raw.get("process_param_no"),
            "bomCode": raw.get("bom_code"),
            "bomName": raw.get("bom_name"),
            "checkDate": raw.get("check_date"),
            "lotKey": str(raw.get("process_param_no") or pid or ""),
            "metricTags": [],
        }
        entries.append((raw, facts))
    return entries


def _process_detail_entries(
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    analysis = ctx.get("processAnalysis")
    if analysis is None:
        return []
    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    details = ctx.get("processDetails") or []
    facts_list = analysis.detail_facts or []
    for idx, raw in enumerate(details):
        if not isinstance(raw, dict):
            continue
        fact = facts_list[idx] if idx < len(facts_list) else None
        if not fact or fact.get("supplierCode") != target:
            continue
        entries.append((raw, dict(fact)))
    return entries


def _delivery_entries(
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    analysis = ctx.get("deliveryAnalysis")
    if analysis is None:
        return []
    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    rows = ctx.get("deliveryRows") or []
    facts_list = analysis.facts or []
    for idx, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        fact = facts_list[idx] if idx < len(facts_list) else None
        if not fact or fact.get("supplierCode") != target:
            continue
        entries.append((raw, dict(fact)))
    return entries


def _reject_entries(
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    resolver: rules.SupplierResolver = ctx["resolver"]
    cfg = ctx["cfg"]
    level_map = cfg["defect_level_map"]
    critical_level = cfg["critical_level"]
    cc_analysis = ctx.get("changeClaimAnalysis")
    cc_facts = getattr(cc_analysis, "reject_facts", None) if cc_analysis else None
    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for idx, raw in enumerate(ctx.get("rejectRows") or []):
        if not isinstance(raw, dict):
            continue
        code, name = resolver.resolve(raw, table="ods_qms_reject_disposition")
        if code != target:
            continue
        level = rules.normalize_defect_level(raw.get("defect_level"), level_map)
        is_critical = level == critical_level
        is_repeat = _flag(raw.get("is_repetition"))
        tags: list[str] = []
        if is_critical:
            tags.append("critical")
        if is_repeat:
            tags.append("repeat")
        facts: dict[str, Any] = {
            "dataset": "reject",
            "rawTable": DATASET_SPECS["reject"]["table"],
            "supplierCode": target,
            "supplierName": name or resolver.name_for(target) or "",
            "lotKey": str(
                raw.get("form_no")
                or raw.get("inspection_number")
                or raw.get("id")
                or ""
            ),
            "normalizedLevel": level,
            "isCritical": is_critical,
            "isRepeat": is_repeat,
            "metricTags": tags,
        }
        if cc_facts and idx < len(cc_facts) and cc_facts[idx]:
            extra = cc_facts[idx]
            if extra.get("supplierCode") == target:
                for key in (
                    "isDeleted", "material", "materialCode", "materialName",
                    "poorNumber", "isConcession", "isReturn", "estimatedClaimYuan",
                ):
                    if key in extra:
                        facts[key] = extra[key]
                for tag in extra.get("metricTags") or []:
                    if tag not in tags:
                        tags.append(tag)
        entries.append((raw, facts))
    return entries


def _quality_issue_entries(
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    resolver: rules.SupplierResolver = ctx["resolver"]
    rect_analysis = ctx.get("rectifyAnalysis")
    cc_analysis = ctx.get("changeClaimAnalysis")
    rect_facts = getattr(rect_analysis, "facts", None) if rect_analysis else None
    cc_facts = getattr(cc_analysis, "issue_facts", None) if cc_analysis else None
    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for idx, raw in enumerate(ctx.get("qualityRows") or []):
        if not isinstance(raw, dict):
            continue
        code, name = resolver.resolve(raw, table="ods_srm_quality_issue")
        if code != target:
            continue
        tags: list[str] = []
        facts: dict[str, Any] = {
            "dataset": "quality_issue",
            "rawTable": DATASET_SPECS["quality_issue"]["table"],
            "supplierCode": target,
            "supplierName": name or resolver.name_for(target) or "",
            "supplierId": _json_value(raw.get("supplier_id")),
            "applyNo": raw.get("apply_no"),
            "issueDate": _json_value(raw.get("issue_date")),
            "severity": raw.get("severity"),
            "isRecurring": _flag(raw.get("is_recurring")),
            "lotKey": str(raw.get("apply_no") or raw.get("id") or ""),
            "metricTags": tags,
        }
        if rect_facts and idx < len(rect_facts) and rect_facts[idx]:
            extra = rect_facts[idx]
            if extra.get("supplierCode") == target:
                for key in (
                    "status", "isClosed", "closeBasis", "overdueDueDate",
                    "isOverdue", "ontimeDueDate", "is8dOntime",
                    "recurrenceKey", "recurrenceGroupCount", "isRecurrence",
                    "isRecurringFlag",
                ):
                    if key in extra:
                        facts[key] = extra[key]
                for tag in extra.get("metricTags") or []:
                    if tag not in tags:
                        tags.append(tag)
        if cc_facts and idx < len(cc_facts) and cc_facts[idx]:
            extra = cc_facts[idx]
            if extra.get("supplierCode") == target:
                for key in (
                    "isChangeReference", "changeReferenceDocNo",
                    "srmClaimAmountYuan", "isSrmClaim",
                ):
                    if key in extra:
                        facts[key] = extra[key]
                for tag in extra.get("metricTags") or []:
                    if tag not in tags:
                        tags.append(tag)
        entries.append((raw, facts))
    return entries


def _build_entries(
    dataset: str,
    ctx: dict[str, Any],
    target: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    if dataset == "inspection":
        return _inspection_entries(ctx, target)
    if dataset == "badness":
        return _badness_entries(ctx, target)
    if dataset == "reject":
        return _reject_entries(ctx, target)
    if dataset == "process_param":
        return _process_param_entries(ctx, target)
    if dataset == "process_detail":
        return _process_detail_entries(ctx, target)
    if dataset == "delivery":
        return _delivery_entries(ctx, target)
    return _quality_issue_entries(ctx, target)


def _final_context(dataset: str, facts: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    linked_raw = facts.get("_linkedRaw")
    for key, value in facts.items():
        if str(key).startswith("_"):
            continue
        out[str(key)] = _json_value(value)
    if dataset == "badness":
        out["linkedInspection"] = _compact_inspection(linked_raw)
    return out


def _iter_search_values(value: Any) -> Iterable[str]:
    if value is None:
        return
    if isinstance(value, dict):
        for v in value.values():
            yield from _iter_search_values(v)
        return
    if isinstance(value, (list, tuple, set)):
        for v in value:
            yield from _iter_search_values(v)
        return
    yield str(value)


def _row_matches_query(
    raw: dict[str, Any],
    facts: dict[str, Any],
    q_cf: str,
) -> bool:
    for value in raw.values():
        for text in _iter_search_values(value):
            if q_cf in text.casefold():
                return True
    for key, value in facts.items():
        if key == "_linkedRaw":
            for text in _iter_search_values(value):
                if q_cf in text.casefold():
                    return True
            continue
        if str(key).startswith("_"):
            continue
        for text in _iter_search_values(value):
            if q_cf in text.casefold():
                return True
    return False


def _entry_id_key(raw: dict[str, Any]) -> tuple[int, float, str]:
    rid = raw.get("id")
    if rid is None or rid == "":
        return (2, 0.0, "")
    if isinstance(rid, bool):
        return (1, 0.0, str(rid))
    if isinstance(rid, (int, float, Decimal)):
        try:
            return (0, float(rid), "")
        except (TypeError, ValueError, OverflowError):
            return (1, 0.0, str(rid))
    text = str(rid).strip()
    try:
        return (0, float(text), "")
    except ValueError:
        return (1, 0.0, text)


def _sort_entries(
    entries: list[tuple[dict[str, Any], dict[str, Any]]],
    order: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    with_id = [e for e in entries if _entry_id_key(e[0])[0] != 2]
    without_id = [e for e in entries if _entry_id_key(e[0])[0] == 2]
    ordered = sorted(with_id, key=lambda e: _entry_id_key(e[0]))
    if order == "desc":
        ordered.reverse()
    return ordered + sorted(without_id, key=lambda e: str(e[0]))


def _columns_from_entries(
    entries: list[tuple[dict[str, Any], dict[str, Any]]],
) -> list[str]:
    seen: set[str] = set()
    columns: list[str] = []
    for raw, _ in entries:
        if not isinstance(raw, dict):
            continue
        for key in raw.keys():
            ks = str(key)
            if ks not in seen:
                seen.add(ks)
                columns.append(ks)
    return columns


def _selection(
    code: Any,
    *,
    dataset: Any = None,
    metric: Any = "all",
    start: Any = None,
    end: Any = None,
    snapshot_date: Any = None,
    q: Any = None,
    level: Any = None,
    ng_only: Any = False,
    order: Any = "desc",
    weights: dict[str, Any] | None = None,
    dimension: Any = "incoming",
) -> dict[str, Any]:
    dim = _resolve_dimension(dimension)
    ds = _resolve_dataset(dataset, dim)
    canonical_metric, requested_metric = _resolve_metric(metric, ds)
    order_norm = _resolve_order(order)
    q_text = _text(q)
    if len(q_text) > MAX_Q_LENGTH:
        raise bad_param(f"搜索关键字过长（最多 {MAX_Q_LENGTH} 字符）")
    level_input = _text(level)
    if len(level_input) > MAX_LEVEL_LENGTH:
        raise bad_param(f"缺陷等级参数过长（最多 {MAX_LEVEL_LENGTH} 字符）")
    if level_input and not DATASET_SPECS[ds].get("supportsLevel", False):
        if ds == "quality_issue":
            raise bad_param("质量改进问题单不支持缺陷等级筛选")
        raise bad_param(f"{DATASET_SPECS[ds]['label']}不支持缺陷等级筛选")
    ng_flag = _as_bool(ng_only)

    ctx = _prepare(
        code, start, end, snapshot_date, weights,
        dimension=dim,
        need_snapshot=False,
        need_badness=ds in ("inspection", "badness"),
        need_reject_rows=dim == "change_claim" or ds == "reject",
        need_quality_rows=dim in ("rectify", "change_claim") or ds == "quality_issue",
    )
    target = ctx["target"]
    cfg = ctx["cfg"]
    level_map = cfg["defect_level_map"]
    target_level = (
        rules.normalize_defect_level(level_input, level_map)
        if level_input
        else None
    )

    entries = _build_entries(ds, ctx, target)
    columns = _columns_from_entries(entries)
    analysis = ctx.get("analysis")
    resolver = ctx["resolver"]

    def keep(raw: dict[str, Any], facts: dict[str, Any]) -> bool:
        tags = facts.get("metricTags") or []
        if canonical_metric != "all" and canonical_metric not in tags:
            return False
        if ng_flag and ds in ("inspection", "badness"):
            if not facts.get("lotIsNg"):
                return False
        if target_level is not None:
            if ds == "inspection":
                if target_level not in (facts.get("defectLevels") or []):
                    return False
            elif facts.get("normalizedLevel") != target_level:
                return False
        if q_text and not _row_matches_query(raw, facts, q_text.casefold()):
            return False
        return True

    filtered = [(raw, facts) for raw, facts in entries if keep(raw, facts)]
    ordered = _sort_entries(filtered, order_norm)
    total = len(ordered)

    supplier_name = ""
    if analysis is not None:
        supplier_name = analysis.display_name(target) or ""
    if not supplier_name:
        for key in ("processAnalysis", "deliveryAnalysis", "rectifyAnalysis", "changeClaimAnalysis"):
            obj = ctx.get(key)
            display = getattr(obj, "display_name", None) if obj is not None else None
            if callable(display):
                supplier_name = display(target) or ""
                if supplier_name:
                    break
    if not supplier_name:
        supplier_name = resolver.name_for(target) or ""
    if not supplier_name and ctx["snapshot"].get("available"):
        supplier_name = ctx["snapshot"].get("supplierName") or ""

    badness_diag = _badness_diagnostics(analysis, ctx, target)
    warnings = _collect_warnings(ctx, analysis)

    return {
        "ctx": ctx,
        "target": target,
        "dimension": dim,
        "supplier": {"code": target, "name": supplier_name},
        "dataset": ds,
        "datasetLabel": DATASET_SPECS[ds]["label"],
        "table": DATASET_SPECS[ds]["table"],
        "metric": canonical_metric,
        "requestedMetric": requested_metric,
        "filters": {
            "q": q_text,
            "ngOnly": ng_flag,
            "ngOnlyApplied": ds in ("inspection", "badness"),
            "level": target_level or "",
            "levelRaw": level_input,
            "order": order_norm,
        },
        "entries": ordered,
        "total": total,
        "columns": columns,
        "warnings": warnings,
        "badnessDiagnostics": badness_diag,
        "datasets": _datasets_meta(
            ctx, target,
            current_dataset=ds,
            current_count=len(entries),
        ),
        "analysis": analysis,
    }


def records(
    code: Any,
    *,
    dataset: Any = None,
    metric: Any = "all",
    start: Any = None,
    end: Any = None,
    snapshot_date: Any = None,
    q: Any = None,
    level: Any = None,
    ng_only: Any = False,
    order: Any = "desc",
    page: Any = 1,
    page_size: Any = 50,
    weights: dict[str, Any] | None = None,
    dimension: Any = "incoming",
) -> dict[str, Any]:
    """查询实时明细（分页）。返回原始字段 + ``_drilldown`` 上下文。"""
    sel = _selection(
        code, dataset=dataset, metric=metric, start=start, end=end,
        snapshot_date=snapshot_date, q=q, level=level, ng_only=ng_only,
        order=order, weights=weights, dimension=dimension,
    )
    p = max(1, _as_int(page, "page", 1))
    size = _as_int(page_size, "page_size", DEFAULT_PAGE_SIZE)
    if size < 1:
        size = 1
    if size > MAX_PAGE_SIZE:
        size = MAX_PAGE_SIZE

    entries = sel["entries"]
    total = int(sel["total"])
    offset = (p - 1) * size
    page_entries = entries[offset: offset + size]
    items: list[dict[str, Any]] = []
    for raw, facts in page_entries:
        item = _serialize_row(raw)
        item["_drilldown"] = _final_context(sel["dataset"], facts)
        items.append(item)

    total_pages = (total + size - 1) // size if total > 0 else 0
    ctx = sel["ctx"]
    return {
        "supplier": sel["supplier"],
        "dimension": sel["dimension"],
        "window": ctx["window"],
        "metricSource": "live_ods",
        "queryAt": _now_str(),
        "dataset": sel["dataset"],
        "datasetLabel": sel["datasetLabel"],
        "table": sel["table"],
        "metric": sel["metric"],
        "requestedMetric": sel["requestedMetric"],
        "filters": sel["filters"],
        "items": items,
        "total": total,
        "page": p,
        "pageSize": size,
        "totalPages": total_pages,
        "columns": sel["columns"],
        "warnings": sel["warnings"],
        "badnessDiagnostics": sel["badnessDiagnostics"],
        "datasets": sel["datasets"],
        "sources": ctx["sources"],
        "limits": ctx["limits"],
    }


# ============================================================
# CSV 导出
# ============================================================
_GENERIC_EXPORT_CONTEXT_COLS = (
    ("_drilldown_supplier_code", lambda f: f.get("supplierCode")),
    ("_drilldown_lot_key", lambda f: f.get("lotKey") or f.get("groupKey") or f.get("deliveryNo") or ""),
    (
        "_drilldown_metric_tags",
        lambda f: "|".join(str(t) for t in (f.get("metricTags") or [])),
    ),
)

_EXPORT_CONTEXT_COLS = (
    ("_drilldown_supplier_code", lambda f: f.get("supplierCode")),
    ("_drilldown_lot_key", lambda f: f.get("lotKey")),
    ("_drilldown_lot_is_ng", lambda f: f.get("lotIsNg")),
    ("_drilldown_normalized_level", lambda f: f.get("normalizedLevel")),
    (
        "_drilldown_is_critical",
        lambda f: (
            f.get("isCritical")
            if "isCritical" in f
            else f.get("hasCriticalDefect")
        ),
    ),
    ("_drilldown_is_repeat_lot", lambda f: f.get("isRepeatLot")),
    (
        "_drilldown_metric_tags",
        lambda f: "|".join(str(t) for t in (f.get("metricTags") or [])),
    ),
    ("_drilldown_inspection_id", lambda f: f.get("inspectionId")),
)


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _sanitize_filename(text: str) -> str:
    cleaned = _FILENAME_SAFE_RE.sub("_", text or "").strip(" ._")
    return (cleaned or "supplier_drilldown")[:120]


def _ascii_token(value: Any) -> str:
    token = re.sub(r"[^A-Za-z0-9._-]+", "_", _text(value))
    return token.strip("._") or "supplier"


def export_csv(
    code: Any,
    *,
    dataset: Any = None,
    metric: Any = "all",
    start: Any = None,
    end: Any = None,
    snapshot_date: Any = None,
    q: Any = None,
    level: Any = None,
    ng_only: Any = False,
    order: Any = "desc",
    weights: dict[str, Any] | None = None,
    max_export_rows: int = MAX_EXPORT_ROWS,
    dimension: Any = "incoming",
) -> dict[str, Any]:
    """按当前筛选导出 CSV（UTF-8 BOM；原始列在前，追溯列在后）。"""
    sel = _selection(
        code, dataset=dataset, metric=metric, start=start, end=end,
        snapshot_date=snapshot_date, q=q, level=level, ng_only=ng_only,
        order=order, weights=weights, dimension=dimension,
    )
    ctx = sel["ctx"]
    entries = sel["entries"]
    total = int(sel["total"])
    try:
        cap = max(1, int(max_export_rows or MAX_EXPORT_ROWS))
    except (TypeError, ValueError):
        cap = MAX_EXPORT_ROWS
    export_entries = entries[:cap]
    truncated = total > len(export_entries)
    warnings = list(sel["warnings"])
    if truncated:
        warnings.append({
            "code": "export_truncated",
            "message": (
                f"导出数据量超过上限 {cap} 行，已截断为前 {cap} 行"
                f"（总匹配 {total} 行），请缩小筛选范围后分批导出"
            ),
        })

    raw_columns = sel["columns"]
    generic_context = sel["dimension"] != "incoming"
    context_cols = _GENERIC_EXPORT_CONTEXT_COLS if generic_context else _EXPORT_CONTEXT_COLS
    header = list(raw_columns) + [name for name, _ in context_cols]
    if generic_context:
        header.append("_drilldown_context")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    for raw, facts in export_entries:
        raw_map = _serialize_row(raw)
        row_cells = [_csv_cell(raw_map.get(col)) for col in raw_columns]
        row_cells.extend(_csv_cell(getter(facts)) for _, getter in context_cols)
        if generic_context:
            row_cells.append(_csv_cell(_final_context(sel["dataset"], facts)))
        writer.writerow(row_cells)
    csv_text = "\ufeff" + buffer.getvalue()

    window = ctx["window"]
    metric_label = METRIC_LABELS.get(sel["metric"]) or sel["datasetLabel"]
    if sel["metric"] == "all":
        metric_label = sel["datasetLabel"]
    filename = _sanitize_filename(
        f"供应商_{sel['target']}_{metric_label}_{window['start']}_{window['end']}.csv"
    )
    ascii_filename = (
        f"supplier_{_ascii_token(sel['target'])}_{sel['metric']}_"
        f"{window['start']}_{window['end']}.csv"
    )
    return {
        "csv": csv_text,
        "filename": filename,
        "asciiFilename": ascii_filename,
        "supplier": sel["supplier"],
        "dimension": sel["dimension"],
        "window": window,
        "dataset": sel["dataset"],
        "datasetLabel": sel["datasetLabel"],
        "metric": sel["metric"],
        "requestedMetric": sel["requestedMetric"],
        "filters": sel["filters"],
        "columns": raw_columns,
        "exportColumns": header,
        "total": total,
        "exported": len(export_entries),
        "truncated": truncated,
        "warnings": warnings,
        "badnessDiagnostics": sel["badnessDiagnostics"],
        "queryAt": _now_str(),
    }
