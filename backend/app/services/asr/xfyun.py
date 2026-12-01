"""科大讯飞「语音听写（流式）」WebAPI 提供方。

协议要点（官方文档 https://www.xfyun.cn/doc/asr/voicedictation/API.html）：

* 端点 ``wss://iat-api.xfyun.cn/v2/iat``，鉴权三件套放在 query 上：
  ``authorization`` / ``date`` / ``host``；
* ``signature_origin`` = ``host: {host}\\ndate: {date}\\nGET /v2/iat HTTP/1.1``，
  用 ``APISecret`` 做 HMAC-SHA256 再 base64；
* 首帧带 ``common`` + ``business``，中帧 ``data.status=1``，尾帧 ``data.status=2``；
* 每帧 1280 字节、间隔 40ms；单会话 ≤60s，10s 不发送会被断开；
* ``nunum=1`` 让服务端直接输出阿拉伯数字（与本地 ``cn_to_number`` 双保险）；
* ``dwa=wpgs`` 开启动态修正，按 ``pgs=apd/rpl`` + ``rg`` 拼接文本。

本模块**不吞异常**：鉴权失败、流控、参数错误一律映射成 ``AppError`` 抛给
``VoiceService.transcribe()``，由它统一转成 ``degraded`` 结果 —— 这样错误码可被测，
降级策略只有一处。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from email.utils import formatdate
from typing import Any, Iterable, Mapping
from urllib.parse import quote

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode

from .base import AUDIO_MP3, AsrResult

HOST = "iat-api.xfyun.cn"
PATH = "/v2/iat"
WS_URL = f"wss://{HOST}{PATH}"

#: 每帧字节数（官方建议 1280B = 40ms 的 16k/16bit/单声道 PCM）
FRAME_BYTES = 1280
#: 帧间隔（秒）
FRAME_INTERVAL = 0.04

#: 讯飞错误码 → 平台错误码
ERROR_MAP = {
    # appid 未授权 / 授权过期 / 未开通
    10005: ErrorCode.FEATURE_DISABLED,
    11203: ErrorCode.FEATURE_DISABLED,
    10313: ErrorCode.FEATURE_DISABLED,
    # 未授权、用量超限、日/秒级流控
    11200: ErrorCode.RATE_LIMITED,
    11201: ErrorCode.RATE_LIMITED,
    11202: ErrorCode.RATE_LIMITED,
    # 参数不合法 / status 非法 / 会话超时 / JSON / base64
    10163: ErrorCode.VALIDATION,
    10165: ErrorCode.VALIDATION,
    10114: ErrorCode.VALIDATION,
    10139: ErrorCode.VALIDATION,
    10160: ErrorCode.VALIDATION,
    10161: ErrorCode.VALIDATION,
}

#: 出错即关闭连接（官方要求 ``code != 0`` 必须关闭）
FATAL = True


def map_code(code: int) -> ErrorCode:
    """讯飞错误码 → 平台错误码（未知码统一按外部服务错误处理）。"""
    return ERROR_MAP.get(int(code), ErrorCode.EXTERNAL_ERROR)


def build_auth_url(api_key: str, api_secret: str, *, host: str = HOST,
                   path: str = PATH, now: float | None = None) -> str:
    """构造带签名的 wss 地址。``now`` 可注入，便于单测复现签名。"""
    date = formatdate(timeval=now if now is not None else time.time(), usegmt=True)
    signature_origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
    digest = hmac.new(
        api_secret.encode("utf-8"), signature_origin.encode("utf-8"), hashlib.sha256
    ).digest()
    signature = base64.b64encode(digest).decode("utf-8")
    authorization_origin = (
        f'api_key="{api_key}", algorithm="hmac-sha256", '
        f'headers="host date request-line", signature="{signature}"'
    )
    authorization = base64.b64encode(authorization_origin.encode("utf-8")).decode("utf-8")
    return (
        f"wss://{host}{path}?authorization={quote(authorization)}"
        f"&date={quote(date)}&host={host}"
    )


def frames(payload: bytes, size: int = FRAME_BYTES) -> Iterable[bytes]:
    """把整段音频切成固定大小的帧。"""
    for start in range(0, len(payload), size):
        yield payload[start:start + size]


def join_segments(last: dict[int, str], result: Mapping[str, Any]) -> dict[int, str]:
    """按 ``pgs``/``rg`` 把一帧结果并入已识别文本（``wpgs`` 动态修正）。"""
    sn = int(result.get("sn") or 0)
    text = "".join(
        "".join(seg.get("w") or "" for seg in (word.get("cw") or []))
        for word in (result.get("ws") or [])
    )
    if result.get("pgs") == "rpl":
        span = result.get("rg") or []
        if len(span) == 2:
            for key in list(last):
                if int(span[0]) <= key <= int(span[1]):
                    last.pop(key, None)
    last[sn] = text
    return last


class XfyunIatProvider:
    """讯飞语音听写（流式）提供方。"""

    name = "xfyun"

    def __init__(
        self,
        *,
        app_id: str = "",
        api_key: str = "",
        api_secret: str = "",
        timeout: float = 8.0,
        max_seconds: int = 60,
    ) -> None:
        self.app_id = app_id
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = float(timeout or 8.0)
        self.max_seconds = int(max_seconds or 60)

    # ------------------------------------------------------------------ 构造
    @classmethod
    def from_settings(cls) -> "XfyunIatProvider":
        cfg = get_settings()
        return cls(
            app_id=cfg.voice_asr_app_id,
            api_key=cfg.voice_asr_api_key,
            api_secret=cfg.voice_asr_api_secret,
            timeout=cfg.voice_asr_timeout,
            max_seconds=cfg.voice_asr_max_seconds,
        )

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.api_key and self.api_secret)

    # ------------------------------------------------------------------ 主流程
    async def transcribe(
        self, audio: bytes, *, fmt: str = "pcm", sample_rate: int = 16000
    ) -> AsrResult:
        if not self.configured:
            raise AppError(
                ErrorCode.FEATURE_DISABLED,
                "语音识别服务未配置（缺少讯飞 appId / apiKey / apiSecret）",
                detail={"provider": self.name},
            )
        if not audio:
            raise AppError(ErrorCode.VALIDATION, "音频内容为空")
        limit = self.max_seconds * sample_rate * 2
        if len(audio) > limit:
            audio = audio[:limit]

        started = time.time()
        try:
            text = await asyncio.wait_for(self._stream(audio, fmt=fmt,
                                                        sample_rate=sample_rate),
                                           timeout=self.timeout)
        except asyncio.TimeoutError as exc:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"语音识别超时（>{self.timeout:g}s）",
                detail={"provider": self.name},
            ) from exc
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001 - 网络/协议异常统一按外部错误
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"语音识别失败：{exc.__class__.__name__}",
                detail={"provider": self.name},
            ) from exc

        text = (text or "").strip()
        if not text:
            # 没识别到内容不算故障，标记降级让工人重说或手输
            return AsrResult(
                text="", raw_text="", provider=self.name,
                duration_ms=int((time.time() - started) * 1000),
                degraded=True, reason="没有识别到有效语音内容，请再说一次或手动输入",
                fallback="TEXT",
            )
        return AsrResult(
            text=text, raw_text=text, provider=self.name,
            duration_ms=int((time.time() - started) * 1000),
        )

    async def _stream(self, audio: bytes, *, fmt: str, sample_rate: int) -> str:
        import websockets  # 延迟导入：未启用 ASR 的环境无需加载

        url = build_auth_url(self.api_key, self.api_secret)
        encoding = "lame" if str(fmt).lower() in (AUDIO_MP3, "lame") else "raw"
        business = {
            "language": "zh_cn",
            "domain": "iat",
            "accent": "mandarin",
            "dwa": "wpgs",
            "nunum": 1,
            "ptt": 1,
            "eos": 2000,
            "vinfo": 0,
            "vad_eos": 2000,
        }
        common = {"app_id": self.app_id}
        audio_format = f"audio/L16;rate={int(sample_rate)}"

        segments: dict[int, str] = {}
        async with websockets.connect(url, max_size=2 ** 22) as ws:
            first = True
            for chunk in frames(audio):
                data: dict[str, Any] = {
                    "status": 0 if first else 1,
                    "format": audio_format,
                    "encoding": encoding,
                    "audio": base64.b64encode(chunk).decode("utf-8"),
                }
                message: dict[str, Any] = {"data": data}
                if first:
                    message = {"common": common, "business": business, "data": data}
                    first = False
                await ws.send(json.dumps(message))
                # 先收一帧（服务端可能提前返回错误码），再继续发
                await self._drain(ws, segments, wait=FRAME_INTERVAL)
            await ws.send(json.dumps({"data": {"status": 2}}))
            await self._drain(ws, segments, wait=None)
        return "".join(segments[key] for key in sorted(segments))

    async def _drain(self, ws, segments: dict[int, str], *, wait: float | None) -> None:
        """收一帧结果。``wait`` 为 None 时一直收到 ``status=2``。"""
        while True:
            try:
                if wait is None:
                    raw = await ws.recv()
                else:
                    raw = await asyncio.wait_for(ws.recv(), timeout=max(wait, 0.005))
            except asyncio.TimeoutError:
                return
            except Exception:  # noqa: BLE001 - 连接关闭即结束
                return
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", "ignore")
            try:
                payload = json.loads(raw)
            except ValueError:
                continue
            code = int(payload.get("code") or 0)
            if code != 0:
                raise AppError(
                    map_code(code),
                    f"语音识别失败：{payload.get('message') or '未知错误'}",
                    detail={"provider": self.name, "asrCode": code},
                )
            data = payload.get("data") or {}
            result = data.get("result")
            if result:
                join_segments(segments, result)
            if int(data.get("status") or 0) == 2:
                return


__all__ = ["XfyunIatProvider", "build_auth_url", "frames", "join_segments", "map_code"]
