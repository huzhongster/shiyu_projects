# -*- coding: utf-8 -*-
"""services.auth_crypto —— 令牌摘要、验证码图片与 WebCrypto 请求验签。

浏览器侧使用不可导出的 ECDSA P-256 私钥，``crypto.subtle.sign`` 输出的是
IEEE P1363 的 ``r || s``（P-256 为 64 字节）；``cryptography`` 需要 DER，
因此这里显式转换，不能直接把原始签名交给 ``verify``。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import re
import secrets
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from services.auth_settings import auth_secret



def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    value = str(text or "").strip()
    if not value:
        raise ValueError("empty base64url")
    pad = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + pad)


def sha256_hex(text: str | bytes) -> str:
    raw = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(raw).hexdigest()


def token_hash(token: str) -> str:
    return sha256_hex(str(token or ""))


def hmac_hex(purpose: str, value: str) -> str:
    key = auth_secret().encode("utf-8")
    msg = f"{purpose}\x00{value}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_nonce() -> str:
    return secrets.token_urlsafe(24)


CAPTCHA_DIGITS = "23456789"
CAPTCHA_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ"


def generate_captcha_code(length: int = 5) -> str:
    """生成严格数字/字母交替的验证码；起始类别随机。"""
    size = min(8, max(4, int(length)))
    start_digit = secrets.choice((True, False))
    chars: list[str] = []
    for idx in range(size):
        use_digit = start_digit if idx % 2 == 0 else not start_digit
        pool = CAPTCHA_DIGITS if use_digit else CAPTCHA_LETTERS
        chars.append(secrets.choice(pool))
    return "".join(chars)


def normalize_captcha_code(code: str) -> str:
    return str(code or "").strip().upper()


def captcha_format_valid(code: str, length: int) -> bool:
    text = normalize_captcha_code(code)
    return len(text) == int(length) and bool(re.fullmatch(r"[A-Z0-9]+", text))


def captcha_digest(captcha_id: str, code: str) -> str:
    return hmac_hex("captcha", f"{captcha_id}:{normalize_captcha_code(code)}")


def throttle_key(scope: str, value: str) -> str:
    return hmac_hex(f"throttle:{scope}", str(value or "").strip().lower())


def canonical_request(
    method: str,
    path: str,
    query: str,
    timestamp: str,
    nonce: str,
    body_sha256: str,
) -> bytes:
    """与前端 ``src/auth/requestSigner.js`` 保持逐字节一致。"""
    parts = [
        "JAC-REQ-V1",
        str(method or "").upper(),
        str(path or ""),
        str(query or ""),
        str(timestamp or ""),
        str(nonce or ""),
        str(body_sha256 or ""),
    ]
    return "\n".join(parts).encode("utf-8")


def _public_key_from_jwk(jwk: dict[str, Any]) -> ec.EllipticCurvePublicKey:
    if not isinstance(jwk, dict) or jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise ValueError("unsupported device key")
    x = b64url_decode(str(jwk.get("x") or ""))
    y = b64url_decode(str(jwk.get("y") or ""))
    if len(x) != 32 or len(y) != 32:
        raise ValueError("invalid P-256 coordinates")
    numbers = ec.EllipticCurvePublicNumbers(
        int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()
    )
    return numbers.public_key()


def verify_request_signature(
    jwk: dict[str, Any], message: bytes, signature_b64u: str
) -> bool:
    try:
        raw = b64url_decode(signature_b64u)
        if len(raw) == 64:
            der = encode_dss_signature(
                int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
            )
        else:
            der = raw
        _public_key_from_jwk(jwk).verify(der, message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def validate_public_jwk(jwk: Any) -> dict[str, Any]:
    if not isinstance(jwk, dict):
        raise ValueError("publicKey 必须是 JWK 对象")
    clean = {
        "kty": "EC",
        "crv": "P-256",
        "x": str(jwk.get("x") or ""),
        "y": str(jwk.get("y") or ""),
    }
    # 只接受公钥字段；绝不允许前端传入私钥分量。
    if "d" in jwk:
        raise ValueError("publicKey 不得包含私钥")
    _public_key_from_jwk(clean)
    if len(clean["x"]) > 128 or len(clean["y"]) > 128:
        raise ValueError("publicKey 过长")
    return clean


# ============================================================
# 栅格化验证码
# ============================================================
def _font(size: int):
    from PIL import ImageFont

    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def make_captcha_png(code: str) -> bytes:
    """生成带覆盖性障碍物的 PNG；答案不作为文本或元数据暴露。"""
    from PIL import Image, ImageDraw

    text = normalize_captcha_code(code)
    width = max(132, 30 + len(text) * 28)
    height = 46
    rng = secrets.SystemRandom()
    bg = (rng.randint(238, 248), rng.randint(242, 250), rng.randint(246, 252))
    img = Image.new("RGB", (width, height), bg)

    # 背景层：浅色噪点与细线
    bg_draw = ImageDraw.Draw(img)
    for _ in range(5):
        bg_draw.line(
            (rng.randint(0, width), rng.randint(0, height),
             rng.randint(0, width), rng.randint(0, height)),
            fill=(rng.randint(190, 220), rng.randint(195, 225), rng.randint(205, 230)),
            width=1,
        )
    for _ in range(140):
        x, y = rng.randint(0, width - 1), rng.randint(0, height - 1)
        bg_draw.point((x, y), fill=(rng.randint(150, 205), rng.randint(155, 210),
                                    rng.randint(165, 215)))

    palette = [(31, 41, 55), (127, 29, 29), (30, 58, 138), (6, 95, 70),
               (107, 33, 168), (154, 52, 18)]
    step = (width - 24) / max(1, len(text))
    for idx, ch in enumerate(text):
        size = rng.randint(26, 33)
        font = _font(size)
        glyph = Image.new("RGBA", (int(step) + 18, 44), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glyph)
        color = palette[(idx + rng.randint(0, 2)) % len(palette)]
        gdraw.text((6, rng.randint(0, 4)), ch, font=font, fill=color + (255,))
        glyph = glyph.rotate(
            rng.randint(-24, 24), expand=False, resample=Image.Resampling.BICUBIC
        )
        x = int(8 + idx * step + rng.randint(-3, 3))
        y = rng.randint(-1, 4)
        img.paste(glyph, (x, y), glyph)

    # 前景层：跨字符曲线与斜线覆盖在文字之上，做成半透明障碍物
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for _ in range(3):
        points = []
        x = -4
        while x < width + 4:
            points.append((x, rng.randint(2, height - 2)))
            x += rng.randint(12, 24)
        odraw.line(
            points, fill=(rng.randint(55, 130), rng.randint(65, 135),
                          rng.randint(75, 145), rng.randint(90, 145)),
            width=rng.choice((1, 1, 2)), joint="curve",
        )
    for _ in range(70):
        x, y = rng.randint(0, width - 1), rng.randint(0, height - 1)
        odraw.point((x, y), fill=(rng.randint(60, 150), rng.randint(70, 155),
                                  rng.randint(80, 165), rng.randint(80, 150)))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()
