"""大模型接入配置服务（SYS-12）。

设计要点：

* **一租户一条**配置（``tenant_id`` 唯一），保存即生效，没有草稿/发布两态；
* **密钥加密入库**：``app/core/secrets.py`` 的 Fernet 密文，读接口只回 ``******`` + 尾号；
* **连通性测试永不抛网络异常**：连接失败、鉴权失败、模型不存在都是「预期的业务结果」，
  统一收敛成 ``ok/stage/message`` 结构返回，页面据此渲染阶段化诊断；
* 测试允许使用**未保存的草稿值**，但只有与库中配置一致时才回写 ``last_test_*``，
  避免状态面板「撒谎」；
* 出站请求通过模块级 ``HTTP_TRANSPORT`` 注入，测试用 ``httpx.MockTransport`` 打桩。
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any, Mapping
from urllib.parse import urlparse

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.core.secrets import (
    SECRET_MASK,
    crypto_available,
    decrypt_secret,
    encrypt_secret,
    secret_tail,
)
from app.infra.db import transactional
from app.models.ai import AiModelConfig
from app.schemas.serializer import serialize_row
from app.services.base import BaseService, get
from app.services.system_service import AuditLogService

try:  # httpx 为运行时依赖；缺失时降级为「测试按钮不可用」，不影响保存
    import httpx
except Exception:  # pragma: no cover - 仅缺依赖的部署环境触发
    httpx = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

#: 出站请求的传输层（测试注入 ``httpx.MockTransport``；生产为 ``None``）
HTTP_TRANSPORT: Any = None

#: 常用服务商预设：页面点一下就自动填好 Base URL 与默认模型
PROVIDER_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "code": "deepseek",
        "name": "DeepSeek",
        "baseUrl": "https://api.deepseek.com/v1",
        "defaultModel": "deepseek-chat",
        "keyRequired": True,
        "docsUrl": "https://platform.deepseek.com/api_keys",
        "hint": "OpenAI 兼容协议，支持 deepseek-chat / deepseek-reasoner",
    },
    {
        "code": "qwen",
        "name": "通义千问",
        "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "defaultModel": "qwen-plus",
        "keyRequired": True,
        "docsUrl": "https://bailian.console.aliyun.com/",
        "hint": "阿里云百炼兼容模式，模型如 qwen-plus / qwen-max",
    },
    {
        "code": "kimi",
        "name": "Kimi",
        "baseUrl": "https://api.moonshot.cn/v1",
        "defaultModel": "moonshot-v1-8k",
        "keyRequired": True,
        "docsUrl": "https://platform.moonshot.cn/console/api-keys",
        "hint": "月之暗面，模型如 moonshot-v1-8k / moonshot-v1-32k",
    },
    {
        "code": "openai",
        "name": "OpenAI",
        "baseUrl": "https://api.openai.com/v1",
        "defaultModel": "gpt-4o-mini",
        "keyRequired": True,
        "docsUrl": "https://platform.openai.com/api-keys",
        "hint": "官方接口；如走代理请把 Base URL 换成代理地址",
    },
    {
        "code": "ollama",
        "name": "本地 Ollama",
        "baseUrl": "http://127.0.0.1:11434/v1",
        "defaultModel": "qwen2.5:7b",
        "keyRequired": False,
        "docsUrl": "https://ollama.com/download",
        "hint": "内网自建，无需 API Key；请确保后端能访问到该地址",
    },
    {
        "code": "custom",
        "name": "自定义 / OpenAI 兼容",
        "baseUrl": "",
        "defaultModel": "",
        "keyRequired": True,
        "docsUrl": "",
        "hint": "任何兼容 OpenAI 协议的服务，Base URL 需包含版本段（如 /v1）",
    },
)

PROVIDER_CODES: frozenset[str] = frozenset(item["code"] for item in PROVIDER_CATALOG)

#: 测试阶段 → 中文名（页面直接展示）
STAGE_LABELS: dict[str, str] = {
    "validate": "参数校验",
    "connect": "网络连通",
    "auth": "身份鉴权",
    "notfound": "接口地址",
    "model": "模型可用",
    "server": "服务端响应",
    "ok": "连接正常",
}


def _provider(code: str | None) -> dict[str, Any]:
    for item in PROVIDER_CATALOG:
        if item["code"] == code:
            return item
    return PROVIDER_CATALOG[-1]


class AiConfigService(BaseService):
    """大模型接入配置：读取、保存、连通性测试。"""

    # ------------------------------------------------------------------ 读取
    async def _row(self) -> AiModelConfig | None:
        stmt = select(AiModelConfig).where(AiModelConfig.tenant_id == self.tenant_id)
        return (await self.session.execute(stmt)).scalars().first()

    def view(self, row: AiModelConfig | None) -> dict:
        preset = _provider(row.provider if row is not None else "custom")
        configured = bool(row) and self._configured(
            row.base_url, row.model, bool(row.api_key_cipher), preset["keyRequired"]
        )
        extra: dict[str, Any] = {
            "providerName": preset["name"],
            "enabled": bool(row and row.enabled),
            # Float 列经序列化会退化成高精度字符串，这里回填干净的数字
            "temperature": round(float(row.temperature or 0), 2) if row is not None else 0.3,
            "apiKeySet": bool(row and row.api_key_cipher),
            "apiKeyMasked": SECRET_MASK if row is not None and row.api_key_cipher else "",
            "apiKeyHint": row.api_key_hint if row is not None else None,
            "configured": configured,
            "cryptoAvailable": crypto_available(),
            "providers": [dict(item) for item in PROVIDER_CATALOG],
            "stageLabels": dict(STAGE_LABELS),
            "lastTestOk": (bool(row.last_test_ok) if row is not None and row.last_test_ok is not None else None),
            "lastTestStageLabel": (
                STAGE_LABELS.get(row.last_test_stage or "", row.last_test_stage)
                if row is not None and row.last_test_stage
                else None
            ),
        }
        if row is None:
            return {
                "id": None,
                "provider": "custom",
                "baseUrl": "",
                "model": "",
                "enabled": False,
                "temperature": 0.3,
                "maxTokens": 1024,
                "timeoutSec": 30,
                "remark": None,
                "createdAt": None,
                "updatedAt": None,
                "lastTestAt": None,
                "lastTestOk": None,
                "lastTestStage": None,
                "lastTestStageLabel": None,
                "lastTestMessage": None,
                "lastTestLatencyMs": None,
                **extra,
            }
        return serialize_row(row, extra=extra, hidden=("apiKeyCipher",))

    async def get(self) -> dict:
        return self.view(await self._row())

    async def resolve(self) -> dict:
        """供未来 AI 功能读取的只读快照（**不含**明文密钥）。"""
        row = await self._row()
        if row is None:
            return {"configured": False, "enabled": False}
        return {
            "configured": self._configured(
                row.base_url, row.model, bool(row.api_key_cipher), _provider(row.provider)["keyRequired"]
            ),
            "enabled": bool(row.enabled),
            "provider": row.provider,
            "baseUrl": row.base_url,
            "model": row.model,
            "temperature": row.temperature,
            "maxTokens": row.max_tokens,
            "timeoutSec": row.timeout_sec,
            "apiKeySet": bool(row.api_key_cipher),
            "updatedAt": serialize_row(row, hidden=("apiKeyCipher",)).get("updatedAt"),
        }

    async def resolve_secret(self) -> dict:
        """进程内使用：返回含明文密钥的完整调用参数，禁止直接暴露给 HTTP 层。"""
        data = await self.resolve()
        row = await self._row()
        data["apiKey"] = decrypt_secret(row.api_key_cipher) if row is not None else ""
        return data

    # ------------------------------------------------------------------ 保存
    @transactional
    async def save(self, payload: Mapping[str, Any]) -> dict:
        row = await self._row()
        previous_key = decrypt_secret(row.api_key_cipher) if row is not None else ""

        provider = self._provider_code(get(payload, "provider") or (row.provider if row is not None else "custom"))
        preset = _provider(provider)
        base_url = self._normalize_base_url(
            get(payload, "baseUrl", row.base_url if row is not None else "")
        )
        model = self._text(get(payload, "model", row.model if row is not None else ""))

        api_key = self._api_key(get(payload, "apiKey"), previous_key)
        if get(payload, "clearApiKey"):
            api_key = ""
        enabled = bool(get(payload, "enabled", row.enabled if row is not None else 0))

        key_required = bool(preset["keyRequired"])
        if enabled:
            if not base_url:
                self._invalid("baseUrl", "启用前请填写接口地址（Base URL）")
            if not model:
                self._invalid("model", "启用前请填写模型名")
            if key_required and not api_key:
                self._invalid("apiKey", "启用前请填写 API Key")

        if row is None:
            row = AiModelConfig(tenant_id=self.tenant_id, provider=provider, base_url="", model="")
            self.session.add(row)

        row.provider = provider
        row.base_url = base_url
        row.model = model
        if api_key != previous_key or (row.api_key_cipher and not api_key):
            row.api_key_cipher = encrypt_secret(api_key)
            row.api_key_hint = secret_tail(api_key)
        row.enabled = 1 if enabled else 0
        row.temperature = self._bounded_float(get(payload, "temperature", row.temperature), 0.3, 0.0, 2.0, "temperature")
        row.max_tokens = self._bounded_int(get(payload, "maxTokens", row.max_tokens), 1024, 1, 32768, "maxTokens")
        row.timeout_sec = self._bounded_int(get(payload, "timeoutSec", row.timeout_sec), 30, 1, 120, "timeoutSec")
        remark = get(payload, "remark")
        if remark is not None:
            row.remark = self._text(remark) or None

        await self.session.flush()
        AuditLogService(self.session).write(
            module="system",
            action="AI_CONFIG_SAVE",
            entity="ai_model_config",
            entity_id=row.id,
            summary=f"更新大模型配置：{preset['name']} · {model or '未填模型'} · {'启用' if enabled else '停用'}",
            payload={
                "provider": provider,
                "baseUrl": base_url,
                "model": model,
                "enabled": enabled,
                "apiKeyChanged": api_key != previous_key,
                "apiKeySet": bool(api_key),
            },
        )
        return self.view(row)

    # ------------------------------------------------------------------ 连通性测试
    @transactional
    async def test(self, payload: Mapping[str, Any]) -> dict:
        row = await self._row()
        stored_key = decrypt_secret(row.api_key_cipher) if row is not None else ""
        provider = self._provider_code(get(payload, "provider") or (row.provider if row is not None else "custom"))
        base_url = self._normalize_base_url(
            get(payload, "baseUrl", row.base_url if row is not None else ""), allow_empty=True
        )
        model = self._text(get(payload, "model", row.model if row is not None else ""))
        api_key = self._api_key(get(payload, "apiKey"), stored_key)
        timeout = self._bounded_int(get(payload, "timeoutSec", row.timeout_sec if row is not None else 30), 30, 1, 120, "timeoutSec")

        if not base_url:
            result = self._failure("validate", "请先填写接口地址（Base URL）再测试连接")
        elif _provider(provider)["keyRequired"] and not api_key:
            result = self._failure("validate", "请先填写 API Key 再测试连接")
        else:
            result = await self._probe(base_url=base_url, api_key=api_key, model=model, timeout=timeout)

        persisted = False
        if (
            row is not None
            and row.provider == provider
            and row.base_url == base_url
            and row.model == model
            and stored_key == api_key
        ):
            row.last_test_at = dt.datetime.now().replace(microsecond=0)
            row.last_test_ok = 1 if result["ok"] else 0
            row.last_test_stage = result["stage"]
            row.last_test_message = (result["message"] or "")[:255] or None
            row.last_test_latency_ms = result["latencyMs"]
            persisted = True
            await self.session.flush()
        return {**result, "persisted": persisted, "checkedAt": self._stamp()}

    # ------------------------------------------------------------------ 探测实现
    async def _probe(self, *, base_url: str, api_key: str, model: str, timeout: int) -> dict:
        if httpx is None:  # pragma: no cover - 缺依赖的环境
            return self._failure("connect", "服务端缺少 httpx 依赖，无法发起连通性测试")
        started = time.perf_counter()
        base = base_url.rstrip("/")
        headers = {
            "Accept": "application/json",
            "User-Agent": "blacklake-ai-config/1.0",
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            async with httpx.AsyncClient(
                timeout=timeout, transport=HTTP_TRANSPORT, follow_redirects=True
            ) as client:
                models = await self._probe_models(client, base, headers)
                if models["ok"] or models["stage"] == "auth":
                    return self._finish(models, started)
                if not model:
                    models["message"] = f"{models['message']}；且未填写模型名，无法回落到对话接口"
                    return self._finish(models, started, attempts=1)
                chat = await self._probe_chat(client, base, headers, model)
                if chat["ok"]:
                    chat["message"] = f"{chat['message']}（模型列表接口：{models['message']}）"
                return self._finish(chat, started, attempts=2)
        except httpx.InvalidURL:
            return self._failure("validate", "接口地址格式不正确，请填写以 http:// 或 https:// 开头的完整地址")
        except httpx.TimeoutException:
            return self._failure("connect", f"请求超时（>{timeout}s），请检查网络或调大超时时间")
        except httpx.HTTPError as exc:
            return self._failure("connect", f"无法连接到服务：{type(exc).__name__}，请检查接口地址与网络策略")
        except Exception as exc:  # pragma: no cover - 兜底，绝不把 500 抛给前端
            logger.warning("大模型连通性测试异常：%s", exc)
            return self._failure("connect", f"测试过程中出现异常：{type(exc).__name__}")

    async def _probe_models(self, client, base: str, headers: dict[str, str]) -> dict:
        url = f"{base}/models"
        resp = await client.get(url, headers=headers)
        if resp.status_code == 200:
            models = self._model_ids(resp)
            return {
                "ok": True,
                "stage": "ok",
                "stageLabel": STAGE_LABELS["ok"],
                "endpoint": "GET /models",
                "httpStatus": 200,
                "models": models,
                "modelCount": len(models),
                "message": (
                    f"连接正常，可用模型 {len(models)} 个" if models else "连接正常（服务端未返回模型列表）"
                ),
            }
        if resp.status_code in (401, 403):
            return self._stage_failure(
                "auth",
                f"鉴权失败（HTTP {resp.status_code}），请检查 API Key 是否正确、是否已过期",
                endpoint="GET /models",
                http_status=resp.status_code,
            )
        return self._stage_failure(
            "notfound" if resp.status_code == 404 else "server",
            f"模型列表接口返回 HTTP {resp.status_code}",
            endpoint="GET /models",
            http_status=resp.status_code,
        )

    async def _probe_chat(self, client, base: str, headers: dict[str, str], model: str) -> dict:
        url = f"{base}/chat/completions"
        body = {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "stream": False,
        }
        resp = await client.post(url, headers={**headers, "Content-Type": "application/json"}, json=body)
        if resp.status_code == 200:
            return {
                "ok": True,
                "stage": "ok",
                "stageLabel": STAGE_LABELS["ok"],
                "endpoint": "POST /chat/completions",
                "httpStatus": 200,
                "models": [model],
                "modelCount": 1,
                "message": f"对话接口可用，模型 {model} 已响应",
            }
        snippet = self._snippet(resp)
        if resp.status_code in (401, 403):
            return self._stage_failure(
                "auth",
                f"鉴权失败（HTTP {resp.status_code}），请检查 API Key",
                endpoint="POST /chat/completions",
                http_status=resp.status_code,
            )
        if resp.status_code == 404:
            return self._stage_failure(
                "notfound",
                "对话接口不存在（HTTP 404），请确认 Base URL 是否包含版本段（如 /v1）",
                endpoint="POST /chat/completions",
                http_status=404,
            )
        if resp.status_code in (400, 422) and "model" in snippet.lower():
            return self._stage_failure(
                "model",
                f"模型名可能不可用：{snippet}",
                endpoint="POST /chat/completions",
                http_status=resp.status_code,
            )
        return self._stage_failure(
            "server",
            f"对话接口返回 HTTP {resp.status_code}：{snippet}",
            endpoint="POST /chat/completions",
            http_status=resp.status_code,
        )

    # ------------------------------------------------------------------ 小工具
    @staticmethod
    def _model_ids(resp) -> list[str]:
        try:
            body = resp.json()
        except Exception:
            return []
        raw = body.get("data") if isinstance(body, dict) else None
        if raw is None and isinstance(body, dict):
            raw = body.get("models")
        if not isinstance(raw, list):
            return []
        ids: list[str] = []
        for item in raw:
            if isinstance(item, dict):
                value = item.get("id") or item.get("name") or item.get("model")
            else:
                value = item
            if value:
                ids.append(str(value))
            if len(ids) >= 100:
                break
        return ids

    @staticmethod
    def _snippet(resp, limit: int = 160) -> str:
        try:
            text = resp.text or ""
        except Exception:  # pragma: no cover
            text = ""
        text = " ".join(text.split())
        return text[:limit] or "无响应内容"

    @staticmethod
    def _stamp() -> str:
        return dt.datetime.now().replace(microsecond=0).isoformat(timespec="seconds")

    @staticmethod
    def _finish(result: dict, started: float, *, attempts: int = 1) -> dict:
        return {
            **result,
            "attempts": attempts,
            "latencyMs": max(0, int((time.perf_counter() - started) * 1000)),
        }

    @staticmethod
    def _failure(stage: str, message: str) -> dict:
        return {
            "ok": False,
            "stage": stage,
            "stageLabel": STAGE_LABELS.get(stage, stage),
            "endpoint": None,
            "httpStatus": None,
            "models": [],
            "modelCount": 0,
            "attempts": 0,
            "latencyMs": 0,
            "message": message,
        }

    def _stage_failure(self, stage: str, message: str, *, endpoint: str, http_status: int | None) -> dict:
        return {
            "ok": False,
            "stage": stage,
            "stageLabel": STAGE_LABELS.get(stage, stage),
            "endpoint": endpoint,
            "httpStatus": http_status,
            "models": [],
            "modelCount": 0,
            "attempts": 1,
            "latencyMs": 0,
            "message": message,
        }

    @staticmethod
    def _configured(base_url: str | None, model: str | None, key_set: bool, key_required: bool) -> bool:
        return bool((base_url or "").strip()) and bool((model or "").strip()) and (key_set or not key_required)

    @staticmethod
    def _provider_code(value: Any) -> str:
        code = str(value or "custom").strip().lower()
        return code if code in PROVIDER_CODES else "custom"

    @staticmethod
    def _text(value: Any) -> str:
        return str(value or "").strip()

    @classmethod
    def _api_key(cls, raw: Any, fallback: str) -> str:
        """空值或掩码表示「不修改」，回落到库中已存密钥。"""
        text = "" if raw is None else str(raw).strip()
        if not text or text == SECRET_MASK:
            return fallback
        return text

    @staticmethod
    def _invalid(field: str, message: str) -> None:
        raise AppError(
            ErrorCode.VALIDATION,
            message,
            detail={"field": field},
            errors=[{"field": field, "message": message}],
        )

    @classmethod
    def _normalize_base_url(cls, value: Any, *, allow_empty: bool = False) -> str:
        """规整 Base URL：去尾斜杠、纠正连带粘贴的端点路径、校验协议。"""
        text = cls._text(value)
        if not text:
            if allow_empty:
                return ""
            cls._invalid("baseUrl", "接口地址（Base URL）不能为空")
        for suffix in ("/chat/completions", "/models", "/completions"):
            if text.lower().endswith(suffix):
                text = text[: -len(suffix)]
                break
        text = text.rstrip("/")
        parsed = urlparse(text)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            cls._invalid("baseUrl", "接口地址需以 http:// 或 https:// 开头，例如 https://api.deepseek.com/v1")
        return text

    @classmethod
    def _bounded_float(cls, value: Any, default: float, low: float, high: float, field: str) -> float:
        if value in (None, ""):
            return default
        try:
            number = float(value)
        except (TypeError, ValueError):
            cls._invalid(field, f"{field} 必须为数字")
        if not (low <= number <= high):
            cls._invalid(field, f"{field} 需在 {low} ~ {high} 之间")
        return number

    @classmethod
    def _bounded_int(cls, value: Any, default: int, low: int, high: int, field: str) -> int:
        if value in (None, ""):
            return default
        try:
            number = int(value)
        except (TypeError, ValueError):
            cls._invalid(field, f"{field} 必须为整数")
        if not (low <= number <= high):
            cls._invalid(field, f"{field} 需在 {low} ~ {high} 之间")
        return number
