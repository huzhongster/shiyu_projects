# -*- coding: utf-8 -*-
"""core.baas_config —— 区块链存证（BaaS 2.3.8）的**独立配置通道**。

为什么单独一份配置
------------------
BaaS 不是数据库：它有一个必须由中科晶格现场提供的网关地址、一套
``devId`` / ``secretKey`` 签名凭据、以及协议号 / 业务地址 / 登录密码。
这些值既不能塞进 ``db_config.json``（语义不同、生命周期不同），
也不应该出现在任何响应体里（``secretKey`` / ``password`` 是凭证）。

读取优先级（与项目其它配置一致）::

    shell 环境变量 JAC_BAAS_*
        > .env.{JAC_ENV}（由 core.config_env.bootstrap_environment 加载）
        > config/env/{env}/baas_config.json[baas]
        > config/baas_config.json[baas]

**没有** ``JAC_DB_*`` 之类的回退。缺配置时 ``load()`` 抛
:class:`BaaSConfigError`，由 service 层翻译成 ``503 STORE_UNAVAILABLE``
—— 绝不阻断启动：没配 BaaS 的部署照样能跑其它 20 个业务域。

``mode="mock"`` 时不会发起任何外部请求（见 ``core.baas_client``），
因此在没有真实网关的环境里也能把「存证 → 台账 → 校验 → 看板」跑通。

真实网关与凭据已配置在各环境 ``.env.{JAC_ENV}`` 与
``config/env/prod/baas_config.json``；``JAC_BAAS_BASE_URL`` 要带 ``/luc/api``
（``endpoint()`` 会幂等去重）。凭据与联调状态见 ``docs/区块链存证对接待办.md``。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

from core import config_env

__all__ = [
    "PLACEHOLDER",
    "BaaSConfigError",
    "BaaSConfig",
    "enabled",
    "mode",
    "load",
    "masked",
]

PLACEHOLDER = config_env.PLACEHOLDER
_PLACEHOLDERS = (PLACEHOLDER, "CHANGE_ME")

#: ``nodeId`` 形如 ``ZLTC4:4`` → chainId 取 ``ZLTC`` 与 ``:`` 之间的数字
_NODE_ID = re.compile(r"^ZLTC(\d+):(\d+)$", re.IGNORECASE)

_MODE_MOCK = "mock"
_MODE_LIVE = "live"


class BaaSConfigError(RuntimeError):
    """BaaS 配置缺失 / 占位符未替换 / 取值非法。"""


@dataclass(frozen=True)
class BaaSConfig:
    """一份已校验的 BaaS 连接与凭据（``live`` 模式才要求凭据齐全）。"""

    enabled: bool
    mode: str
    base_url: str
    node_id: str
    chain_id: int
    dev_id: str
    secret_key: str
    uri: str
    password: str
    business_addr: str
    encrypt_flag: int = 0
    timeout_ms: int = 15000
    batch_size: int = 30
    max_retries: int = 2
    verify_batch_size: int = 200

    @property
    def is_mock(self) -> bool:
        return self.mode != _MODE_LIVE

    def endpoint(self, path: str) -> str:
        """拼接网关完整 URL（``path`` 以 ``/luc/api`` 开头）。

        ``base_url`` 允许带或不带 ``/luc/api``（含尾斜杠）：先剥掉末尾的
        ``/luc/api`` 再拼 ``path``，保证最终 URL 只出现一次 ``/luc/api``，
        不会拼出 ``/luc/api/luc/api``。
        """
        base = self.base_url.strip().rstrip("/")
        suffix = "/luc/api"
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
        tail = path if path.startswith("/") else "/" + path
        return base + tail

    def masked(self) -> dict[str, Any]:
        """脱敏摘要（进 ``/health``、``/stats``、日志）。凭证一律不出。"""
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "nodeId": self.node_id,
            "chainId": self.chain_id,
            "baseUrl": _mask_url(self.base_url),
            "devId": _mask_secret(self.dev_id, keep=4),
            "uri": self.uri if self.is_mock else _mask_secret(self.uri, keep=2),
            "businessAddr": _mask_secret(self.business_addr, keep=9),
            "encryptFlag": self.encrypt_flag,
            "timeoutMs": self.timeout_ms,
            "batchSize": self.batch_size,
            "credentialsReady": bool(self.dev_id and self.secret_key
                                     and self.password and self.uri and self.business_addr),
        }


def _mask_url(url: str) -> str:
    """只保留 ``scheme://host[:port]``，去掉 path 与 query。"""
    text = str(url or "").strip()
    if not text:
        return ""
    m = re.match(r"^(https?://[^/?#]+)", text, re.IGNORECASE)
    return m.group(1) if m else text.split("?", 1)[0]


def _mask_secret(value: Any, keep: int = 4) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= keep:
        return "*" * len(text)
    return text[:keep] + "*" * min(8, len(text) - keep)


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else None


def _pick(segment: dict[str, Any], field_name: str, env_name: str, default: Any = None) -> Any:
    value = _env(env_name)
    if value is None:
        value = segment.get(field_name)
    return default if value in (None, "") else value


def _as_int(value: Any, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("0", "false", "no", "off", "disabled")


def _segment() -> dict[str, Any]:
    """读取 ``baas`` 段（基础 + 环境覆盖深合并；损坏按缺失处理）。"""
    try:
        doc = config_env.load_config_json("baas_config")
    except Exception:  # noqa: BLE001 - 配置损坏时 load() 会给出明确错误
        return {}
    seg = doc.get("baas") if isinstance(doc, dict) else None
    if not isinstance(seg, dict):
        return {}
    return {k: v for k, v in seg.items() if not str(k).startswith("_")}


def enabled() -> bool:
    """总开关；缺省开启，``JAC_BAAS_ENABLED=0`` 关闭（关闭后接口返回 503 并说明）。"""
    seg = _segment()
    return _as_bool(_env("JAC_BAAS_ENABLED") or seg.get("enabled"), True)


def mode() -> str:
    """``mock``（默认）或 ``live``。"""
    seg = _segment()
    raw = str(_env("JAC_BAAS_MODE") or seg.get("mode") or _MODE_MOCK).strip().lower()
    return _MODE_LIVE if raw == _MODE_LIVE else _MODE_MOCK


def _parse_chain_id(node_id: str, raw_chain: Any) -> int:
    if raw_chain not in (None, ""):
        return _as_int(raw_chain, 0)
    m = _NODE_ID.match(str(node_id or "").strip())
    if m:
        return int(m.group(1))
    return 0


def load() -> BaaSConfig:
    """读取并校验配置；任何缺项 / 占位符 / 非法值都抛 :class:`BaaSConfigError`。"""
    seg = _segment()
    is_enabled = _as_bool(_env("JAC_BAAS_ENABLED") or seg.get("enabled"), True)
    current_mode = mode()
    node_id = str(_pick(seg, "node_id", "JAC_BAAS_NODE_ID", "ZLTC4:4") or "").strip()
    chain_id = _parse_chain_id(node_id, _pick(seg, "chain_id", "JAC_BAAS_CHAIN_ID", None))
    encrypt_flag = _as_int(_pick(seg, "encrypt_flag", "JAC_BAAS_ENCRYPT_FLAG", 0), 0)
    timeout_ms = _as_int(_pick(seg, "timeout_ms", "JAC_BAAS_TIMEOUT_MS", 15000), 15000)
    batch_size = _as_int(_pick(seg, "batch_size", "JAC_BAAS_BATCH_SIZE", 30), 30)
    max_retries = _as_int(_pick(seg, "max_retries", "JAC_BAAS_MAX_RETRIES", 2), 2)
    verify_batch_size = _as_int(
        _pick(seg, "verify_batch_size", "JAC_BAAS_VERIFY_BATCH_SIZE", 200), 200
    )

    base_url = str(_pick(seg, "base_url", "JAC_BAAS_BASE_URL", "") or "").strip()
    dev_id = str(_pick(seg, "dev_id", "JAC_BAAS_DEV_ID", "") or "").strip()
    secret_key = str(_pick(seg, "secret_key", "JAC_BAAS_SECRET_KEY", "") or "").strip()
    uri = str(_pick(seg, "uri", "JAC_BAAS_URI", "") or "").strip()
    password = str(_pick(seg, "password", "JAC_BAAS_PASSWORD", "") or "")
    business_addr = str(_pick(seg, "business_addr", "JAC_BAAS_BUSINESS_ADDR", "") or "").strip()

    if encrypt_flag != 0:
        raise BaaSConfigError(
            f"JAC_BAAS_ENCRYPT_FLAG={encrypt_flag} 暂不支持：本期只做 0（明文摘要上链）。"
            "AES / 代理重加密需要额外的 key 管理与 Java SDK，见 docs/区块链存证对接待办.md。"
        )
    if not (_NODE_ID.match(node_id) or chain_id > 0):
        raise BaaSConfigError(
            f"BaaS 节点标识非法：node_id={node_id!r}（应形如 ZLTC4:4，或显式给 chain_id）"
        )
    if timeout_ms < 1000 or timeout_ms > 120000:
        raise BaaSConfigError(f"JAC_BAAS_TIMEOUT_MS 应在 1000-120000 之间，实际 {timeout_ms}")
    batch_size = max(20, min(50, batch_size))
    verify_batch_size = max(1, min(1000, verify_batch_size))
    max_retries = max(0, min(5, max_retries))

    if not is_enabled:
        # 关闭态不校验凭据：允许「配置留白 + 关闭开关」的部署
        return BaaSConfig(
            enabled=False, mode=_MODE_MOCK, base_url="", node_id=node_id,
            chain_id=chain_id, dev_id="", secret_key="", uri="", password="",
            business_addr="", encrypt_flag=0, timeout_ms=timeout_ms,
            batch_size=batch_size, max_retries=max_retries,
            verify_batch_size=verify_batch_size,
        )

    if current_mode == _MODE_LIVE:
        missing = [
            label for label, value in (
                ("base_url", base_url), ("dev_id", dev_id), ("secret_key", secret_key),
                ("uri", uri), ("password", password), ("business_addr", business_addr),
            ) if not str(value).strip()
        ]
        if missing:
            raise BaaSConfigError(
                "BaaS live 模式配置缺失：" + ", ".join(missing)
                + "（设置 JAC_BAAS_* 或 config/baas_config.json[baas]；"
                  "凭据清单见 docs/区块链存证对接待办.md）"
            )
        for label, value in (
            ("base_url", base_url), ("dev_id", dev_id), ("secret_key", secret_key),
            ("uri", uri), ("password", password), ("business_addr", business_addr),
        ):
            if any(mark in str(value) for mark in _PLACEHOLDERS):
                raise BaaSConfigError(f"BaaS 配置 {label} 仍是占位符（{value[:24]}）")
        if not re.match(r"^https?://", base_url, re.IGNORECASE):
            raise BaaSConfigError(
                f"JAC_BAAS_BASE_URL 必须以 http:// 或 https:// 开头，实际 {base_url!r}"
            )
        if len(secret_key) < 16:
            raise BaaSConfigError(
                f"JAC_BAAS_SECRET_KEY 长度可疑（{len(secret_key)} 位，应 >= 16），请核对开发者 key"
            )
        if chain_id <= 0:
            raise BaaSConfigError(
                f"BaaS chainId 未取到：node_id={node_id!r}，请检查 JAC_BAAS_NODE_ID 或 JAC_BAAS_CHAIN_ID"
            )
    else:
        # mock 模式：占位符不算错，把「没填」规整成空串，方便 masked() 判断就绪度
        base_url = "" if any(m in base_url for m in _PLACEHOLDERS) else base_url
        dev_id = "" if any(m in dev_id for m in _PLACEHOLDERS) else dev_id
        secret_key = "" if any(m in secret_key for m in _PLACEHOLDERS) else secret_key
        uri = "" if any(m in uri for m in _PLACEHOLDERS) else uri
        password = "" if any(m in password for m in _PLACEHOLDERS) else password
        business_addr = "" if any(m in business_addr for m in _PLACEHOLDERS) else business_addr

    return BaaSConfig(
        enabled=True,
        mode=current_mode,
        base_url=base_url,
        node_id=node_id,
        chain_id=chain_id,
        dev_id=dev_id,
        secret_key=secret_key,
        uri=uri,
        password=password,
        business_addr=business_addr,
        encrypt_flag=encrypt_flag,
        timeout_ms=timeout_ms,
        batch_size=batch_size,
        max_retries=max_retries,
        verify_batch_size=verify_batch_size,
    )


def masked() -> dict[str, Any]:
    """不抛异常的脱敏摘要（配置不完整时也能用于 ``/health`` / 排障）。"""
    try:
        return load().masked()
    except BaaSConfigError as exc:
        seg = _segment()
        return {
            "enabled": enabled(),
            "mode": mode(),
            "nodeId": str(_pick(seg, "node_id", "JAC_BAAS_NODE_ID", "ZLTC4:4") or ""),
            "ready": False,
            "error": str(exc),
        }
