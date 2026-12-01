"""科大讯飞「实时语音转写（RTASR）」WebAPI 提供方。

与 :mod:`app.services.asr.xfyun`（语音听写 IAT）的区别要先说清楚，因为两者凭据不同：

============  =================================  ==============================
              IAT 语音听写                        RTASR 实时语音转写
============  =================================  ==============================
凭据          appId + apiKey + **apiSecret**      appId + **apiKey**
端点          ``wss://iat-api.xfyun.cn/v2/iat``   ``wss://rtasr.xfyun.cn/v1/ws``
签名          HMAC-SHA256(authorization 头)       signa = b64(hmac_sha1(apiKey,
                                                  md5(appId + ts)))
入音          帧内 base64，支持 raw/lame/speex     **只收 16k/16bit/单声道裸 PCM**
出文          逐帧 JSON，wpgs 动态修正拼接        按句推送「当前句全文」的累计结果
============  =================================  ==============================

协议细节（官方文档 https://www.xfyun.cn/doc/asr/rtasr/API.html，并按真实返回校准）：

1. 握手 URL：``?appid=&ts=&signa=``，``ts`` 为秒级时间戳，``signa`` 需 URL 编码；
2. 音频按 **1280 字节 / 40ms** 推流（16k×16bit×单声道 = 40ms 正好 1280B），
   说完发 ``{"end": true}`` 结束会话，单会话上限 60s；
3. 服务端回 ``{"action":"started"}`` → ``{"action":"result","code":"0","data":"<json 字符串>"}``，
   出错回 ``{"action":"error","code":"10105",...}``；
4. ``data`` 里 ``cn.st.rt[].ws[].cw[].w`` 是字词，``cn.st.type`` = ``0`` 中间结果 /
   ``1`` 最终结果，``cn.st.bg/ed`` 是该句的起止毫秒；文档说 ``ls=true`` 表示本会话
   最后一条，**但真实服务并不一定下发**（实测多数会话根本看不到 ``ls`` 字段，而是
   空闲几秒后直接关连接），所以收工条件是「静默 :data:`END_IDLE_SECONDS` 无新结果」
   而不是 ``ls=true``。

**最容易踩的坑**：同一条结果的文本是「当前这句到目前为止的全文」而不是增量，
naive 拼接会把 ``语音听写`` 重复成 ``语音语音听写语音听写可以…``。真实抓包里
``bg`` 在同一句内只在句首附近抖动，跨句会跳到新的时间点，因此合并策略是：

* ``bg`` 与当前句起点相差 ≥ :data:`NEW_SENTENCE_MS` → 换句：提交上一句，新句重新累计；
* 否则同句内以**最新一条**为准（天然支持动态修正，无需 diff）；
* 只有标点（如 ``。``）的结果：先把当前句提交，再把标点补到句尾。

错误码：鉴权/未开通（10105、11203）→ ``FEATURE_DISABLED``；流控（11200~11202）→
``RATE_LIMITED``；参数/音频不合法 → ``VALIDATION``；其余 → ``EXTERNAL_ERROR``。
本模块**不吞异常**，统一由 ``VoiceService.transcribe()`` 转成 ``degraded`` 结果。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import time
from typing import Any, Mapping
from urllib.parse import quote

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode

from .base import AsrResult
from .xfyun import FRAME_BYTES, FRAME_INTERVAL, frames

HOST = "rtasr.xfyun.cn"
PATH = "/v1/ws"
WS_URL = f"wss://{HOST}{PATH}"

#: 同一句内 ``bg`` 只在句首附近抖动（实测 <0.5s）；相差超过该值即视为换句
NEW_SENTENCE_MS = 1500

#: 发完 ``{"end": true}`` 后「静默多少秒算说完了」。真实服务不一定回 ``ls=true``
#: （实测 5.4s 音频：最后一条结果在 end 后 44ms 到达，之后空闲 6.6s 才关连接），
#: 所以用静默判定收工，否则只能干等到超时。
END_IDLE_SECONDS = 0.8

#: 可跟在词后的软标点（下一句开头出现时应并到上一句尾）
SOFT_PUNCT = "，,、；;：:"
#: 句末标点
HARD_PUNCT = "。.！!？?…"

#: 讯飞 RTASR 错误码 → 平台错误码
ERROR_MAP = {
    # appId 未授权 / 未开通该服务
    10105: ErrorCode.FEATURE_DISABLED,
    11203: ErrorCode.FEATURE_DISABLED,
    # 调用量超限 / 并发超限 / QPS 超限
    11200: ErrorCode.RATE_LIMITED,
    11201: ErrorCode.RATE_LIMITED,
    11202: ErrorCode.RATE_LIMITED,
    # 参数错误 / 音频格式错 / 空音频 / 超过 60s / 会话状态错 / signa 校验失败
    10106: ErrorCode.VALIDATION,
    10160: ErrorCode.VALIDATION,
    10161: ErrorCode.VALIDATION,
    10163: ErrorCode.VALIDATION,
    10165: ErrorCode.VALIDATION,
    10114: ErrorCode.VALIDATION,
    10139: ErrorCode.VALIDATION,
    # 会话超时 / 服务端忙
    10107: ErrorCode.EXTERNAL_ERROR,
    10109: ErrorCode.EXTERNAL_ERROR,
}


def map_code(code: Any) -> ErrorCode:
    """讯飞错误码 → 平台错误码（未知码按外部服务错误处理）。"""
    try:
        value = int(str(code).strip() or 0)
    except (TypeError, ValueError):
        return ErrorCode.EXTERNAL_ERROR
    return ERROR_MAP.get(value, ErrorCode.EXTERNAL_ERROR)


# ====================================================================== 签名
def build_signa(app_id: str, api_key: str, ts: str | int) -> str:
    """``signa = base64(hmac_sha1(api_key, md5_hex(app_id + ts)))``。"""
    base = hashlib.md5(f"{app_id}{ts}".encode("utf-8")).hexdigest()
    digest = hmac.new(api_key.encode("utf-8"), base.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("utf-8")


def build_url(
    app_id: str,
    api_key: str,
    *,
    ts: str | int | None = None,
    base_url: str = "",
) -> str:
    """构造带签名的 wss 地址；``ts`` / ``base_url`` 可注入，便于测试与灰度。"""
    stamp = str(int(ts if ts is not None else time.time()))
    signa = build_signa(app_id, api_key, stamp)
    root = (base_url or WS_URL).rstrip()
    sep = "&" if "?" in root else "?"
    return f"{root}{sep}appid={quote(app_id)}&ts={stamp}&signa={quote(signa)}"


# ====================================================================== 结果合并
def new_state() -> dict[str, Any]:
    """一条流的结果状态。"""
    return {
        "committed": "",   # 已定稿的句子
        "current": "",     # 当前句的最新全文
        "bg": 0,           # 当前句起点（毫秒）
        "sid": "",
        "segments": 0,     # 收到几条 result
        "last_type": "",
        "last_ls": False,
    }


def merged_text(state: Mapping[str, Any]) -> str:
    """已定稿 + 当前句 = 完整识别文本。"""
    return f"{state.get('committed') or ''}{state.get('current') or ''}"


def _split_punct(text: str) -> tuple[str, str]:
    """拆出前导标点（引擎会把上一句的句读塞在下一条结果的开头）。"""
    lead = ""
    rest = text
    while rest and rest[0] in SOFT_PUNCT + HARD_PUNCT:
        lead += rest[0]
        rest = rest[1:]
    return lead, rest


def _append_punct(committed: str, punct: str) -> str:
    """把标点并进已定稿文本：软标点被句末标点顶替，重复标点丢弃。"""
    if not punct:
        return committed
    if not committed:
        return punct
    tail = committed[-1]
    if tail in SOFT_PUNCT and punct[0] in HARD_PUNCT:
        return f"{committed[:-1]}{punct}"
    if tail in SOFT_PUNCT + HARD_PUNCT:
        return committed
    return f"{committed}{punct}"


def _payload_data(message: Mapping[str, Any]) -> Mapping[str, Any]:
    """取 ``data`` 字段（服务端给的是 JSON **字符串**，兼容已解析的 dict）。"""
    raw = message.get("data")
    if isinstance(raw, Mapping):
        return raw
    if isinstance(raw, (str, bytes, bytearray)):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, Mapping) else {}
    return {}


def result_text(message: Mapping[str, Any]) -> str:
    """从一条 ``action=result`` 报文里抽出该句全文。"""
    st = ((_payload_data(message).get("cn") or {}).get("st") or {})
    words = [
        cw.get("w") or ""
        for rt in (st.get("rt") or [])
        for ws in (rt.get("ws") or [])
        for cw in (ws.get("cw") or [])
    ]
    return "".join(words).strip()


def merge_result(state: dict[str, Any], message: Mapping[str, Any]) -> dict[str, Any]:
    """把一条 result 并进状态（幂等，可重复调用）。"""
    data = _payload_data(message)
    st = ((data.get("cn") or {}).get("st") or {})
    state["segments"] = int(state.get("segments") or 0) + 1
    state["last_type"] = str(st.get("type") or "")
    state["last_ls"] = bool(data.get("ls"))
    sid = str(message.get("sid") or data.get("sid") or "")
    if sid:
        state["sid"] = sid

    lead, core = _split_punct(result_text(message))
    if not core and not lead:
        return state                      # 静音/纯音乐：引擎推空词，直接忽略
    try:
        bg = int(st.get("bg") or 0)
    except (TypeError, ValueError):
        bg = 0

    if not core:                          # 只有标点：先落句，再补标点
        if state["current"]:
            state["committed"] = f"{state['committed']}{state['current']}"
            state["current"] = ""
        state["committed"] = _append_punct(state["committed"], lead)
        return state

    start = int(state.get("bg") or 0)
    same_sentence = bool(state["current"]) and abs(bg - start) < NEW_SENTENCE_MS
    if same_sentence:                     # 同句：以最新一条为准（天然支持动态修正）
        state["committed"] = _append_punct(state["committed"], lead)
        state["current"] = core
        state["bg"] = min(start, bg) if start else bg
    else:                                 # 换句：提交上一句，新句从 0 累计
        state["committed"] = _append_punct(
            f"{state['committed']}{state['current']}", lead
        )
        state["current"] = core
        state["bg"] = bg
    return state


# ====================================================================== 提供方
class XfyunRtasrProvider:
    """讯飞实时语音转写：边说边出字，说完即得全文。"""

    name = "xfyun_rtasr"
    #: RTASR 只接受 16k/16bit/单声道裸 PCM，调用方需先转码
    requires_pcm = True

    def __init__(
        self,
        *,
        app_id: str = "",
        api_key: str = "",
        timeout: float = 8.0,
        max_seconds: int = 60,
        base_url: str = "",
    ) -> None:
        self.app_id = app_id
        self.api_key = api_key
        #: 尾包等待时间（秒）：推流结束后等最终结果的上限
        self.timeout = float(timeout or 8.0)
        self.max_seconds = int(max_seconds or 60)
        self.base_url = base_url or ""

    @classmethod
    def from_settings(cls) -> "XfyunRtasrProvider":
        cfg = get_settings()
        return cls(
            app_id=cfg.voice_asr_app_id,
            api_key=cfg.voice_asr_api_key,
            timeout=cfg.voice_asr_timeout,
            max_seconds=cfg.voice_asr_max_seconds,
            base_url=getattr(cfg, "voice_asr_rtasr_url", "") or "",
        )

    @property
    def configured(self) -> bool:
        # RTASR 只需要 appId + apiKey，没有 apiSecret
        return bool(self.app_id and self.api_key)

    # ------------------------------------------------------------------ 主流程
    async def transcribe(
        self, audio: bytes, *, fmt: str = "raw", sample_rate: int = 16000
    ) -> AsrResult:
        if not self.configured:
            raise AppError(
                ErrorCode.FEATURE_DISABLED,
                "语音识别服务未配置（缺少讯飞 appId / apiKey）",
                detail={"provider": self.name},
            )
        if not audio:
            raise AppError(ErrorCode.VALIDATION, "音频内容为空")
        if str(fmt or "").lower() not in ("raw", "pcm"):
            raise AppError(
                ErrorCode.VALIDATION,
                "实时语音转写只支持 16k 单声道 PCM 音频",
                detail={"provider": self.name, "fmt": fmt},
            )
        limit = self.max_seconds * int(sample_rate) * 2
        if len(audio) > limit:
            audio = audio[:limit]

        started = time.time()
        seconds = len(audio) / 2 / max(int(sample_rate), 1)
        # 实时推流：总耗时≈音频时长，超时要按「时长 + 尾包等待」给，不能用 8s 一刀切
        budget = seconds + self.timeout + 2.0
        try:
            text, extra = await asyncio.wait_for(self._stream(audio), timeout=budget)
        except asyncio.TimeoutError as exc:
            raise AppError(
                ErrorCode.EXTERNAL_ERROR,
                f"语音识别超时（>{budget:.1f}s）",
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
        elapsed = int((time.time() - started) * 1000)
        if not text:
            return AsrResult(
                text="", raw_text="", provider=self.name, duration_ms=elapsed,
                degraded=True,
                reason="没有识别到有效语音内容，请再说一次或手动输入",
                fallback="TEXT", extra=extra,
            )
        return AsrResult(
            text=text, raw_text=text, provider=self.name, duration_ms=elapsed,
            extra=extra,
        )

    async def _stream(self, audio: bytes) -> tuple[str, dict]:
        """推流并收集结果，返回 ``(文本, 附加信息)``。"""
        import websockets  # 延迟导入：未启用 ASR 的环境无需加载

        url = build_url(self.app_id, self.api_key, base_url=self.base_url)
        state = new_state()
        box: dict[str, Any] = {"error": None, "last_at": 0.0}

        async with websockets.connect(url, max_size=2 ** 23,
                                      ping_interval=None) as ws:
            reader = asyncio.create_task(self._recv_loop(ws, state, box))
            try:
                closed = False
                for chunk in frames(audio, FRAME_BYTES):
                    if box["error"] is not None:
                        raise box["error"]      # 服务端提前报错（如鉴权失败）
                    if reader.done():
                        closed = True           # 服务端已收尾（如 ls=true）
                        break
                    await self._send(ws, chunk, box)
                    await asyncio.sleep(FRAME_INTERVAL)
                if box["error"] is not None:
                    raise box["error"]
                if not closed:
                    await self._send(ws, json.dumps({"end": True}), box)
                    await self._await_tail(reader, box)
                else:
                    await self._await_tail(reader, box, after_end=False)
            finally:
                if not reader.done():
                    reader.cancel()
                    with contextlib.suppress(BaseException):
                        await reader
        if box["error"] is not None:
            raise box["error"]
        extra = {
            "sid": state["sid"],
            "segments": int(state["segments"]),
            "chunks": (len(audio) + FRAME_BYTES - 1) // FRAME_BYTES,
        }
        return merged_text(state), extra

    async def _send(self, ws, payload, box: dict) -> None:
        """发帧；连接已被对端关掉时优先抛服务端给的错误码。"""
        try:
            await ws.send(payload)
        except Exception as exc:  # noqa: BLE001 - 对端关闭
            if box["error"] is not None:
                raise box["error"] from exc
            raise

    async def _await_tail(self, reader: asyncio.Task, box: dict,
                          *, after_end: bool = True) -> None:
        """等尾包：**不依赖 ``ls=true``**，改为「静默即结束」。

        真实抓包（16k/5.4s 音频）时序：发完 ``{"end":true}`` 后 44ms 收到最后
        一条（标点 ``。``），此后服务端 **不会再发 ls=true**，而是在空闲
        ~6.6s 后直接关连接；``wait_for(reader, timeout)`` 会一直挂到超时（实测
        13.4s 预算被吃满 → 整个转写判超时）。

        因此这里改成：只要有新结果就继续等，连续 :data:`END_IDLE_SECONDS` 无新
        结果即认为会话已结束，直接取消收包任务、用已有文本返回（有错误码仍优先
        抛出）；兜底上限仍为 ``self.timeout``。
        """
        anchor = time.monotonic() if after_end else box.get("last_at") or 0.0
        hard_stop = time.monotonic() + self.timeout
        while not reader.done():
            if box["error"] is not None:
                return
            now = time.monotonic()
            quiet_from = max(anchor, box.get("last_at") or 0.0)
            if now - quiet_from >= END_IDLE_SECONDS or now >= hard_stop:
                return
            await asyncio.sleep(0.05)

    async def _recv_loop(self, ws, state: dict, box: dict) -> None:
        """收报文直到会话结束；错误码写进 ``box`` 并退出。"""
        while True:
            try:
                raw = await ws.recv()
            except Exception:  # noqa: BLE001 - 对端关闭即结束
                return
            if not raw:
                return
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8", "ignore")
            box["last_at"] = time.monotonic()
            try:
                message = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(message, Mapping):
                continue
            action = str(message.get("action") or "")
            code = str(message.get("code") or "0").strip() or "0"
            if action == "error" or (action == "result" and code not in ("0", "")):
                box["error"] = AppError(
                    map_code(code),
                    f"语音识别失败：{message.get('desc') or '未知错误'}",
                    detail={"provider": self.name, "asrCode": code},
                )
                return
            if action == "started":
                state["sid"] = str(message.get("sid") or "")
                continue
            if action == "result":
                merge_result(state, message)
                if state["last_ls"]:
                    return


__all__ = [
    "END_IDLE_SECONDS",
    "HARD_PUNCT",
    "NEW_SENTENCE_MS",
    "SOFT_PUNCT",
    "WS_URL",
    "XfyunRtasrProvider",
    "build_signa",
    "build_url",
    "map_code",
    "merge_result",
    "merged_text",
    "new_state",
    "result_text",
]
