"""敏感配置的对称加密（大模型 API Key、第三方密钥等）。

设计要点：

* 算法：``Fernet``（AES-128-CBC + HMAC-SHA256），密钥由 ``APP_SECRET_KEY`` 经
  HKDF-SHA256 派生，**同一个 ``APP_SECRET_KEY`` 才能解开已入库的密文**；
* 密文统一带 ``enc:v1:`` 前缀，便于将来无痛换算法（``v2``）；
* ``decrypt_secret`` 对**没有前缀的历史明文**原样返回，做到向后兼容；
* ``cryptography`` 未安装时降级为「明文存储 + 标记不可用」，由接口层把
  ``cryptoAvailable=false`` 透出到页面横幅，绝不静默降级。
"""

from __future__ import annotations

import base64
import logging

from app.core.config import get_settings

logger = logging.getLogger(__name__)

#: 密文前缀（``enc:v1:<fernet-token>``）
SECRET_PREFIX = "enc:v1:"

#: 读接口回显用的掩码；提交该值表示「不修改」
SECRET_MASK = "******"

_HKDF_SALT = b"blacklake.secret.v1"
_HKDF_INFO = b"ai-config"
_warned_no_key = False
_warned_no_crypto = False


def crypto_available() -> bool:
    """当前进程是否具备真正的对称加密能力。"""
    try:
        import cryptography  # noqa: F401
    except Exception:  # pragma: no cover - 仅缺依赖的部署环境触发
        return False
    return True


def _root_key() -> str:
    """根密钥：优先 ``APP_SECRET_KEY``，缺省回落 JWT 密钥（并告警一次）。"""
    global _warned_no_key
    settings = get_settings()
    key = (settings.secret_key or "").strip()
    if key:
        return key
    if not _warned_no_key:
        logger.warning(
            "APP_SECRET_KEY 未配置，敏感配置改用 JWT 密钥派生密钥；生产环境请显式配置 APP_SECRET_KEY"
        )
        _warned_no_key = True
    return settings.jwt_secret or "dev-secret-change-me"


def _fernet():
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    derived = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=_HKDF_SALT, info=_HKDF_INFO
    ).derive(_root_key().encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derived))


def is_encrypted(value: str | None) -> bool:
    return bool(value) and str(value).startswith(SECRET_PREFIX)


def encrypt_secret(value: str | None) -> str | None:
    """加密入库值；空值返回 ``None``，已是密文则幂等返回。"""
    global _warned_no_crypto
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if is_encrypted(text):
        return text
    if not crypto_available():
        if not _warned_no_crypto:
            logger.error("cryptography 不可用，敏感配置将以明文存储！请安装 cryptography")
            _warned_no_crypto = True
        return text
    return SECRET_PREFIX + _fernet().encrypt(text.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str | None) -> str:
    """解密；历史明文原样返回，密文损坏时返回空串（绝不把密文当密钥用）。"""
    if not value:
        return ""
    text = str(value)
    if not is_encrypted(text):
        return text
    if not crypto_available():
        return ""
    try:
        return _fernet().decrypt(text[len(SECRET_PREFIX):].encode("ascii")).decode("utf-8")
    except Exception:
        logger.warning("敏感配置解密失败（APP_SECRET_KEY 可能已变更），请重新录入")
        return ""


def secret_tail(value: str | None, length: int = 4) -> str | None:
    """取明文尾号，用于「已配置（尾号 abcd）」提示；过短的值整体掩掉。"""
    text = (value or "").strip()
    if not text:
        return None
    if len(text) <= length + 2:
        return "*" * len(text)
    return text[-length:]
