# -*- coding: utf-8 -*-
"""services.evidence —— 区块链存证台账（存证 / 校验 / 补链 / 统计）。

为什么要这个模块
    文档 ``docs/存证溯源API接口文档.md`` 给的是**一堆 HTTP 接口**：
    上链、批量上链、按 dataId 查链上信息。但业务方真正要的是四件事：

    1. **存什么**——不能把整张表丢上链。这里把每个业务对象压成一份
       「规范化 JSON」（``sort_keys`` + 紧凑分隔符），再取 SHA-256。
       JSON 规范化保证**同一份数据在任何机器上哈希一致**，否则校验无意义。
    2. **存过什么**——``jac_evidence`` 台账一行一个对象，``(kind, ref_id)``
       唯一，重复提交是幂等更新而不是插新行。
    3. **现在还对不对**——按 ``dataId`` 回链上取 ``dataDetails``，重算哈希比对；
       文档里 ``dataHash`` 的算法**没有公开**，所以它只作辅助证据。
    4. **没上链的怎么办**——``status=failed/local_hash`` 的行可以补链
       （``retry`` / 定时补偿），失败原因落 ``last_error``，重启不丢。

状态机
    ``local_hash`` --submit--> ``pending`` --成功--> ``chained``
                                   ``--失败--> ``failed`` --retry--> ``pending`` ...
    ``chained`` --verify--> ``verified`` / ``mismatch``

与 ``mode`` 的关系
    行上的 ``mode`` 记录「这条是怎么链上的」：``local_hash``（只算哈希，没上链）、
    ``mock``（本地模拟链）、``baas``（真实网关）。列表里能清楚区分演示数据与
    真实存证，不会把 mock 当成果。

失败策略
    存证失败**不能**影响业务主流程：``submit`` 出问题只把行标 ``failed`` 并把
    原因写回台账；调用方拿到 ``status`` 自己决定要不要提示。
    配置缺失（如 live 模式没填凭据）抛 :class:`core.baas_config.BaaSConfigError`，
    路由层翻译成 ``503 STORE_UNAVAILABLE`` 并附「怎么配」的提示。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import sys
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable, Sequence

from core import baas_client, baas_config, config_env, db_driver
from core.baas_client import BaaSError
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, normalize_page, now, parse_time

__all__ = [
    "KINDS",
    "EvidenceError",
    "canonical_json",
    "sha256_hex",
    "build_payload",
    "CHAIN_DATA_FIELD",
    "_chain_data_text",
    "submit",
    "auto_submit",
    "submit_batch",
    "verify",
    "retry",
    "compensate",
    "list_page",
    "detail",
    "stats",
    "chain_info",
]

logger = logging.getLogger(__name__)

TABLE = "jac_evidence"

#: 支持的存证对象类型。``key_column`` 用于「只给 ref_id 时自动取证」；
#: 没有可靠来源的类型（trace / rca）只能由调用方显式传 ``payload``。
KINDS: dict[str, dict[str, Any]] = {
    "trace": {
        "label": "追溯链路",
        "table": None,
        "desc": "正向/反向追溯结果，由追溯页发起时提交明细",
    },
    "spc": {
        "label": "SPC 判异",
        "table": "jac_spc_violation",
        "keys": ("id",),
        "desc": "一条判异记录的完整快照",
    },
    "rca": {
        "label": "根因分析",
        "table": None,
        "desc": "根因结论与证据链，由分析页提交",
    },
    "rectify": {
        "label": "整改工单",
        "table": "jac_rectify_ticket",
        "keys": ("rw_no",),
        "desc": "8D 工单状态与措施快照",
    },
    "supplier": {
        "label": "供应商风险",
        "table": "jac_supplier_alert",
        "keys": ("alert_id",),
        "desc": "供应商风险预警与评级快照",
    },
    "inspect": {
        "label": "巡检结果",
        "table": "jac_inspect_run",
        "keys": ("run_id",),
        "desc": "一次巡检批次的命中情况",
    },
    "ts": {
        "label": "时序异常",
        "table": "jac_ts_anomaly_snapshot",
        "keys": ("snapshot_key",),
        "desc": "测点异常检测快照",
    },
    "report": {
        "label": "质量报告",
        "table": "jac_report",
        "keys": ("id",),
        "desc": "报告成品的元信息与摘要",
    },
}

#: 状态取值（`jac_evidence.status`）
ST_LOCAL = "local_hash"
ST_PENDING = "pending"
ST_CHAINED = "chained"
ST_FAILED = "failed"
ST_VERIFIED = "verified"
ST_MISMATCH = "mismatch"

#: 校验结论（`jac_evidence.verify_result`）
VR_OK = "ok"
VR_NOT_FOUND = "not_on_chain"
VR_DETAIL_MISMATCH = "detail_mismatch"
VR_HASH_MISMATCH = "hash_mismatch"

_MAX_PAYLOAD_CHARS = 400_000  # MEDIUMTEXT 余量充足，但别让单条存证撑爆日志/内存


class EvidenceError(RuntimeError):
    """业务层可读错误（``kind`` 非法 / 找不到对象 / 对象不存在）。"""

    def __init__(self, message: str, *, code: str = "bad_request") -> None:
        super().__init__(message)
        self.code = code


# ============================================================
# 规范化与哈希
# ============================================================
def canonical_json(obj: Any) -> str:
    """规范化 JSON：键排序 + 紧凑分隔符 + 保留中文。

    三个参数缺一不可，否则「同样的数据哈希不同」：
      * ``sort_keys=True`` —— 字典插入顺序不参与哈希；
      * ``separators=(",", ":")`` —— 不留空格，避免格式化差异；
      * ``ensure_ascii=False`` —— 中文按 UTF-8 原样编码，和环境 locale 无关。
    """
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      default=_json_default)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, timedelta):
        return value.total_seconds()
    return str(value)


def _sanitize(value: Any) -> Any:
    """把驱动返回值转成可 JSON 化的稳定形式。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, (list, tuple)):
        return [_sanitize(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _sanitize(v) for k, v in value.items()}
    return str(value)


def _sanitize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {str(k): _sanitize(v) for k, v in (row or {}).items()}


# ============================================================
# 取证（payload 构造）
# ============================================================
def _fetch_row(table: str, ref_id: str, keys: Sequence[str] = ()) -> dict[str, Any] | None:
    """按类型声明的业务键（缺省 ``id`` 及通用候选键）取一行。"""
    candidates = list(keys) if keys else [
        "id", "ticket_no", "plan_id", "batch_id", "code", "report_no", "name",
    ]
    for column in dict.fromkeys(candidates):
        try:
            row = dao_base.query_one(
                f"SELECT * FROM {table} WHERE {column} = %s LIMIT 1", (ref_id,)
            )
        except Exception as exc:  # noqa: BLE001 - 列不存在/类型不符都只是「换一列试」
            logger.debug("[evidence] 取证失败 table=%s column=%s: %s", table, column, exc)
            continue
        if row:
            return row
    return None


def build_payload(kind: str, ref_id: str) -> dict[str, Any]:
    """构造被存证内容。取不到明细时**降级**而不是报错。

    降级也照样上链：链上留的是「谁在什么时间对哪个对象做了存证」这个事实，
    明细缺失会在 payload 里写明 ``unavailable``，反而便于事后追责。
    """
    ref_id = str(ref_id or "").strip()
    if not ref_id:
        raise EvidenceError("ref_id 不能为空")
    spec = KINDS.get(kind)
    if spec is None:
        raise EvidenceError(f"不支持的存证类型：{kind}（可选：{', '.join(KINDS)}）")

    base: dict[str, Any] = {
        "kind": kind,
        "kindLabel": spec["label"],
        "refId": ref_id,
        "generatedAt": now().isoformat(sep=" ", timespec="seconds"),
        "schemaVersion": 1,
    }

    table = spec.get("table")
    if not table:
        base["unavailable"] = "该类型需在提交时显式提供 payload（无统一数据来源）"
        return base

    row = _fetch_row(str(table), ref_id, spec.get("keys") or ())
    if not row:
        base["unavailable"] = f"{table} 中未找到 {ref_id}"
        return base

    occurred = _pick_time(row)
    base["source"] = table
    base["detail"] = _sanitize_row(row)
    if occurred:
        base["occurredAt"] = occurred
    return base


def _pick_time(row: dict[str, Any]) -> str | None:
    for key in ("occurred_at", "created_at", "started_at", "run_at", "updated_at",
                "chained_at", "reported_at"):
        value = row.get(key)
        if isinstance(value, datetime):
            return value.isoformat(sep=" ", timespec="seconds")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


# ============================================================
# 台账读写
# ============================================================
_COLUMNS = (
    "kind", "ref_id", "summary", "occurred_at", "sha256", "payload", "mode",
    "encrypt_flag", "data_id", "chain_hash", "block_number", "chain_time", "account",
    "status", "attempts", "last_error", "batch_id", "verified_at", "verify_result",
    "chained_at",
)

_LIST_COLUMNS = (
    "id", "kind", "ref_id", "summary", "occurred_at", "sha256", "mode", "status",
    "data_id", "chain_hash", "block_number", "chain_time", "account", "attempts",
    "last_error", "batch_id", "verified_at", "verify_result", "chained_at",
)


def _row_exists(kind: str, ref_id: str) -> bool:
    """``(kind, ref_id)`` 是否已在台账里（唯一键维度）。

    跨库要点：**不能**用 UPDATE 的 affected rows 代替这个探测，原因见
    :func:`_write_row` 的说明。这里只查主键维度的 ``1``，代价是一次主键
    唯一索引命中，可以忽略。
    """
    row = dao_base.query_one(
        f"SELECT 1 AS n FROM {TABLE} WHERE kind = %s AND ref_id = %s",
        (kind, ref_id),
    )
    return row is not None


def _update(data: dict[str, Any], cols: Sequence[str]) -> int:
    """按 ``(kind, ref_id)`` 更新非键列，返回**驱动给出的**受影响行数。"""
    sets = ", ".join(f"{c} = %s" for c in cols if c not in ("kind", "ref_id"))
    if not sets:  # 只有键，没有更新列
        return 0
    values = [data[c] for c in cols if c not in ("kind", "ref_id")]
    return dao_base.execute(
        f"UPDATE {TABLE} SET {sets} WHERE kind = %s AND ref_id = %s",
        values + [data["kind"], data["ref_id"]],
    )


def _write_row(data: dict[str, Any], *, insert: bool) -> None:
    """显式 UPDATE / INSERT，不用 ``dao.upsert``（它写死了 MySQL 反引号）。

    为什么不能靠 affected rows 判断「行不存在」
        MySQL（pymysql 未开 ``CLIENT_FOUND_ROWS``）返回的是**改变行数**：
        值一模一样时是 0。GaussDB / PostgreSQL 返回的是**匹配行数**：命中即 1。
        早期写法 ``if affected: return`` + 兜底 INSERT，在 MySQL 上重复提交
        **完全相同的 payload** 会走到 INSERT，撞唯一键
        ``jac_evidence_uk_kind_ref`` 报 1062（GaussDB 上反而看不出问题）。
        所以 affected 为 0 时必须**再探测一次行是否存在**，存在就结束。

    ``insert=True`` 且撞唯一键时（并发同键提交同时判「不存在」）退回 UPDATE，
    保证 ``(kind, ref_id)`` 仍然只留一行；异常用
    :func:`core.db_driver.error_info` 归一判断，不写死错误码。
    """
    cols = [c for c in data if c in _COLUMNS]
    if not cols:
        raise EvidenceError("没有可写入的列")
    if not insert:
        if _update(data, cols):
            return
        if _row_exists(data["kind"], data["ref_id"]):
            return  # UPDATE 命中但值未变（MySQL 返回 0），行是存在的
    params = [data[c] for c in cols]
    placeholders = ", ".join(["%s"] * len(cols))
    try:
        dao_base.execute(
            f"INSERT INTO {TABLE} ({', '.join(cols)}) VALUES ({placeholders})", params
        )
    except Exception as exc:  # noqa: BLE001 - 只吞唯一键冲突
        if not db_driver.is_duplicate_key(exc):
            raise
        logger.info("存证台账并发插入冲突，退回更新 | kind=%s ref=%s",
                    data.get("kind"), data.get("ref_id"))
        _update(data, cols)


def _upsert(data: dict[str, Any]) -> None:
    """先 UPDATE 再 INSERT（同一 ``(kind, ref_id)`` 只留一行）。"""
    _write_row(data, insert=False)


def _get_row(kind: str, ref_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {', '.join(_LIST_COLUMNS)}, payload FROM {TABLE} "
        "WHERE kind = %s AND ref_id = %s",
        (kind, ref_id),
    )


def _evidence_section() -> dict[str, Any]:
    try:
        doc = config_env.load_config_json("baas_config")
    except Exception:  # noqa: BLE001
        return {}
    seg = doc.get("evidence") if isinstance(doc, dict) else None
    return {k: v for k, v in (seg or {}).items() if not str(k).startswith("_")} \
        if isinstance(seg, dict) else {}


def _under_test() -> bool:
    """pytest / ``JAC_ENV=test`` 下不自动补链（避免测试里偷偷打网关）。"""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    if os.environ.get("JAC_ENV", "").strip().lower() == "test":
        return True
    return "pytest" in sys.modules


def auto_compensate_enabled() -> bool:
    raw = os.environ.get("JAC_EVIDENCE_AUTO_COMPENSATE")
    if raw not in (None, ""):
        flag = str(raw).strip().lower() not in ("0", "false", "no", "off")
        # 即使是环境变量显式开启，测试下也不补链（否则单测会偷偷打网关）
        return flag and not _under_test()
    flag = _evidence_section().get("auto_compensate")
    if flag is None:
        # 未显式配置：生产开，其它关
        return config_env.current_env() == "prod" and not _under_test()
    return bool(flag) and not _under_test()


# ============================================================
# 上链
# ============================================================
def _mode_label(cfg: Any) -> str:
    return "mock" if getattr(cfg, "is_mock", True) else "baas"


def _record_patch(record: baas_client.ChainRecord, *, mode: str, batch_id: str) -> dict[str, Any]:
    return {
        "mode": mode,
        "status": ST_CHAINED,
        "data_id": record.data_id,
        "chain_hash": record.chain_hash,
        "block_number": record.block_number,
        "chain_time": record.chain_time,
        "account": record.account,
        "batch_id": batch_id,
        "last_error": None,
        "verify_result": None,
    }


def _prepare(kind: str, ref_id: str, *, payload: Any = None, summary: str | None = None,
             occurred_at: Any = None) -> dict[str, Any]:
    """把一次提交规整成待写台账的一行（并算好哈希）。"""
    body = payload if payload is not None else build_payload(kind, ref_id)
    text = canonical_json(body)
    if len(text) > _MAX_PAYLOAD_CHARS:
        raise EvidenceError(
            f"存证内容过大（{len(text)} 字符 > {_MAX_PAYLOAD_CHARS}），请只提交关键字段"
        )
    label = KINDS.get(kind, {}).get("label", kind)
    occ_raw = occurred_at
    if not occ_raw and isinstance(body, dict):
        occ_raw = body.get("occurredAt") or body.get("generatedAt")
    occ = parse_time(occ_raw) if occ_raw else None
    return {
        "kind": kind,
        "ref_id": str(ref_id),
        "summary": (str(summary).strip()[:512] if summary else f"{label} {ref_id}")[:512],
        "occurred_at": occ or None,
        "sha256": sha256_hex(text),
        "payload": text,
        "mode": "local_hash",
        "encrypt_flag": 0,
        "status": ST_LOCAL,
        "attempts": 0,
        "last_error": None,
    }


#: 上链数据固定外层字段名（协议侧要求：JSON 对象顶层必须含该键，值为任意字符串）
CHAIN_DATA_FIELD = "ceshiziduan"


def _chain_data_text(payload_text: str) -> str:
    """把台账明文 payload 包成上链数据 ``{"ceshiziduan": "<字符串>"}``。

    台账仍保存原始 payload（便于详情查看与复算哈希），真正发给 BaaS 网关的
    ``data`` 必须是只含 ``ceshiziduan`` 键的 JSON 对象，值为字符串。
    """
    return canonical_json({CHAIN_DATA_FIELD: str(payload_text or "")})


def _chain_one(data: dict[str, Any]) -> dict[str, Any]:
    """单条上链（走 ``upChain``，能拿到 hash）。失败只标状态，不抛。"""
    cfg = baas_client.resolve_config()
    data["status"] = ST_PENDING
    data["attempts"] = int(data.get("attempts") or 0) + 1
    started = time.monotonic()
    try:
        record = baas_client.up_chain(
            cfg, _chain_data_text(data["payload"]),
            third_business_key=f"{data['kind']}:{data['ref_id']}",
            data_id=data.get("data_id"),
        )
    except BaaSError as exc:
        data["status"] = ST_FAILED
        data["last_error"] = str(exc)[:512]
        # 内部标记：仅用于本次 retry 循环判断是否属于网关级可达性故障
        data["_retryable"] = bool(getattr(exc, "retryable", False))
        logger.warning(
            "[evidence] 上链失败 | kind=%s ref_id=%s mode=%s attempt=%d "
            "sha256=%s elapsed_ms=%.1f err=%s",
            data["kind"], data["ref_id"], _mode_label(cfg),
            int(data.get("attempts") or 0), str(data.get("sha256") or "")[:12],
            (time.monotonic() - started) * 1000, exc,
        )
        return data
    data.pop("_retryable", None)
    data.update(_record_patch(record, mode=_mode_label(cfg), batch_id=""))
    logger.info(
        "[evidence] 上链成功 | kind=%s ref_id=%s mode=%s data_id=%s block=%s "
        "account=%s sha256=%s elapsed_ms=%.1f",
        data["kind"], data["ref_id"], _mode_label(cfg), record.data_id,
        record.block_number, (str(record.account or "")[:16] or "-"),
        str(data.get("sha256") or "")[:12], (time.monotonic() - started) * 1000,
    )
    return data


def submit(kind: str, ref_id: str, *, payload: Any = None, summary: str | None = None,
           occurred_at: Any = None, chain: bool = True) -> dict[str, Any]:
    """登记一条存证；``chain=True`` 时立刻尝试上链。

    幂等：同一 ``(kind, ref_id)`` 重复提交只更新内容与哈希，不新增行。
    已上链的行再次提交会把状态打回 ``local_hash``（内容变了，旧凭据自然失效）。
    """
    data = _prepare(kind, ref_id, payload=payload, summary=summary, occurred_at=occurred_at)
    logger.info(
        "[evidence] 提交存证 | kind=%s ref_id=%s chain=%s sha256=%s payload_bytes=%d",
        kind, ref_id, chain, str(data.get("sha256") or "")[:12],
        len(data.get("payload") or ""),
    )
    if not chain:
        _upsert(data)
        return {"ok": True, "item": _public(data), "chained": False}
    try:
        _chain_one(data)
    except Exception as exc:  # noqa: BLE001 - 配置错误要让调用方看到
        logger.error(
            "[evidence] 提交存证异常（配置/网关） | kind=%s ref_id=%s err=%s: %s",
            kind, ref_id, type(exc).__name__, exc,
        )
        _upsert(data)
        raise exc
    _upsert(data)
    return {
        "ok": data["status"] == ST_CHAINED,
        "item": _public(data),
        "chained": data["status"] == ST_CHAINED,
    }


# ── 自动上链后台队列 ──
# 之前每次 auto_submit 都直接起一个线程打 BaaS：巡检一次可能写入上百条 ts
# 异常存证，几十个并发请求瞬间把网关打满，表现为 HTTP 200 但业务返回
# “请求失败”，台账里全是 failed、看不到 dataId/区块号/交易哈希。
# 现在改为固定 2 个 daemon worker 的串行队列，削峰且不阻塞业务接口。
_AUTO_QUEUE: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=5000)
_AUTO_PENDING: set[str] = set()
_AUTO_LOCK = threading.Lock()
_AUTO_WORKERS_STARTED = False
_AUTO_WORKER_COUNT = 2
#: 网关级失败后的熔断冷却截止时间（time.monotonic）；期间排队任务保留 local_hash，
#: 不继续逐条打网关，避免一次巡检把 200 条记录都卡在 15s×3 超时上。
_AUTO_COOLDOWN_UNTIL = 0.0
_AUTO_COOLDOWN_SECONDS = 30.0


def _auto_key(row: dict[str, Any]) -> str:
    return f"{row.get('kind')}:{row.get('ref_id')}"


def _auto_workers() -> None:
    global _AUTO_WORKERS_STARTED
    if _AUTO_WORKERS_STARTED:
        return
    with _AUTO_LOCK:
        if _AUTO_WORKERS_STARTED:
            return
        for idx in range(_AUTO_WORKER_COUNT):
            threading.Thread(
                target=_auto_worker, daemon=True,
                name=f"evidence-worker-{idx + 1}",
            ).start()
        _AUTO_WORKERS_STARTED = True


def _auto_worker() -> None:
    global _AUTO_COOLDOWN_UNTIL
    while True:
        row = _AUTO_QUEUE.get()
        key = _auto_key(row)
        kind = str(row.get("kind") or "")
        rid = str(row.get("ref_id") or "")
        try:
            if time.monotonic() < _AUTO_COOLDOWN_UNTIL:
                # 网关刚发生整体性故障：保留该行 local_hash，交给后续补偿/手动补链
                logger.debug("[evidence] 网关冷却中，跳过自动上链 | kind=%s ref_id=%s", kind, rid)
                continue
            _chain_one(row)
            if row.get("_retryable"):
                _AUTO_COOLDOWN_UNTIL = time.monotonic() + _AUTO_COOLDOWN_SECONDS
        except Exception as exc:  # noqa: BLE001
            row["status"] = ST_FAILED
            row["last_error"] = str(exc)[:512]
            logger.warning("[evidence] 自动上链异常 | kind=%s ref_id=%s err=%s: %s",
                           kind, rid, type(exc).__name__, exc)
            _AUTO_COOLDOWN_UNTIL = time.monotonic() + _AUTO_COOLDOWN_SECONDS
        else:
            try:
                _upsert(row)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[evidence] 自动上链台账回写失败 | kind=%s ref_id=%s err=%s",
                               kind, rid, exc)
        finally:
            with _AUTO_LOCK:
                _AUTO_PENDING.discard(key)
            _AUTO_QUEUE.task_done()


def _enqueue_auto_chain(data: dict[str, Any]) -> bool:
    """入队自动上链任务；同一 (kind, ref_id) 已在队列中则跳过重复排队。"""
    _auto_workers()
    key = _auto_key(data)
    with _AUTO_LOCK:
        if key in _AUTO_PENDING:
            return False
        _AUTO_PENDING.add(key)
    try:
        _AUTO_QUEUE.put_nowait(data)
    except queue.Full:
        with _AUTO_LOCK:
            _AUTO_PENDING.discard(key)
        logger.warning("[evidence] 自动上链队列已满，稍后由补偿任务重试 | kind=%s ref_id=%s",
                       data.get("kind"), data.get("ref_id"))
        return False
    return True


def auto_submit(kind: str, ref_id: Any, *, payload: Any = None,
                summary: str | None = None, occurred_at: Any = None) -> dict[str, Any] | None:
    """业务动作后自动上链（尽力而为，绝不抛异常、不阻断主流程）。

    幂等：同一 ``(kind, ref_id)`` 内容哈希未变且已上链/已核验时跳过，避免
    重复更新工单状态时无谓重链。
    """
    try:
        # pytest 下不自动写台账/打网关（避免回归用例污染演示库）
        if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
            return None
        if not baas_config.enabled():
            return None
        rid = str(ref_id or "").strip()
        if not rid or kind not in KINDS:
            return None
        data = _prepare(kind, rid, payload=payload, summary=summary,
                        occurred_at=occurred_at)
        existing = dao_base.query_one(
            f"SELECT sha256, status FROM {TABLE} WHERE kind = %s AND ref_id = %s",
            (kind, rid),
        )
        if (existing
                and existing.get("sha256") == data["sha256"]
                and existing.get("status") in (ST_CHAINED, ST_VERIFIED)):
            logger.info("[evidence] 自动上链跳过（内容未变且已上链）| kind=%s ref_id=%s", kind, rid)
            return None
        if baas_config.mode() == "mock":
            return submit(kind, rid, payload=payload, summary=summary,
                          occurred_at=occurred_at, chain=True)
        # 真实网关：先落「仅算哈希」台账，再由后台线程上链，避免网关抖动
        # 阻塞业务接口（上链失败只更新该行的 status/last_error）。
        data["summary"] = (str(summary).strip()[:512] if summary
                           else data.get("summary") or f"{KINDS.get(kind, {}).get('label', kind)} {rid}")[:512]
        _upsert(data)

        _enqueue_auto_chain(data)
        return {"ok": True, "item": _public(data), "chained": False}
    except Exception as exc:  # noqa: BLE001 - 存证失败只记日志，不影响业务
        logger.warning(
            "[evidence] 自动上链失败（不影响业务）| kind=%s ref_id=%s err=%s: %s",
            kind, ref_id, type(exc).__name__, exc,
        )
        return None


def submit_batch(kind: str, ref_ids: Sequence[str], *, payloads: dict[str, Any] | None = None,
                 chain: bool = True) -> dict[str, Any]:
    """批量存证（走 ``batchUpChain``，按 ``cfg.batch_size`` 切片）。

    返回值按 ``ref_id`` 聚合，失败条目带 ``last_error``，方便前端逐条展示。
    """
    if kind not in KINDS:
        raise EvidenceError(f"不支持的存证类型：{kind}（可选：{', '.join(KINDS)}）")
    ids = [str(i).strip() for i in ref_ids if str(i or "").strip()]
    if not ids:
        raise EvidenceError("ref_ids 不能为空")
    if len(ids) > 200:
        raise EvidenceError("单次批量存证最多 200 条")
    payloads = payloads or {}

    rows = [_prepare(kind, ref_id, payload=payloads.get(ref_id)) for ref_id in ids]
    if not chain:
        for row in rows:
            _upsert(row)
        logger.info(
            "[evidence] 批量存证（仅算哈希） | kind=%s total=%d", kind, len(rows),
        )
        return {"ok": True, "total": len(rows),
                "items": [_public(r) for r in rows], "chained": 0}

    cfg = baas_client.resolve_config()
    batch_id = uuid.uuid4().hex[:24]
    chained = 0
    size = max(20, min(50, int(cfg.batch_size or 30)))
    started = time.monotonic()
    logger.info(
        "[evidence] 批量存证开始 | kind=%s total=%d batch_id=%s mode=%s batch_size=%d "
        "chunks=%d",
        kind, len(rows), batch_id, _mode_label(cfg), size,
        (len(rows) + size - 1) // size,
    )
    for start in range(0, len(rows), size):
        chunk = rows[start:start + size]
        items = [{
            "data": _chain_data_text(row["payload"]),
            "encryptFlag": 0,
            "thirdBusinessKey": f"{row['kind']}:{row['ref_id']}",
        } for row in chunk]
        chunk_started = time.monotonic()
        try:
            records, _account = baas_client.batch_up_chain(cfg, items, batch_id=batch_id)
        except BaaSError as exc:
            for row in chunk:
                row["status"] = ST_FAILED
                row["attempts"] = int(row.get("attempts") or 0) + 1
                row["last_error"] = str(exc)[:512]
            logger.warning(
                "[evidence] 批量上链分片失败 | batch_id=%s kind=%s range=%d-%d size=%d "
                "elapsed_ms=%.1f err=%s",
                batch_id, kind, start, start + len(chunk) - 1, len(chunk),
                (time.monotonic() - chunk_started) * 1000, exc,
            )
            continue
        by_key = {}
        for record in records:
            key = str(record.raw.get("thirdBusinessKey") or "")
            if key:
                by_key[key] = record
        for row in chunk:
            key = f"{row['kind']}:{row['ref_id']}"
            row["attempts"] = int(row.get("attempts") or 0) + 1
            record = by_key.get(key)
            if record is None:
                row["status"] = ST_FAILED
                row["last_error"] = "批量上链未返回该条结果"
                continue
            row.update(_record_patch(record, mode=_mode_label(cfg), batch_id=batch_id))
            chained += 1
        logger.info(
            "[evidence] 批量上链分片完成 | batch_id=%s kind=%s range=%d-%d returned=%d "
            "elapsed_ms=%.1f data_ids=%s",
            batch_id, kind, start, start + len(chunk) - 1, len(records),
            (time.monotonic() - chunk_started) * 1000,
            [str(r.raw.get("dataId") or r.data_id or "")[:16] for r in records[:5]],
        )

    failed = len(rows) - chained
    for row in rows:
        _upsert(row)
    logger.info(
        "[evidence] 批量存证完成 | kind=%s total=%d chained=%d failed=%d batch_id=%s "
        "mode=%s elapsed_ms=%.1f",
        kind, len(rows), chained, failed, batch_id, _mode_label(cfg),
        (time.monotonic() - started) * 1000,
    )
    if failed:
        logger.warning(
            "[evidence] 批量存证存在失败条目 | kind=%s batch_id=%s failed=%d errors=%s",
            kind, batch_id, failed,
            [f"{r['ref_id']}:{str(r.get('last_error') or '')[:60]}"
             for r in rows if r["status"] != ST_CHAINED][:10],
        )
    return {
        "ok": chained == len(rows),
        "total": len(rows),
        "chained": chained,
        "failed": len(rows) - chained,
        "batchId": batch_id,
        "items": [_public(r) for r in rows],
    }


def retry(kind: str | None = None, ref_id: str | None = None, *,
          limit: int = 20, max_attempts: int | None = None,
          window_days: int | None = None) -> dict[str, Any]:
    """补链：对 ``failed`` / ``local_hash`` 的行重新上链。

    ``max_attempts`` / ``window_days`` 供自动补链（:func:`compensate`）约束：
    尝试次数达到上限或超出时间窗的行不再自动重试，避免失败行无限重试。
    """
    limit = max(1, min(200, int(limit or 20)))
    sql = (
        f"SELECT {', '.join(_COLUMNS)} FROM {TABLE} "
        "WHERE status IN (%s, %s)"
    )
    params: list[Any] = [ST_FAILED, ST_LOCAL]
    if kind:
        sql += " AND kind = %s"
        params.append(kind)
    if ref_id:
        sql += " AND ref_id = %s"
        params.append(ref_id)
    if max_attempts is not None:
        sql += " AND attempts < %s"
        params.append(max(1, int(max_attempts)))
    if window_days is not None:
        sql += " AND (occurred_at IS NULL OR occurred_at >= %s)"
        params.append(now() - timedelta(days=max(1, int(window_days))))
    sql += " ORDER BY chained_at ASC LIMIT " + str(limit)
    rows = dao_base.query(sql, params) or []
    if not rows:
        logger.info(
            "[evidence] 补链：无待补链记录 | kind=%s ref_id=%s limit=%d",
            kind or "全部", ref_id or "全部", limit,
        )
        return {"ok": True, "retried": 0, "chained": 0, "failed": 0, "items": []}

    logger.info(
        "[evidence] 补链开始 | kind=%s ref_id=%s selected=%d limit=%d statuses=%s",
        kind or "全部", ref_id or "全部", len(rows), limit, [ST_FAILED, ST_LOCAL],
    )
    ok = 0
    failed = 0
    items: list[dict[str, Any]] = []
    aborted = 0
    for idx, row in enumerate(rows):
        data = dict(row)
        _chain_one(data)
        retryable = bool(data.pop("_retryable", False))
        _upsert(data)
        if data["status"] == ST_CHAINED:
            ok += 1
        else:
            failed += 1
            logger.warning(
                "[evidence] 补链仍失败 | kind=%s ref_id=%s attempts=%s err=%s",
                data.get("kind"), data.get("ref_id"), data.get("attempts"),
                str(data.get("last_error") or "")[:200],
            )
        items.append(_public(data))
        if retryable:
            # 网关不可达/5xx 属于整体故障：继续对剩余行逐条超时没有意义，
            # 保留它们原状态，留待下次补偿/手动补链。
            aborted = len(rows) - idx - 1
            if aborted > 0:
                logger.warning(
                    "[evidence] 补链中止：网关不可达，剩余 %d 条留待下次补偿 | err=%s",
                    aborted, str(data.get("last_error") or "")[:160],
                )
            break
    logger.info(
        "[evidence] 补链完成 | kind=%s ref_id=%s retried=%d chained=%d failed=%d aborted=%d",
        kind or "全部", ref_id or "全部", len(items), ok, failed, aborted,
    )
    return {"ok": failed == 0, "retried": len(items), "chained": ok, "failed": failed,
            "aborted": aborted, "items": items}


def compensate() -> dict[str, Any]:
    """API 入口处的**惰性**补偿（不开后台线程）。

    只在 :func:`auto_compensate_enabled` 为真时跑，并且每次最多
    ``evidence.compensate_limit`` 条 —— 有界、可预期，不干扰巡检调度器。
    """
    if not auto_compensate_enabled() or not baas_config.enabled():
        return {"skipped": True}
    section = _evidence_section()
    limit = int(section.get("compensate_limit") or 20)
    max_attempts = section.get("max_attempts")
    window_days = section.get("compensate_window_days")
    logger.info(
        "[evidence] 惰性补链触发 | limit=%d max_attempts=%s window_days=%s",
        limit, max_attempts, window_days,
    )
    try:
        return retry(limit=limit, max_attempts=max_attempts, window_days=window_days)
    except Exception as exc:  # noqa: BLE001 - 补偿失败绝不影响主请求
        logger.warning("[evidence] 惰性补链跳过：%s: %s", type(exc).__name__, exc)
        return {"skipped": True, "error": str(exc)}


# ============================================================
# 校验
# ============================================================
def _unwrap_details(value: Any) -> str:
    """``dataDetails`` 可能是原文、也可能是被再包一层的 JSON 字符串。"""
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
        stripped = text.strip()
        if stripped.startswith('"') and stripped.endswith('"'):
            try:
                inner = json.loads(stripped)
                if isinstance(inner, str):
                    return inner
            except ValueError:
                pass
        return text
    if isinstance(value, (dict, list)):
        return canonical_json(value)
    return str(value)


def _extract_chain_data(details: str) -> str:
    """从链上 ``dataDetails`` 提取业务明文。

    新数据外层是 ``{"ceshiziduan": "<payload 字符串>"}``，比对哈希时取内层
    字符串；历史旧数据不带该外层的原样返回，保证兼容。
    """
    text = str(details or "")
    stripped = text.strip()
    if not stripped.startswith("{"):
        return text
    try:
        obj = json.loads(stripped)
    except (ValueError, TypeError):
        return text
    if (isinstance(obj, dict) and set(obj.keys()) == {CHAIN_DATA_FIELD}
            and isinstance(obj.get(CHAIN_DATA_FIELD), str)):
        return obj[CHAIN_DATA_FIELD]
    return text


def _compare(row: dict[str, Any], info: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """比对单条链上信息与台账记录。返回 ``(verify_result, 证据)``。"""
    details = _unwrap_details(info.get("dataDetails"))
    plain = _extract_chain_data(details)
    local_hash = sha256_hex(plain) if plain else ""
    expected = str(row.get("sha256") or "")
    chain_hash = str(info.get("dataHash") or info.get("hash") or "")
    evidence = {
        "localSha256": expected,
        "recomputedSha256": local_hash or None,
        "chainHash": chain_hash or None,
        "detailMatched": bool(local_hash) and local_hash == expected,
        # dataHash 算法未公开 → 只做提示，不作为判定依据
        "hashConsistent": (chain_hash == row.get("chain_hash")) if chain_hash and row.get("chain_hash") else None,
    }
    if not details:
        return VR_DETAIL_MISMATCH, evidence
    if evidence["detailMatched"]:
        return VR_OK, evidence
    return VR_DETAIL_MISMATCH, evidence


def verify(kind: str | None = None, ref_id: str | None = None, *,
           limit: int = 200) -> dict[str, Any]:
    """回链上校验：重算 ``dataDetails`` 哈希并与台账比对。

    ``dataDetails`` 重算哈希是**主判据**；``dataHash`` 因算法未公开只作辅助。
    """
    limit = max(1, min(500, int(limit or 200)))
    sql = (
        f"SELECT {', '.join(_LIST_COLUMNS)} FROM {TABLE} "
        "WHERE data_id IS NOT NULL AND data_id <> ''"
    )
    params: list[Any] = []
    if kind:
        sql += " AND kind = %s"
        params.append(kind)
    if ref_id:
        sql += " AND ref_id = %s"
        params.append(ref_id)
    sql += " ORDER BY chained_at DESC LIMIT " + str(limit)
    rows = dao_base.query(sql, params) or []
    if not rows:
        logger.info(
            "[evidence] 校验：无可校验记录（未上链） | kind=%s ref_id=%s limit=%d",
            kind or "全部", ref_id or "全部", limit,
        )
        return {"ok": True, "checked": 0, "verified": 0, "mismatch": 0, "missing": 0,
                "items": []}

    cfg = baas_client.resolve_config()
    size = max(1, min(1000, int(cfg.verify_batch_size or 200)))
    started = time.monotonic()
    logger.info(
        "[evidence] 校验开始 | kind=%s ref_id=%s checked=%d mode=%s batch_size=%d",
        kind or "全部", ref_id or "全部", len(rows), cfg.mode, size,
    )
    info_by_id: dict[str, dict[str, Any]] = {}
    for start in range(0, len(rows), size):
        ids = [str(r.get("data_id")) for r in rows[start:start + size] if r.get("data_id")]
        chunk_started = time.monotonic()
        try:
            got = 0
            for info in baas_client.trace_info_list(cfg, ids):
                got += 1
                data_id = str(info.get("dataId") or "")
                if data_id:
                    info_by_id[data_id] = info
        except BaaSError as exc:
            logger.warning(
                "[evidence] 校验查询失败 | kind=%s range=%d-%d ids=%d mode=%s err=%s",
                kind or "全部", start, start + len(ids) - 1, len(ids), cfg.mode, exc,
            )
            raise
        logger.info(
            "[evidence] 校验分片回查 | kind=%s range=%d-%d requested=%d returned=%d "
            "elapsed_ms=%.1f",
            kind or "全部", start, start + len(ids) - 1, len(ids), got,
            (time.monotonic() - chunk_started) * 1000,
        )

    verified = mismatch = missing = 0
    items: list[dict[str, Any]] = []
    stamp = now()
    for row in rows:
        info = info_by_id.get(str(row.get("data_id")))
        if not info:
            missing += 1
            result, evidence = VR_NOT_FOUND, {}
            new_status = ST_FAILED
        else:
            result, evidence = _compare(row, info)
            new_status = ST_VERIFIED if result == VR_OK else ST_MISMATCH
            if result == VR_OK:
                verified += 1
            else:
                mismatch += 1
        patch = {
            "kind": row["kind"], "ref_id": row["ref_id"],
            "status": new_status, "verify_result": result, "verified_at": stamp,
            "block_number": (info.get("blockNumber") or row.get("block_number"))
            if info else row.get("block_number"),
            "chain_hash": (str(info.get("dataHash") or info.get("hash"))
                           if info and (info.get("dataHash") or info.get("hash"))
                           else row.get("chain_hash")),
            "chain_time": (_chain_time_of(info) if info else row.get("chain_time")),
        }
        _write_row(patch, insert=False)
        if result != VR_OK:
            logger.warning(
                "[evidence] 校验异常 | kind=%s ref_id=%s data_id=%s result=%s "
                "local_sha=%s recomputed=%s chain_hash=%s block=%s",
                row["kind"], row["ref_id"], row.get("data_id"), result,
                str(evidence.get("localSha256") or "")[:12],
                str(evidence.get("recomputedSha256") or "")[:12],
                str(evidence.get("chainHash") or "")[:16],
                patch.get("block_number"),
            )
        items.append({
            "kind": row["kind"], "refId": row["ref_id"], "summary": row.get("summary"),
            "dataId": row.get("data_id"), "result": result, "evidence": evidence,
            "blockNumber": patch["block_number"], "chainTime": fmt_time(patch["chain_time"]),
        })
    logger.info(
        "[evidence] 校验完成 | kind=%s ref_id=%s checked=%d verified=%d mismatch=%d "
        "missing=%d mode=%s elapsed_ms=%.1f",
        kind or "全部", ref_id or "全部", len(rows), verified, mismatch, missing,
        cfg.mode, (time.monotonic() - started) * 1000,
    )
    return {
        "ok": mismatch == 0 and missing == 0,
        "checked": len(rows), "verified": verified, "mismatch": mismatch,
        "missing": missing, "mode": cfg.mode, "items": items,
    }


def _chain_time_of(info: dict[str, Any] | None) -> datetime | None:
    if not info:
        return None
    return baas_client._as_time(info.get("timestamp"))  # noqa: SLF001 - 同包工具


# ============================================================
# 查询
# ============================================================
def _public(row: dict[str, Any]) -> dict[str, Any]:
    """台账行的对外形态（不含 ``payload`` 全文）。"""
    kind = str(row.get("kind") or "")
    return {
        "id": row.get("id"),
        "kind": kind,
        "kindLabel": KINDS.get(kind, {}).get("label", kind),
        "refId": row.get("ref_id"),
        "summary": row.get("summary") or "",
        "occurredAt": fmt_time(row.get("occurred_at")),
        "sha256": row.get("sha256"),
        "mode": row.get("mode"),
        "status": row.get("status"),
        "dataId": row.get("data_id"),
        "chainHash": row.get("chain_hash"),
        "blockNumber": row.get("block_number"),
        "chainTime": fmt_time(row.get("chain_time")),
        "account": row.get("account"),
        "attempts": row.get("attempts") or 0,
        "lastError": row.get("last_error"),
        "batchId": row.get("batch_id"),
        "verifiedAt": fmt_time(row.get("verified_at")),
        "verifyResult": row.get("verify_result"),
        "chainedAt": fmt_time(row.get("chained_at")),
    }


def list_page(*, kind: str | None = None, status: str | None = None,
              keyword: str | None = None, start: str | None = None,
              end: str | None = None, page: Any = 1, page_size: Any = 20,
              ) -> tuple[list[dict[str, Any]], int, int, int]:
    """台账分页（绝不返回 ``payload`` 全文）。返回 ``(rows, total, page, size)``。"""
    page, page_size = normalize_page(page, page_size)
    where: list[str] = []
    params: list[Any] = []
    if kind:
        where.append("kind = %s")
        params.append(kind)
    if status:
        where.append("status = %s")
        params.append(status)
    if keyword:
        where.append("(ref_id LIKE %s OR summary LIKE %s OR data_id LIKE %s OR sha256 LIKE %s)")
        like = f"%{keyword.strip()}%"
        params.extend([like] * 4)
    if start:
        where.append("chained_at >= %s")
        params.append(parse_time(start))
    if end:
        where.append("chained_at <= %s")
        params.append(parse_time(end, end_of_day=True))
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    sql = f"SELECT {', '.join(_LIST_COLUMNS)} FROM {TABLE}{clause} ORDER BY chained_at DESC"
    rows, total = dao_base.paginate(sql, params, page=page, page_size=page_size)
    return [_public(r) for r in rows], total, page, page_size


def detail(kind: str, ref_id: str) -> dict[str, Any] | None:
    """单条存证详情（含 ``payload``，供「复算哈希」按钮用）。"""
    row = _get_row(kind, ref_id)
    if not row:
        return None
    item = _public(row)
    text = str(row.get("payload") or "")
    item["payload"] = _safe_json(text)
    item["payloadSize"] = len(text)
    item["recomputedSha256"] = sha256_hex(text) if text else None
    item["hashConsistent"] = (item["recomputedSha256"] == row.get("sha256")) if text else None
    return item


def _safe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


def stats(*, days: int = 7) -> dict[str, Any]:
    """存证看板数据：总量 / 状态分布 / 类型分布 / 近 N 天趋势 / 链配置。"""
    days = max(1, min(90, int(days or 7)))
    total = int(dao_base.scalar(f"SELECT COUNT(*) AS n FROM {TABLE}", None, 0) or 0)
    status_rows = dao_base.query(
        f"SELECT status, COUNT(*) AS n FROM {TABLE} GROUP BY status", None
    ) or []
    kind_rows = dao_base.query(
        f"SELECT kind, COUNT(*) AS n FROM {TABLE} GROUP BY kind", None
    ) or []
    since = now() - timedelta(days=days)
    # DATE() 是两栈公共子集（MySQL 原生 / GaussDB M 兼容库可用，现场探针 dt_04/dt_10）。
    # 不要改写成 DATE_FORMAT()（Gauss 无）或 TO_CHAR()（MySQL 无）。
    trend_rows = dao_base.query(
        f"SELECT DATE(chained_at) AS d, status, COUNT(*) AS n FROM {TABLE} "
        "WHERE chained_at >= %s GROUP BY DATE(chained_at), status ORDER BY d ASC",
        (since,),
    ) or []

    by_status = {str(r.get("status") or ""): int(r.get("n") or 0) for r in status_rows}
    by_kind = {str(r.get("kind") or ""): int(r.get("n") or 0) for r in kind_rows}
    trend: dict[str, dict[str, int]] = {}
    for r in trend_rows:
        day = fmt_time(r.get("d")) or ""
        day = day[:10]
        bucket = trend.setdefault(day, {})
        bucket[str(r.get("status") or "")] = int(r.get("n") or 0)

    chained = (by_status.get(ST_CHAINED, 0) + by_status.get(ST_VERIFIED, 0))
    chainable = total - by_status.get(ST_LOCAL, 0) - by_status.get(ST_PENDING, 0)
    success_rate = round(100.0 * chained / chainable, 1) if chainable > 0 else 0.0
    latest = dao_base.query_one(
        f"SELECT MAX(chain_time) AS t, COUNT(*) AS n FROM {TABLE} WHERE status IN (%s, %s)",
        (ST_CHAINED, ST_VERIFIED),
    ) or {}

    return {
        "total": total,
        "byStatus": by_status,
        "byKind": [{"kind": k, "label": KINDS.get(k, {}).get("label", k), "count": v}
                   for k, v in sorted(by_kind.items(), key=lambda kv: -kv[1])],
        "trend": [{"date": d, **counts} for d, counts in sorted(trend.items())],
        "successRate": success_rate,
        "chainedCount": chained,
        "failedCount": by_status.get(ST_FAILED, 0),
        "mismatchCount": by_status.get(ST_MISMATCH, 0),
        "pendingCount": by_status.get(ST_LOCAL, 0),
        "lastChainTime": fmt_time(latest.get("t")),
        "days": days,
        "chain": chain_summary(),
    }


def chain_summary() -> dict[str, Any]:
    """链配置脱敏摘要（凭证永不出现在响应里）。

    ``baas_config.masked()`` 在配置异常时只返回少量字段；这里统一补齐
    前端会读的字段，保证看板/台账不会渲染出 ``undefined``。
    """
    masked = dict(baas_config.masked() or {})
    defaults: dict[str, Any] = {
        "enabled": True,
        "mode": "mock",
        "nodeId": "",
        "chainId": None,
        "baseUrl": "",
        "devId": "",
        "uri": "",
        "businessAddr": "",
        "encryptFlag": 0,
        "timeoutMs": None,
        "batchSize": None,
        "credentialsReady": False,
    }
    for key, value in defaults.items():
        masked.setdefault(key, value)
    return masked


def chain_info() -> dict[str, Any]:
    """网关连通性探测（mock 模式恒通）。"""
    cfg = baas_client.resolve_config()
    info = baas_client.chain_info(cfg)
    info["config"] = cfg.masked()
    return info


def kind_options() -> list[dict[str, Any]]:
    return [{"value": key, "label": spec["label"], "desc": spec["desc"],
             "needPayload": not spec.get("table")}
            for key, spec in KINDS.items()]
