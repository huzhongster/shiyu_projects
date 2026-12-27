# -*- coding: utf-8 -*-
"""services.sms —— 阿里云短信发送适配（Dysmsapi SDK）。

与 deepagent_plc ``auth/sms_service.py::_get_alibaba_client`` + ``send_sms`` 对齐：
``SendSmsRequest(phone_numbers, sign_name, template_code, template_param)``，
响应 ``body.code == "OK"`` 视为成功；支持 ``CredentialClient`` 无AK方式与 AK/SK
两种凭据，SDK 未安装或凭据缺失时按配置降级 Mock（只打日志，不真发）。

本模块只做「发一条/一批短信」，不做验证码存储、不做节流、不做路由 —— 这些在
``services.notify_service`` / 调用方完成。

日志口径：只记录脱敏手机号、模板编码与结果码；**绝不记录验证码、模板参数值**。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from services.notify_common import mask_phone, valid_phone
from services.notify_settings import get_sms_settings

logger = logging.getLogger("jac_s800.sms")

__all__ = [
    "sms_enabled",
    "sms_configured",
    "get_alibaba_client",
    "reset_client",
    "send_sms",
    "send_sms_code",
    "send_sms_batch",
]

#: 阿里云模板参数单个值的最大长度（超长会被网关拒绝）。
_MAX_PARAM_LEN = 20
#: 模板参数缺失时的非空缺省值（阿里云不接受空字符串参数）。
_PARAM_PLACEHOLDER = "000000"

_client: Any = None
_client_key: tuple[Any, ...] | None = None


# ============================================================
# SDK 装载（单独成函数，便于测试注入假 SDK）
# ============================================================
def _import_sdk() -> tuple[Any, Any, Any, Any]:
    """导入阿里云 SDK：返回 ``(dysmsapi_models, util_models, Client, open_api_models)``。"""
    from alibabacloud_dysmsapi20170525 import models as dysmsapi_models
    from alibabacloud_dysmsapi20170525.client import Client as DysmsapiClient
    from alibabacloud_tea_openapi import models as open_api_models
    from alibabacloud_tea_util import models as util_models

    return dysmsapi_models, util_models, DysmsapiClient, open_api_models


def _import_credential_client() -> Any:
    """导入 ``alibabacloud_credentials`` 的 ``CredentialClient``（可选依赖）。"""
    from alibabacloud_credentials.client import Client as CredentialClient

    return CredentialClient


# ============================================================
# 状态判断
# ============================================================
def sms_enabled(settings: dict[str, Any] | None = None) -> bool:
    """配置层面是否启用短信（``enabled=true``）。"""
    cfg = settings if settings is not None else get_sms_settings()
    return bool(cfg.get("enabled"))


def sms_configured(
    settings: dict[str, Any] | None = None,
    *,
    template_code: str | None = None,
    sign_name: str | None = None,
) -> bool:
    """是否具备真实发送条件：签名 + 模板 + 凭据（CredentialClient 或 AK/SK）。"""
    cfg = settings if settings is not None else get_sms_settings()
    if not (sign_name or cfg.get("sign_name")):
        return False
    if not (template_code or cfg.get("template_code")):
        return False
    if cfg.get("use_credential_client"):
        return True
    return bool(cfg.get("access_key_id") and cfg.get("access_key_secret"))


def _should_mock(settings: dict[str, Any], *, configured: bool) -> bool:
    """强制 Mock 或「未配置且允许降级」时走 Mock。"""
    if settings.get("mock"):
        return True
    return (not configured) and bool(settings.get("mock_when_unconfigured"))


# ============================================================
# 客户端（懒加载 + 单例）
# ============================================================
def reset_client() -> None:
    """丢弃缓存的客户端（配置热更新 / 测试用）。"""
    global _client, _client_key
    _client = None
    _client_key = None


def get_alibaba_client(settings: dict[str, Any] | None = None) -> Any:
    """获取阿里云 Dysmsapi 客户端（懒加载 + 单例）；不可用时返回 ``None``。

    优先级与 deepagent_plc 一致：
      1. ``use_credential_client=true`` → ``CredentialClient``（无AK，ECS RAM 角色 / 凭据文件）；
      2. 回退 AK/SK（``access_key_id`` + ``access_key_secret``）。
    """
    global _client, _client_key
    cfg = settings if settings is not None else get_sms_settings()
    if not sms_configured(cfg):
        return None

    key = (
        str(cfg.get("endpoint") or ""),
        bool(cfg.get("use_credential_client")),
        str(cfg.get("access_key_id") or ""),
        str(cfg.get("access_key_secret") or ""),
    )
    if _client is not None and _client_key == key:
        return _client

    try:
        _dysmsapi_models, _util_models, client_cls, open_api_models = _import_sdk()
    except ImportError:
        logger.error(
            "未安装阿里云短信 SDK，请执行: "
            "pip install alibabacloud_dysmsapi20170525 alibabacloud_tea_openapi alibabacloud_tea_util"
        )
        return None
    except Exception:  # noqa: BLE001
        logger.exception("加载阿里云短信 SDK 失败")
        return None

    endpoint = str(cfg.get("endpoint") or "dysmsapi.aliyuncs.com")

    if cfg.get("use_credential_client"):
        try:
            credential = _import_credential_client()()
            config = open_api_models.Config(credential=credential)
            config.endpoint = endpoint
            _client = client_cls(config)
            _client_key = key
            logger.info("[sms] 阿里云短信客户端初始化成功（CredentialClient 无AK方式）")
            return _client
        except ImportError:
            logger.warning("[sms] 未安装 alibabacloud_credentials，回退 AK/SK 方式")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sms] CredentialClient 初始化失败，回退 AK/SK 方式 | error=%s", exc)

    if cfg.get("access_key_id") and cfg.get("access_key_secret"):
        try:
            config = open_api_models.Config()
            config.access_key_id = str(cfg.get("access_key_id"))
            config.access_key_secret = str(cfg.get("access_key_secret"))
            config.endpoint = endpoint
            _client = client_cls(config)
            _client_key = key
            logger.info("[sms] 阿里云短信客户端初始化成功（AK/SK 方式）| endpoint=%s", endpoint)
            return _client
        except Exception:  # noqa: BLE001
            logger.exception("[sms] 阿里云短信客户端初始化失败")
            return None

    logger.error("[sms] 阿里云短信客户端初始化失败：无可用凭据")
    return None


# ============================================================
# 模板参数
# ============================================================
def _template_param_json(
    keys: list[str] | tuple[str, ...],
    values: dict[str, Any] | None,
) -> str:
    """按模板参数键取值并序列化成 JSON；缺失/空值给非空缺省（阿里云会拒发空参）。"""
    source = values or {}
    payload: dict[str, str] = {}
    for key in keys or ():
        raw = source.get(key)
        text = "" if raw is None else str(raw).strip()
        payload[str(key)] = (text or _PARAM_PLACEHOLDER)[:_MAX_PARAM_LEN]
    return json.dumps(payload, ensure_ascii=False)


def _mock_result(phone: str, reason: str) -> dict[str, Any]:
    masked = mask_phone(phone)
    logger.info("[sms] Mock 短信已记录 | destination=%s reason=%s", masked, reason)
    return {
        "success": True,
        "mock": True,
        "destination": masked,
        "message": f"Mock 短信已记录日志（{reason}）",
    }


# ============================================================
# 发送
# ============================================================
def send_sms(
    phone: str,
    template_params: dict[str, Any] | None = None,
    *,
    template_code: str | None = None,
    sign_name: str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """向单个手机号发送模板短信。

    Args:
        phone: 11 位大陆手机号。
        template_params: 模板参数 dict（如 ``{"code": "123456"}``）。
        template_code / sign_name: 覆盖配置里的默认模板/签名（告警专用模板等）。
        settings: 直接传入的短信配置（缺省读 ``get_sms_settings()``）。

    Returns:
        ``{"success": bool, ...}``：成功带 ``code/biz_id/request_id``；Mock 带
        ``mock=True``；失败带 ``error``（HTTP 调用永不抛异常）。
    """
    cfg = settings if settings is not None else get_sms_settings()
    text = str(phone or "").strip()
    if not valid_phone(text):
        return {"success": False, "error": "手机号格式不正确"}

    if not bool(cfg.get("enabled")):
        if cfg.get("mock") or cfg.get("mock_when_unconfigured"):
            return _mock_result(text, "渠道未启用")
        return {"success": False, "error": "短信渠道未启用（enabled=false）"}

    tpl_code = str(template_code or cfg.get("template_code") or "").strip()
    sign = str(sign_name or cfg.get("sign_name") or "").strip()

    configured = sms_configured(cfg, template_code=tpl_code, sign_name=sign)
    if _should_mock(cfg, configured=configured):
        reason = "强制 Mock" if cfg.get("mock") else "未配置凭据/模板"
        return _mock_result(text, reason)
    if not configured:
        return {"success": False, "error": "短信渠道未配置（缺签名/模板/凭据）"}

    client = get_alibaba_client(cfg)
    if client is None:
        return {"success": False, "error": "阿里云短信客户端不可用（SDK 缺失或凭据无效）"}

    timeout = int(cfg.get("timeout_seconds") or 10)
    try:
        dysmsapi_models, util_models, _client_cls, _open_api_models = _import_sdk()
        param_json = (
            _template_param_json(list(template_params.keys()), template_params)
            if template_params else ""
        )
        request = dysmsapi_models.SendSmsRequest(
            phone_numbers=text,
            sign_name=sign,
            template_code=tpl_code,
            template_param=param_json,
        )
        runtime = util_models.RuntimeOptions(
            connect_timeout=timeout,
            read_timeout=timeout,
            autoretry=False,
        )
        response = client.send_sms_with_options(request, runtime)
        body = getattr(response, "body", None)
        code = str(getattr(body, "code", "") or "")
        request_id = str(getattr(body, "request_id", "") or "")
        if code == "OK":
            logger.info(
                "[sms] 短信发送成功 | destination=%s template=%s request_id=%s",
                mask_phone(text), tpl_code, request_id,
            )
            return {
                "success": True,
                "code": code,
                "biz_id": str(getattr(body, "biz_id", "") or ""),
                "request_id": request_id,
            }
        message = str(getattr(body, "message", "") or "短信发送失败")
        logger.warning(
            "[sms] 短信发送失败 | destination=%s template=%s code=%s message=%s",
            mask_phone(text), tpl_code, code, message,
        )
        return {"success": False, "code": code, "error": message, "request_id": request_id}
    except Exception as exc:  # noqa: BLE001 - 网络/网关异常统一转成失败结果
        logger.error(
            "[sms] 短信发送异常 | destination=%s template=%s error=%s",
            mask_phone(text), tpl_code, exc,
        )
        return {"success": False, "error": str(exc)}


def send_sms_code(
    phone: str,
    code: str,
    *,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """用默认模板发送验证码（参数键取 ``template_param_key``，默认 ``code``）。"""
    cfg = settings if settings is not None else get_sms_settings()
    param_key = str(cfg.get("template_param_key") or "code").strip() or "code"
    return send_sms(
        phone,
        {param_key: str(code)},
        template_code=str(cfg.get("template_code") or ""),
        sign_name=str(cfg.get("sign_name") or ""),
        settings=cfg,
    )


def send_sms_batch(
    phones: list[str] | tuple[str, ...],
    template_params: dict[str, Any] | None = None,
    *,
    template_code: str | None = None,
    sign_name: str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """逐号发送同一模板短信；单号失败不影响其它号码。

    Returns:
        ``{"success", "sent", "failed", "results", "mock"?}``：
        ``failed`` 为 ``"<脱敏手机号>:<原因>"`` 列表（不含完整号码）。
    """
    cfg = settings if settings is not None else get_sms_settings()
    targets = [str(p or "").strip() for p in (phones or []) if str(p or "").strip()]
    if not targets:
        return {"success": False, "error": "无收件手机号", "sent": 0, "failed": [], "results": []}

    results: list[dict[str, Any]] = []
    failed: list[str] = []
    sent = 0
    mock = False
    for phone in targets:
        res = send_sms(
            phone,
            template_params,
            template_code=template_code,
            sign_name=sign_name,
            settings=cfg,
        )
        item = {"phone": mask_phone(phone), **res}
        results.append(item)
        if res.get("success"):
            sent += 1
            mock = mock or bool(res.get("mock"))
        else:
            failed.append(f"{mask_phone(phone)}:{res.get('error') or '失败'}")

    out: dict[str, Any] = {
        "success": sent > 0,
        "sent": sent,
        "failed": failed,
        "results": results,
    }
    if mock:
        out["mock"] = True
    return out
