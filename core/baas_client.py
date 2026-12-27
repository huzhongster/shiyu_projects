# -*- coding: utf-8 -*-
"""core.baas_client —— BaaS 2.3.8（中科晶格）网关客户端。

协议要点（全部来自 ``docs/存证溯源API接口文档.md``，已按实测差异做过防御）
-------------------------------------------------------------------------
* 所有接口都是 ``POST {base_url}/luc/api/ledgertrace/<method>``，``Content-Type: application/json``。
* 公共请求头：``nodeId`` / ``devId`` / ``ts``（毫秒时间戳）/
  ``cipher`` = ``HMAC-SHA256(secretKey, devId + ts)`` 的小写十六进制。
* 统一响应信封 ``{code, message, data}``；``code != 200`` 即失败。
  **文档没有错误码枚举**，只能按 ``message`` 文本判断，因此这里一律保留原文。
* 文档笔误按实现为准：字段名用 ``businessAddr``（不是 ``businessId``）、
  ``encryptFlag`` 发**数字**（不是字符串）、``blockNumber`` 可能是字符串。

两种运行模式
------------
``mode="mock"``：**不发任何网络请求**。用内容哈希派生稳定的 ``dataId`` /
``dataHash``，让「存证 → 台账 → 校验 → 看板」在无网关环境也能端到端跑通，
校验逻辑（重算 ``dataDetails`` 哈希）与真实链接口完全一致。

``mode="live"``：真打网关。只对**连接错误 / 超时 / 5xx** 做有限重试；
业务失败（``code != 200``）不重试，直接抛出，避免把「参数错了」重试成限流。

本模块只负责协议，不碰数据库；状态机与落库在 ``services.evidence``。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Sequence

import httpx

from core import baas_config
from core.baas_config import BaaSConfig, BaaSConfigError

__all__ = [
    "BaaSError",
    "ChainRecord",
    "sign",
    "batch_up_chain",
    "up_chain",
    "trace_info_list",
    "chain_info",
    "mock_data_id",
    "resolve_config",
    "reset_config_cache",
    "describe_config_error",
    "is_hex64",
]

logger = logging.getLogger(__name__)

_MOCK_PREFIX = "0xmock"
_MOCK_ACCOUNT = "zltc_mockAccount4Evidence"
_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")

#: mock 链的「链上存储」：dataId → 原始明文。
#: 真链上存的是明文，所以校验方才能取回 `dataDetails` 并复算哈希；
#: mock 必须同样能取回，否则校验永远失败。仅进程内有效（重启即丢，
#: 语义上等价于「mock 链未持存」）—— 这也是 mock 模式不能当生产凭据用的原因。
_MOCK_STORE: dict[str, str] = {}
_MOCK_STORE_LIMIT = 5000


class BaaSError(RuntimeError):
    """网关/配置层失败。``retryable`` 表示「换个时间点可能成功」。"""

    def __init__(self, message: str, *, code: Any = None, retryable: bool = False,
                 detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.detail = detail or {}

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "retryable": self.retryable, "message": str(self)}


@dataclass
class ChainRecord:
    """一条上链结果（真实链接口与 mock 的统一视图）。"""

    data_id: str
    chain_hash: str | None = None
    block_number: int | None = None
    chain_time: datetime | None = None
    account: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


# ── 签名 ───────────────────────────────────────────────────────────────────

def sign(dev_id: str, ts: Any, secret_key: str) -> str:
    """``cipher = HMAC-SHA256(secretKey, devId + ts)`` 的小写十六进制。

    两个细节都不能猜错，否则网关只回一句 ``message`` 而无从排查：
      * 待签内容是 ``devId`` 与 ``ts`` **直接拼接**的字符串，中间**没有**分隔符；
      * ``ts`` 必须是**毫秒**，且与请求头里的 ``ts`` 完全一致。
    """
    payload = f"{dev_id}{ts}".encode("utf-8")
    return hmac.new(str(secret_key).encode("utf-8"), payload, hashlib.sha256).hexdigest()


def _headers(cfg: BaaSConfig, ts: int) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "nodeId": cfg.node_id,
        "devId": cfg.dev_id,
        "ts": str(ts),
        "cipher": sign(cfg.dev_id, ts, cfg.secret_key),
    }


# ── HTTP 层 ────────────────────────────────────────────────────────────────

def _post(cfg: BaaSConfig, path: str, payload: dict[str, Any]) -> Any:
    """POST 到网关并拆信封，返回 ``data``。

    测试里通过 ``monkeypatch.setattr(module, "_post", fake)`` 拦截
    （与 ``tests/test_tightening_truncation.py`` 的既有约定一致）。
    """
    if cfg.is_mock:
        started = time.monotonic()
        result = _mock_dispatch(cfg, path, payload)
        logger.info(
            "[baas] mock 调用 | path=%s payload_bytes=%d elapsed_ms=%.1f",
            path, len(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
            (time.monotonic() - started) * 1000,
        )
        return result

    url = cfg.endpoint(path)
    timeout = httpx.Timeout(cfg.timeout_ms / 1000.0)
    attempts = cfg.max_retries + 1
    last_exc: Exception | None = None
    # 请求体与 ts 无关（ts 在 header 里），序列化一次复用，顺带拿到字节数用于日志
    content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    logger.debug(
        "[baas] POST 请求 | path=%s url=%s node_id=%s dev_id=%s attempts=%d bytes=%d",
        path, url, cfg.node_id, str(cfg.dev_id or "")[:12], attempts, len(content),
    )
    for attempt in range(attempts):
        ts = int(time.time() * 1000)
        started = time.monotonic()
        try:
            resp = httpx.post(
                url,
                headers=_headers(cfg, ts),
                content=content,
                timeout=timeout,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout,
                httpx.WriteTimeout, httpx.PoolTimeout) as exc:
            last_exc = exc
            logger.warning("[baas] %s 连接失败(%s/%s): %s: %s",
                           path, attempt + 1, attempts, type(exc).__name__, exc)
            if attempt + 1 < attempts:
                time.sleep(min(2.0, 0.3 * (2 ** attempt)))
                continue
            raise BaaSError(
                f"BaaS 网关不可达：{type(exc).__name__}",
                retryable=True,
                detail={"path": path, "url": url},
            ) from exc

        # 每次尝试都留一行：网关超时/重试时能看出到底打了几次、每次多慢
        logger.info(
            "[baas] POST %s | status=%s attempt=%d/%d elapsed_ms=%.1f "
            "req_bytes=%d resp_bytes=%d",
            path, resp.status_code, attempt + 1, attempts,
            (time.monotonic() - started) * 1000, len(content),
            len(resp.content or b""),
        )

        if resp.status_code >= 500:
            last_exc = BaaSError(f"BaaS 网关 {resp.status_code}", code=resp.status_code,
                                 retryable=True)
            logger.warning("[baas] %s HTTP %s(%s/%s)", path, resp.status_code, attempt + 1, attempts)
            if attempt + 1 < attempts:
                time.sleep(min(2.0, 0.3 * (2 ** attempt)))
                continue
            raise last_exc
        if resp.status_code >= 400:
            raise BaaSError(
                f"BaaS 网关 HTTP {resp.status_code}",
                code=resp.status_code,
                retryable=False,
                detail={"path": path, "body": _clip(resp.text)},
            )
        break

    try:
        body = resp.json()
    except ValueError as exc:
        logger.warning("[baas] 响应不是 JSON | status=%s", resp.status_code)
        raise BaaSError(
            "BaaS 响应不是 JSON", retryable=True,
            detail={"path": path, "body": _clip(resp.text)},
        ) from exc
    try:
        data = _unwrap(body, path)
    except BaaSError as exc:
        logger.warning("[baas] 业务失败 | code=%s", exc.code)
        raise
    logger.debug(
        "[baas] %s 响应拆包 | code=%s data_type=%s",
        path, (body.get("code") if isinstance(body, dict) else None),
        type(data).__name__,
    )
    return data


def _clip(text: Any, limit: int = 300) -> str:
    s = str(text or "")
    return s if len(s) <= limit else s[:limit] + "…"


def _unwrap(body: Any, path: str) -> Any:
    """拆 ``{code, message, data}`` 信封。文档无错误码表，只透传 message。"""
    if not isinstance(body, dict):
        return body
    code = body.get("code")
    if code is None:
        # 少数网关直接返回裸 data；容忍
        return body.get("data", body)
    try:
        code_num = int(code)
    except (TypeError, ValueError):
        code_num = -1
    if code_num == 200:
        return body.get("data")
    message = str(body.get("message") or body.get("msg") or "").strip()
    raise BaaSError(
        f"BaaS 返回失败：{message or '未知错误'}",
        code=code,
        retryable=code_num in (-1, 500, 502, 503, 504),
        detail={"path": path, "message": message},
    )


# ── 业务接口 ───────────────────────────────────────────────────────────────

def batch_up_chain(cfg: BaaSConfig, items: Sequence[dict[str, Any]], *,
                   batch_id: str = "") -> tuple[list[ChainRecord], str | None]:
    """``/luc/api/ledgertrace/batchUpChain`` —— 批量上链（20–50 条/批）。

    ``items``：``[{"data": <规范化 JSON 串>, "dataId": None, "encryptFlag": 0,
    "thirdBusinessKey": "<kind>:<ref_id>"}]``

    ⚠ 该接口**不返回 dataHash**（文档如此），所以 ``chain_hash`` 一般为空，
    需要靠 ``trace_info_list`` 才能拿到；有用例返回时这里会读出来。
    """
    chunk = list(items)
    if not chunk:
        return [], None
    body: dict[str, Any] = {
        "uri": cfg.uri,
        "password": cfg.password,
        "businessAddr": cfg.business_addr,
        "dataList": chunk,
    }
    data = _post(cfg, "/luc/api/ledgertrace/batchUpChain", body) or {}
    results = data.get("traceDataResults") if isinstance(data, dict) else None
    account = data.get("account") if isinstance(data, dict) else None
    records: list[ChainRecord] = []
    for idx, row in enumerate(results or []):
        if not isinstance(row, dict):
            continue
        data_id = str(row.get("dataId") or "").strip()
        if not data_id:
            continue
        records.append(ChainRecord(
            data_id=data_id,
            chain_hash=_pick_hash(row),
            block_number=_as_int(row.get("blockNumber")),
            chain_time=_as_time(row.get("timestamp")),
            account=str(account or "") or None,
            raw=row,
        ))
    if len(records) != len(chunk):
        # 部分成功：让调用方按 dataId 对齐，别把没返回的当成功
        logger.warning("[baas] batchUpChain 请求 %d 条，返回 %d 条 (batch=%s)",
                       len(chunk), len(records), batch_id or "-")
    else:
        logger.info(
            "[baas] batchUpChain 成功 | batch_id=%s size=%d account=%s "
            "data_ids=%s block=%s",
            batch_id or "-", len(chunk), (str(account or "")[:16] or "-"),
            [r.data_id[:16] for r in records[:5]],
            [r.block_number for r in records[:5]],
        )
    return records, (str(account) if account else None)


def up_chain(cfg: BaaSConfig, data: str, *, third_business_key: str | None = None,
             data_id: str | None = None) -> ChainRecord:
    """``/luc/api/ledgertrace/upChain`` —— 单条上链（会返回 hash，适合补链单条重试）。"""
    body: dict[str, Any] = {
        "uri": cfg.uri,
        "password": cfg.password,
        "businessAddr": cfg.business_addr,
        "data": data,
        "encryptFlag": cfg.encrypt_flag,
    }
    if third_business_key:
        body["thirdBusinessKey"] = third_business_key
    if data_id:
        body["dataId"] = data_id
    payload = _post(cfg, "/luc/api/ledgertrace/upChain", body) or {}
    if not isinstance(payload, dict):
        logger.warning(
            "[baas] upChain 响应结构异常 | type=%s third_key=%s",
            type(payload).__name__, third_business_key or "-",
        )
        raise BaaSError("BaaS upChain 响应结构异常", retryable=True,
                        detail={"type": type(payload).__name__})
    new_id = str(payload.get("dataId") or data_id or "").strip()
    if not new_id:
        logger.warning("[baas] upChain 未返回 dataId | third_key=%s", third_business_key or "-")
        raise BaaSError("BaaS upChain 未返回 dataId", retryable=True)
    block_number = _as_int(payload.get("blockNumber"))
    logger.info(
        "[baas] upChain 成功 | third_key=%s data_id=%s block=%s account=%s hash=%s",
        third_business_key or "-", new_id, block_number,
        (str(payload.get("account") or "")[:16] or "-"),
        str(_pick_hash(payload) or "")[:16] or "-",
    )
    return ChainRecord(
        data_id=new_id,
        chain_hash=_pick_hash(payload),
        block_number=block_number,
        chain_time=_as_time(payload.get("timestamp")),
        account=str(payload.get("account") or "") or None,
        raw=payload,
    )


def trace_info_list(cfg: BaaSConfig, data_id_list: Iterable[str], *,
                    chain_id: int | None = None) -> list[dict[str, Any]]:
    """``/luc/api/ledgertrace/traceInfoList`` —— 按 dataId 批量查链上信息（≤1000/次）。

    返回**数组**（不是信封里的对象），元素含 ``dataId`` / ``timestamp``（秒）/
    ``blockNumber`` / ``dataDetails`` / ``dataHash``。
    """
    ids = [str(i).strip() for i in data_id_list if str(i or "").strip()]
    if not ids:
        return []
    cid = chain_id if chain_id is not None else cfg.chain_id
    body: dict[str, Any] = {"chainId": cid, "dataIdList": ids}
    started = time.monotonic()
    data = _post(cfg, "/luc/api/ledgertrace/traceInfoList", body)
    if data is None:
        logger.info(
            "[baas] traceInfoList 空响应 | chain_id=%s requested=%d elapsed_ms=%.1f",
            cid, len(ids), (time.monotonic() - started) * 1000,
        )
        return []
    if isinstance(data, dict):
        # 个别实现把数组包了一层
        for key in ("traceInfoList", "list", "items", "dataList", "result"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        logger.warning("[baas] traceInfoList 响应非数组: %s", type(data).__name__)
        return []
    rows = [row for row in data if isinstance(row, dict)]
    logger.info(
        "[baas] traceInfoList 成功 | chain_id=%s requested=%d returned=%d "
        "elapsed_ms=%.1f data_ids=%s",
        cid, len(ids), len(rows), (time.monotonic() - started) * 1000,
        [str(r.get("dataId") or "")[:16] for r in rows[:5]],
    )
    if len(rows) < len(ids):
        logger.warning(
            "[baas] traceInfoList 部分缺失 | chain_id=%s requested=%d returned=%d",
            cid, len(ids), len(rows),
        )
    return rows


def chain_info(cfg: BaaSConfig) -> dict[str, Any]:
    """连通性探测：拿一个必然不存在但格式合法的 dataId 去查。

    返回 ``{ok, mode, chainId, nodeId, latencyMs, message}``。
    真实网关可能对「查不到」返回空数组或业务失败，两者都算**连通成功**。
    """
    started = time.perf_counter()
    probe_id = mock_data_id("probe", "connectivity") if cfg.is_mock else "0x" + "0" * 40
    ok = True
    try:
        trace_info_list(cfg, [probe_id])
    except BaaSError as exc:
        # 只有「不可达 / 5xx」才算不通；业务层的「查不到」说明网关活着
        ok = not exc.retryable
        if not ok:
            logger.warning(
                "[baas] 连通性探测失败 | mode=%s chain_id=%s node_id=%s err=%s",
                cfg.mode, cfg.chain_id, cfg.node_id, exc,
            )
            return {
                "ok": False, "mode": cfg.mode, "chainId": cfg.chain_id,
                "nodeId": cfg.node_id,
                "latencyMs": round((time.perf_counter() - started) * 1000, 1),
                "message": str(exc),
            }
    logger.info(
        "[baas] 连通性探测完成 | ok=%s mode=%s chain_id=%s node_id=%s latency_ms=%.1f",
        ok, cfg.mode, cfg.chain_id, cfg.node_id,
        (time.perf_counter() - started) * 1000,
    )
    return {
        "ok": ok,
        "mode": cfg.mode,
        "chainId": cfg.chain_id,
        "nodeId": cfg.node_id,
        "latencyMs": round((time.perf_counter() - started) * 1000, 1),
        "message": "",
    }


# ── mock 实现（内容哈希派生，重启后仍稳定）────────────────────────────────

def mock_data_id(kind: str, ref_id: str) -> str:
    """mock 的 dataId：由 (kind, ref_id) 派生，保证重跑/校验可复现。"""
    seed = hashlib.sha256(f"{kind}\x1f{ref_id}".encode("utf-8")).hexdigest()
    return _MOCK_PREFIX + seed[:36]


def _mock_data_hash(data: str) -> str:
    return "0x" + hashlib.sha256(str(data).encode("utf-8")).hexdigest()


def _mock_put(data_id: str, data: str) -> None:
    if len(_MOCK_STORE) >= _MOCK_STORE_LIMIT:
        for key in list(_MOCK_STORE)[: _MOCK_STORE_LIMIT // 10 or 1]:
            _MOCK_STORE.pop(key, None)
    _MOCK_STORE[data_id] = str(data)


def _mock_block_number(data_id: str) -> int:
    seed = hashlib.sha256(data_id.encode("utf-8")).hexdigest()
    return 1_000_000 + int(seed[:10], 16) % 9_000_000


def _mock_dispatch(cfg: BaaSConfig, path: str, payload: dict[str, Any]) -> Any:
    """模拟链：响应结构与真实接口保持一致，方便上线前把用例全部跑一遍。"""
    if path.endswith("/batchUpChain"):
        rows: list[dict[str, Any]] = []
        for item in payload.get("dataList") or []:
            if not isinstance(item, dict):
                continue
            key = str(item.get("thirdBusinessKey") or "")
            data = str(item.get("data") or "")
            if not key:
                raise BaaSError("mock batchUpChain 缺少 thirdBusinessKey", code=400)
            kind, _, ref_id = key.partition(":")
            data_id = mock_data_id(kind, ref_id)
            _mock_put(data_id, data)
            rows.append({
                "dataId": data_id,
                "entityDataInfo": f"mock|{kind}|{ref_id}",
                "thirdBusinessKey": key,
                # 真实接口没有这个字段，mock 额外给一份方便台账展示
                "dataHash": _mock_data_hash(data),
                "blockNumber": _mock_block_number(data_id),
                "timestamp": int(time.time()),
            })
        return {"traceDataResults": rows, "account": _MOCK_ACCOUNT}

    if path.endswith("/upChain"):
        data = str(payload.get("data") or "")
        data_id = str(payload.get("dataId") or "").strip() or mock_data_id("single", data[:64])
        _mock_put(data_id, data)
        return {
            "dataId": data_id,
            "hash": _mock_data_hash(data),
            "entityDataInfo": f"mock|{data_id}",
            "account": _MOCK_ACCOUNT,
            "blockNumber": _mock_block_number(data_id),
            "timestamp": int(time.time()),
        }

    if path.endswith("/traceInfoList"):
        out: list[dict[str, Any]] = []
        for data_id in payload.get("dataIdList") or []:
            text = str(data_id or "")
            if not text.startswith(_MOCK_PREFIX):
                continue  # 非本 mock 链铸造的 id → 视为未上链
            out.append({
                "dataId": text,
                "timestamp": int(time.time()),
                "blockNumber": _mock_block_number(text),
                "dataDetails": _MOCK_STORE.get(text),  # 真链上存的就是原文明文
                "dataHash": "0x" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "chainId": int(payload.get("chainId") or cfg.chain_id or 0),
            })
        return out

    raise BaaSError(f"mock 未实现接口：{path}", code=404)


# ── 字段容错 ───────────────────────────────────────────────────────────────

def _pick_hash(row: dict[str, Any]) -> str | None:
    for key in ("dataHash", "hash", "chainHash", "txHash"):
        value = row.get(key)
        if value:
            return str(value)
    return None


def _as_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        return int(text, 16) if text.lower().startswith("0x") else int(text)
    except (TypeError, ValueError):
        return None


def _as_time(value: Any) -> datetime | None:
    """``timestamp`` 文档写的是**秒**；个别实现给毫秒，按量级自动纠正。"""
    num = _as_int(value)
    if num is None or num <= 0:
        return None
    if num > 10 ** 11:  # 毫秒
        num //= 1000
    try:
        return datetime.fromtimestamp(num)
    except (OverflowError, OSError, ValueError):
        return None


def is_hex64(text: Any) -> bool:
    return bool(_HEX64.match(str(text or "")))


# ── 配置错误归一 ───────────────────────────────────────────────────────────

def describe_config_error(exc: Exception) -> str:
    """把 :class:`BaaSConfigError` 转成给人看的说明（不含任何凭证）。"""
    if isinstance(exc, BaaSConfigError):
        return str(exc)
    return f"BaaS 配置异常：{type(exc).__name__}: {exc}"


_CONFIG_LOCK = threading.Lock()
_CONFIG_CACHE: BaaSConfig | None = None


def resolve_config(*, refresh: bool = False) -> BaaSConfig:
    """进程内缓存一份已校验配置（每次请求重读会反复解析 JSON）。"""
    global _CONFIG_CACHE
    with _CONFIG_LOCK:
        if _CONFIG_CACHE is None or refresh:
            _CONFIG_CACHE = baas_config.load()
        return _CONFIG_CACHE


def reset_config_cache() -> None:
    """测试用：清空配置缓存。"""
    global _CONFIG_CACHE
    with _CONFIG_LOCK:
        _CONFIG_CACHE = None
