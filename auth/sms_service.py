"""
短信发送服务
============
- 支持阿里云短信 SDK 发送验证码
- 支持 Redis 缓存验证码（5 分钟过期）
- 同时将验证码写入 MySQL sms_verification_logs 表作为持久化备份
- 未配置阿里云 AK 时自动降级为 Mock 模式（开发/测试用）
"""

from __future__ import annotations

import json
import logging
import os
import random
import time
from pathlib import Path
from typing import Any

import redis

from .models import save_sms_code

logger = logging.getLogger("deepagent_plc.auth")

# ── 项目路径 ──
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CONFIG_DIR = _PROJECT_ROOT / "config"

# ── Redis 配置 ──
REDIS_HOST = os.environ.get("REDIS_HOST", "127.0.0.1")
REDIS_PORT = int(os.environ.get("REDIS_PORT", 6379))
REDIS_DB = int(os.environ.get("REDIS_DB", 0))
REDIS_PASSWORD = os.environ.get("REDIS_PASSWORD", "")
SMS_CODE_TTL = int(os.environ.get("SMS_CODE_TTL", 300))  # 5 分钟

# ── 阿里云短信配置（从 config/sms_config.json 加载） ──
_sms_config: dict[str, Any] = {}


def _load_sms_config() -> dict[str, Any]:
    """加载阿里云短信配置文件，失败则返回空字典（降级为 Mock 模式）"""
    config_path = _CONFIG_DIR / "sms_config.json"
    if not config_path.exists():
        logger.warning("短信配置文件不存在: %s，将使用 Mock 模式", config_path)
        return {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        logger.info("短信配置加载成功 | sign_name=%s template_code=%s",
                     cfg.get("sign_name"), cfg.get("template_code"))
        return cfg
    except Exception as e:
        logger.warning("短信配置文件解析失败: %s，将使用 Mock 模式", e)
        return {}


_sms_config = _load_sms_config()


def _get_sms_config(key: str, default: Any = "") -> Any:
    """从配置中读取值，优先环境变量，其次配置文件"""
    env_key = f"ALIBABA_{key.upper()}"
    env_val = os.environ.get(env_key)
    if env_val is not None:
        return env_val
    return _sms_config.get(key, default)


def _env_bool(value: Any) -> bool:
    """把 JSON 布尔值或字符串环境变量统一转成 bool（"false"/"0"/"no"/"off" 为假）。"""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


# 阿里云短信参数
ALIBABA_ACCESS_KEY_ID = _get_sms_config("access_key_id")
ALIBABA_ACCESS_KEY_SECRET = _get_sms_config("access_key_secret")
ALIBABA_SIGN_NAME = _get_sms_config("sign_name", "合肥玉锦十雨智能科技有限")
ALIBABA_TEMPLATE_CODE = _get_sms_config("template_code", "")
ALIBABA_TEMPLATE_PARAM_KEY = _get_sms_config("template_param_key", "code")
ALIBABA_USE_CREDENTIAL_CLIENT = _env_bool(_get_sms_config("use_credential_client", True))

# 是否启用阿里云短信：
# - CredentialClient 模式：sign_name + template_code 配置完整即启用
# - AK/SK 模式：需要 AK ID + AK Secret + template_code 三者完整
_ALIBABA_ENABLED = (
    (ALIBABA_USE_CREDENTIAL_CLIENT and bool(ALIBABA_SIGN_NAME and ALIBABA_TEMPLATE_CODE))
    or bool(ALIBABA_ACCESS_KEY_ID and ALIBABA_ACCESS_KEY_SECRET and ALIBABA_TEMPLATE_CODE)
)

# ── 阿里云 SMS 客户端（懒加载） ──
_dysmsapi_client: Any = None


def _get_alibaba_client():
    """
    获取阿里云 Dysmsapi 客户端（懒加载 + 单例）。

    优先级：
    1. CredentialClient（无AK方式，推荐）—— 通过环境变量或 ECS RAM 角色获取凭据
    2. AK/SK 方式 —— 从配置文件读取（回退方案）
    """
    global _dysmsapi_client
    if _dysmsapi_client is not None:
        return _dysmsapi_client

    if not _ALIBABA_ENABLED:
        return None

    try:
        from alibabacloud_dysmsapi20170525.client import Client as DysmsapiClient
        from alibabacloud_tea_openapi import models as open_api_models

        # ── 方式 1：CredentialClient（推荐，无AK方式）──
        if ALIBABA_USE_CREDENTIAL_CLIENT:
            try:
                from alibabacloud_credentials.client import Client as CredentialClient

                credential = CredentialClient()
                config = open_api_models.Config(credential=credential)
                config.endpoint = "dysmsapi.aliyuncs.com"
                _dysmsapi_client = DysmsapiClient(config)
                logger.info("阿里云短信客户端初始化成功（CredentialClient 无AK方式）")
                return _dysmsapi_client
            except ImportError:
                logger.warning(
                    "未安装 alibabacloud_credentials，回退到 AK/SK 方式。"
                    "推荐安装: pip install alibabacloud_credentials"
                )
            except Exception as e:
                logger.warning("CredentialClient 初始化失败，回退到 AK/SK 方式 | error=%s", e)

        # ── 方式 2：AK/SK（回退）──
        if ALIBABA_ACCESS_KEY_ID and ALIBABA_ACCESS_KEY_SECRET:
            config = open_api_models.Config()
            config.access_key_id = ALIBABA_ACCESS_KEY_ID
            config.access_key_secret = ALIBABA_ACCESS_KEY_SECRET
            config.endpoint = "dysmsapi.aliyuncs.com"
            _dysmsapi_client = DysmsapiClient(config)
            logger.info("阿里云短信客户端初始化成功（AK/SK 方式）")
            return _dysmsapi_client

        logger.error("阿里云短信客户端初始化失败：无可用凭据")
        return None

    except ImportError:
        logger.error(
            "未安装阿里云短信 SDK，请执行: "
            "pip install alibabacloud_dysmsapi20170525 alibabacloud_tea_openapi"
        )
        return None
    except Exception as e:
        logger.exception("阿里云短信客户端初始化失败 | error=%s", e)
        return None

# ── Redis 连接池 ──
_redis_pool: redis.Redis | None = None


def _get_redis() -> redis.Redis | None:
    """获取 Redis 连接，连接失败返回 None"""
    global _redis_pool
    if _redis_pool is not None:
        try:
            _redis_pool.ping()
            return _redis_pool
        except Exception:
            pass

    try:
        _redis_pool = redis.Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            db=REDIS_DB,
            password=REDIS_PASSWORD or None,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        _redis_pool.ping()
        logger.info("Redis 连接成功 | host=%s:%d db=%d", REDIS_HOST, REDIS_PORT, REDIS_DB)
        return _redis_pool
    except Exception as e:
        logger.warning("Redis 连接失败，将仅使用 MySQL 存储验证码 | error=%s", e)
        _redis_pool = None
        return None


def _redis_key(phone: str, purpose: str) -> str:
    """生成 Redis key"""
    return f"sms:code:{purpose}:{phone}"


# ─────────────────────────────────────────────
# 核心接口
# ─────────────────────────────────────────────

def generate_code(length: int = 6) -> str:
    """生成随机数字验证码"""
    return "".join(str(random.randint(0, 9)) for _ in range(length))


def send_sms(phone: str, code: str) -> dict[str, Any]:
    """
    发送短信验证码。

    优先使用阿里云短信 SDK；未配置 AK 时降级为 Mock 模式。
    """
    if _ALIBABA_ENABLED:
        return _send_sms_via_aliyun(phone, code)
    else:
        return _send_sms_mock(phone, code)


def store_code(phone: str, code: str, purpose: str = "login", ttl: int = SMS_CODE_TTL) -> None:
    """将验证码存储到 Redis + MySQL"""
    # 1. Redis 缓存
    r = _get_redis()
    if r:
        try:
            key = _redis_key(phone, purpose)
            r.setex(key, ttl, code)
            logger.info("验证码已存入 Redis | phone=%s purpose=%s ttl=%ds", phone, purpose, ttl)
        except Exception as e:
            logger.warning("Redis 存储验证码失败 | phone=%s error=%s", phone, e)

    # 2. MySQL 持久化
    try:
        ttl_minutes = max(1, ttl // 60)
        save_sms_code(phone, code, purpose, ttl_minutes)
        logger.info("验证码已存入 MySQL | phone=%s purpose=%s", phone, purpose)
    except Exception as e:
        logger.error("MySQL 存储验证码失败 | phone=%s error=%s", phone, e)


def verify_code(phone: str, code: str, purpose: str = "login") -> bool:
    """
    校验验证码。

    优先从 Redis 校验；Redis 不可用时从 MySQL 校验。
    """
    # 1. Redis 校验
    r = _get_redis()
    if r:
        try:
            key = _redis_key(phone, purpose)
            stored = r.get(key)
            if stored and stored == code:
                r.delete(key)  # 验证成功后删除，防止重复使用
                logger.info("Redis 验证码校验成功 | phone=%s purpose=%s", phone, purpose)
                return True
        except Exception as e:
            logger.warning("Redis 校验验证码失败，回退到 MySQL | phone=%s error=%s", phone, e)

    # 2. MySQL 校验（回退方案）
    from .models import verify_sms_code as mysql_verify

    result = mysql_verify(phone, code, purpose)
    logger.info("MySQL 验证码校验 | phone=%s purpose=%s result=%s", phone, purpose, result)
    return result


def check_send_throttle(phone: str, purpose: str = "login", min_interval: int = 60) -> int | None:
    """
    检查发送频率限制。

    返回剩余等待秒数（0 表示可以发送），Redis 不可用时返回 None（放行）。
    """
    r = _get_redis()
    if not r:
        return None  # Redis 不可用时放行

    throttle_key = f"sms:throttle:{purpose}:{phone}"
    try:
        ttl = r.ttl(throttle_key)
        if ttl > 0:
            return ttl
        r.setex(throttle_key, min_interval, "1")
        return 0
    except Exception:
        return None


# ─────────────────────────────────────────────
# 私有：阿里云短信 SDK 发送
# ─────────────────────────────────────────────

def _send_sms_via_aliyun(phone: str, code: str) -> dict[str, Any]:
    """
    使用阿里云 Dysmsapi SDK 发送短信验证码。

    Args:
        phone: 接收手机号（11 位中国大陆手机号）
        code: 6 位数字验证码

    Returns:
        {"success": True, "message": "...", "biz_id": "..."}  成功
        {"success": False, "error": "..."}                    失败
    """
    import json as _json

    client = _get_alibaba_client()
    if client is None:
        logger.error("阿里云短信客户端不可用，发送失败")
        return {"success": False, "error": "短信服务未就绪，请联系管理员"}

    try:
        from alibabacloud_dysmsapi20170525 import models as dysmsapi_models
        from alibabacloud_tea_util import models as util_models
        from alibabacloud_tea_util.client import Client as UtilClient

        # 构造模板参数 JSON，如 {"code":"482951"}
        template_param = _json.dumps({ALIBABA_TEMPLATE_PARAM_KEY: code}, ensure_ascii=False)

        send_req = dysmsapi_models.SendSmsRequest(
            phone_numbers=phone,
            sign_name=ALIBABA_SIGN_NAME,
            template_code=ALIBABA_TEMPLATE_CODE,
            template_param=template_param,
        )

        runtime = util_models.RuntimeOptions()
        send_resp = client.send_sms_with_options(send_req, runtime)
        resp_code = send_resp.body.code
        biz_id = send_resp.body.biz_id

        if UtilClient.equal_string(resp_code, "OK"):
            masked = phone[:3] + "****" + phone[-4:] if len(phone) > 7 else phone
            logger.info(
                "阿里云短信发送成功 | phone=%s biz_id=%s template=%s",
                masked, biz_id, ALIBABA_TEMPLATE_CODE,
            )
            return {
                "success": True,
                "message": f"验证码已发送至 {masked}",
                "biz_id": biz_id,
            }
        else:
            err_msg = send_resp.body.message
            logger.error(
                "阿里云短信发送失败 | phone=%s code=%s message=%s",
                phone[:3] + "****", resp_code, err_msg,
            )
            return {"success": False, "error": f"短信发送失败: {err_msg}"}

    except Exception as e:
        logger.exception("阿里云短信发送异常 | phone=%s error=%s", phone[:3] + "****", e)
        return {"success": False, "error": f"短信发送异常: {str(e)}"}


def _send_sms_mock(phone: str, code: str) -> dict[str, Any]:
    """Mock 模式：仅打印验证码到日志，用于开发测试"""
    logger.info("=" * 50)
    logger.info("📱 [MOCK SMS] 验证码已生成（阿里云短信未配置）")
    logger.info("   手机号: %s", phone)
    logger.info("   验证码: %s", code)
    logger.info("   有效期: %d 秒", SMS_CODE_TTL)
    logger.info("=" * 50)
    masked_phone = phone[:3] + "****" + phone[-4:] if len(phone) > 7 else phone
    return {
        "success": True,
        "message": f"验证码已发送至 {masked_phone}（Mock 模式）",
        "code": code,  # 仅 Mock 模式返回验证码明文，生产环境应删除此行
    }
