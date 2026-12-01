"""AI-011 语音识别 · 科大讯飞「实时语音转写（RTASR）」集成验收。

被测对象：``app/services/asr/xfyun_rtasr.py`` + 它在 ``VoiceService.transcribe()``
里的接线（:mod:`app.services.asr` 工厂 / PCM 转码闸门 / 降级策略）。

契约要点（对应用例编号见文件内 ``# C-xx`` 注释）：

1. **签名**：``signa = base64(hmac_sha1(apiKey, md5_hex(appId+ts)))``，与官方 Python
   demo 逐字节一致（钉死黄金向量，改算法立刻红）；
2. **结果合并**：RTASR 每条结果给的是「当前这句到目前为止的全文」，不是增量；
   同一句内以最新一条为准，``bg`` 跳变即为换句，纯标点结果先落句再补标点 ——
   否则文本会重复成「语音语音听写语音听写可以……」；
3. **只吃裸 PCM**：mp3/非 PCM 输入要么由服务层再转码，要么明确降级（``AUDIO_FORMAT``），
   绝不把原始 mp3 直接灌给 RTASR；
4. **失败即降级**：鉴权/未开通/流控/超时都走 ``degraded=true + fallback=TEXT``，
   工人永远有手输入口，接口不会 500；
5. **凭据不外泄**：``AsrResult.extra`` 只放 sid 等无害信息，不含 apiKey。

网络策略：除 :func:`test_live_rtasr_transcribes_real_audio`（``slow`` + ``ASR_LIVE=1``）
外，全部跑在本地假 WebSocket 服务上，**不依赖外网**、**不消耗讯飞额度**。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import time
from typing import Any

import pytest

import tests.factories as f
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.services.asr.audio import ffmpeg_path
from app.services.asr.xfyun_rtasr import (
    END_IDLE_SECONDS,
    FRAME_BYTES,
    NEW_SENTENCE_MS,
    XfyunRtasrProvider,
    build_signa,
    build_url,
    map_code,
    merge_result,
    merged_text,
    new_state,
    result_text,
)
from tests.conftest import api_by_role, make_client, run

pytestmark = pytest.mark.contract

#: 真实抓包里的黄金签名向量（appId/ts 固定 → signa 必须恒定）
GOLDEN_SIGNA = "0xkwvTuQfysmRsPKu4MOILq396s="
GOLDEN_URL = (
    "wss://rtasr.xfyun.cn/v1/ws?appid=5d5bc64d&ts=1700000000"
    "&signa=0xkwvTuQfysmRsPKu4MOILq396s%3D"
)

#: 官方文档示例音频的识别结果（真实联调抓包，见 docs/22 报告 §4）
REAL_PAYLOAD = (
    '{"seg_id":6,"cn":{"st":{"rt":[{"ws":[{"cw":[{"sc":0.0,"w":"语音","wp":"n",'
    '"rl":"0","wb":1,"wc":0.0,"we":80}],"wb":1,"we":80},{"cw":[{"sc":0.0,"w":'
    '"听写","wp":"n","rl":"0","wb":81,"wc":0.0,"we":160}],"wb":81,"we":160},'
    '{"cw":[{"sc":0.0,"w":" 可以","wp":"n","rl":"0","wb":165,"wc":0.0,"we":212}'
    '],"wb":165,"we":212},{"cw":[{"sc":0.0,"w":"将","wp":"n","rl":"0","wb":213,'
    '"wc":0.0,"we":244}],"wb":213,"we":244},{"cw":[{"sc":0.0,"w":"语音","wp":'
    '"n","rl":"0","wb":245,"wc":0.0,"we":292}],"wb":245,"we":292},{"cw":[{"sc":'
    '0.0,"w":"转为","wp":"n","rl":"0","wb":293,"wc":0.0,"we":340}],"wb":293,'
    '"we":340},{"cw":[{"sc":0.0,"w":"文字","wp":"n","rl":"0","wb":341,"wc":0.0,'
    '"we":424}],"wb":341,"we":424}]}],"bg":"370","type":"0","ed":"4820"}},'
    '"ls":false}'
)


# ====================================================================== 工具
def _msg(
    text: str,
    *,
    bg: int,
    ed: int,
    type_: str = "1",
    seg: int = 0,
    ls: bool = False,
    sid: str = "fake-sid",
    as_dict: bool = False,
) -> dict[str, Any]:
    """按真实报文结构造一条 ``action=result``（``bg``/``ed`` 是字符串）。"""
    data = {
        "seg_id": seg,
        "cn": {
            "st": {
                "rt": [{"ws": [{"cw": [{"sc": 0.0, "w": text, "wp": "n", "rl": "0",
                                        "wb": 0, "wc": 0.0, "we": 0}]}]}],
                "bg": str(bg),
                "type": type_,
                "ed": str(ed),
            }
        },
        "ls": ls,
    }
    return {
        "action": "result",
        "code": "0",
        "data": data if as_dict else json.dumps(data, ensure_ascii=False),
        "desc": "success",
        "sid": sid,
    }


def _pcm(frames: int = 6) -> bytes:
    """``frames`` 帧整帧裸 PCM（16k/16bit/单声道）。"""
    return b"\x01\x00" * (FRAME_BYTES // 2) * frames


@contextlib.asynccontextmanager
async def fake_rtasr(
    script: list[dict[str, Any]] | None = None,
    *,
    error: dict[str, Any] | None = None,
    linger: float = 0.0,
):
    """本地假 RTASR：先回 started，第 2 帧回第一条结果，收到 end 后回剩余结果。

    ``linger`` > 0 时模拟真实服务的坏习惯：**不发 ``ls=true``，也不马上关连接**，
    只是默默挂着（用于验证「静默收工」不会被拖到超时）。
    """
    import websockets

    seen: dict[str, Any] = {"frames": [], "end": 0, "path": "", "auth": {}}
    script = list(script or [])

    async def handler(conn):
        with contextlib.suppress(Exception):
            seen["path"] = conn.request.path
        await conn.send(json.dumps({"action": "started", "code": "0", "data": "",
                                    "desc": "success", "sid": "fake-sid"}))
        index = 0
        try:
            async for message in conn:
                if isinstance(message, (bytes, bytearray)):
                    seen["frames"].append(len(message))
                    if error is not None:
                        await conn.send(json.dumps(error, ensure_ascii=False))
                        return
                    if len(seen["frames"]) == 2 and script:
                        await conn.send(json.dumps(script[0], ensure_ascii=False))
                        index = 1
                    continue
                # 文本帧 = {"end": true}
                seen["end"] += 1
                for item in script[index:]:
                    await conn.send(json.dumps(item, ensure_ascii=False))
                if linger:
                    with contextlib.suppress(Exception):
                        await asyncio.sleep(linger)
                return
        finally:
            seen["closed"] = True

    server = await websockets.serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    seen["auth"] = {"port": port}
    try:
        yield f"ws://127.0.0.1:{port}/v1/ws", seen
    finally:
        server.close()
        await server.wait_closed()


@contextlib.contextmanager
def rtasr_endpoint(url: str):
    """临时把全局配置里的 RTASR 端点指向假服务，退出时还原。"""
    settings = get_settings()
    original = settings.voice_asr_rtasr_url
    settings.voice_asr_rtasr_url = url
    try:
        yield settings
    finally:
        settings.voice_asr_rtasr_url = original


@contextlib.contextmanager
def fake_credentials(app_id: str = "fake-appid", api_key: str = "fake-apikey"):
    """注入假凭据：用例不依赖 .env 里的真密钥，CI 无密钥也能跑。"""
    settings = get_settings()
    original = (settings.voice_asr_app_id, settings.voice_asr_api_key)
    settings.voice_asr_app_id, settings.voice_asr_api_key = app_id, api_key
    try:
        yield settings
    finally:
        settings.voice_asr_app_id, settings.voice_asr_api_key = original


# ====================================================================== C-01 签名
def test_signa_and_url_match_official_demo():
    """C-01 签名算法与官方 demo 逐字节一致（黄金向量）。"""

    app_id = "5d5bc64d"
    api_key = "ad5129b80b0ddb97959dc7cad7a5f1d8"
    assert build_signa(app_id, api_key, "1700000000") == GOLDEN_SIGNA
    # ts 参与签名：换时间戳必须换 signa
    assert build_signa(app_id, api_key, "1700000001") != GOLDEN_SIGNA
    # 换 apiKey 必须换 signa
    assert build_signa(app_id, "another-key", "1700000000") != GOLDEN_SIGNA

    url = build_url(app_id, api_key, ts=1700000000)
    assert url == GOLDEN_URL, "URL 必须带 appid/ts/signa 且 signa 做 URL 编码"
    assert "%3D" in url and " " not in url, "base64 的 = 必须编码"


def test_build_url_supports_endpoint_override():
    """C-01b 端点可覆盖（私有化网关 / 联调假服务），不破坏既有 query。"""

    url = build_url("app", "key", ts=1, base_url="ws://127.0.0.1:9000/v1/ws")
    assert url.startswith("ws://127.0.0.1:9000/v1/ws?appid=app&ts=1&signa=")
    with_query = build_url("app", "key", ts=1, base_url="ws://h/v1/ws?x=1")
    assert "?x=1&appid=app&ts=1&signa=" in with_query


# ====================================================================== C-02 结果合并
def test_result_text_parses_real_payload():
    """C-02 真实报文能抽出字词（``data`` 是 JSON 字符串，字词带空格）。"""

    message = {"action": "result", "code": "0", "data": REAL_PAYLOAD}
    assert result_text(message) == "语音听写 可以将语音转为文字"
    # dict 形态也要能吃
    assert result_text({"data": json.loads(REAL_PAYLOAD)}) == "语音听写 可以将语音转为文字"


def test_merge_single_sentence_cumulative_results():
    """C-03 同句累计结果 → 取最新一条，不能重复拼接。"""

    state = new_state()
    for text, ed in (("语音", 890), ("语音听写", 1270), ("语音听写可以", 1970),
                     ("语音听写可以将", 2370), ("语音听写可以将语音转", 3170),
                     ("语音听写可以将语音转为", 3520)):
        merge_result(state, _msg(text, bg=370, ed=ed))
    merge_result(state, _msg("语音听写可以将语音转为文字", bg=370, ed=4820, type_="0"))
    merge_result(state, _msg("。", bg=370, ed=4820, type_="0", ls=True))

    assert merged_text(state) == "语音听写可以将语音转为文字。"
    assert state["last_ls"] is True and state["segments"] == 8


def test_merge_multiple_sentences_with_leading_punctuation():
    """C-04 第二句 ``bg`` 跳变 → 落句；前导「，」归上一句，句末「。」不重复。"""

    state = new_state()
    for text, ed in (("语音", 890), ("语音听写", 1270), ("语音听写可以", 1970),
                     ("语音听写可以将", 2370), ("语音听写可以将语音转", 3170),
                     ("语音听写可以将语音转为文字", 4820)):
        merge_result(state, _msg(text, bg=370, ed=ed, type_="0"))
    # 第二句：bg 从 370 跳到 6800
    for text, ed in (("语音", 7320), ("语音听写", 7700), ("语音听写可以", 8400),
                     ("语音听写可以将", 8800), ("语音听写可以将语音转", 9600),
                     ("语音听写可以将语音转为", 9950)):
        merge_result(state, _msg(text, bg=6800, ed=ed))
    merge_result(state, _msg("，语音听写可以将语音转为文字", bg=6800, ed=11200, type_="0"))
    merge_result(state, _msg("。", bg=6800, ed=11200, type_="0", ls=True))

    assert merged_text(state) == (
        "语音听写可以将语音转为文字，语音听写可以将语音转为文字。"
    )
    assert NEW_SENTENCE_MS == 1500


def test_merge_ignores_silence_and_duplicates():
    """C-05 静音（空词）与重复结果都不改变文本。"""

    state = new_state()
    merge_result(state, _msg("", bg=0, ed=0))
    assert merged_text(state) == ""
    merge_result(state, _msg("三号工序完成三十件", bg=100, ed=900))
    once = merged_text(state)
    merge_result(state, _msg("三号工序完成三十件", bg=100, ed=900))       # 同句重复
    merge_result(state, _msg("", bg=0, ed=0))                            # 静音
    assert merged_text(state) == once == "三号工序完成三十件"
    # 句末标点重复出现时不能叠成「。。」
    merge_result(state, _msg("。", bg=100, ed=900))
    merge_result(state, _msg("。", bg=100, ed=900))
    assert merged_text(state) == "三号工序完成三十件。"


# ====================================================================== C-06 错误码
def test_error_code_mapping():
    """C-06 讯飞错误码 → 平台错误码（决定是否降级、给什么提示）。"""

    assert map_code("10105") == ErrorCode.FEATURE_DISABLED     # appId 未开通
    assert map_code(11203) == ErrorCode.FEATURE_DISABLED       # 未授权
    assert map_code("11200") == ErrorCode.RATE_LIMITED         # 调用量超限
    assert map_code(11202) == ErrorCode.RATE_LIMITED           # QPS 超限
    assert map_code("10163") == ErrorCode.VALIDATION            # 参数错
    assert map_code(10165) == ErrorCode.VALIDATION              # 超 60s
    assert map_code("99999") == ErrorCode.EXTERNAL_ERROR         # 未知码
    assert map_code("abc") == ErrorCode.EXTERNAL_ERROR


# ====================================================================== C-07 前置校验
def test_provider_requires_credentials_and_pcm():
    """C-07 未配置凭据 / 非 PCM 输入都必须明确拒绝（而不是偷偷发出去）。"""

    async def _case():
        bare = XfyunRtasrProvider()
        assert bare.configured is False
        with pytest.raises(AppError) as err:
            await bare.transcribe(_pcm(1), fmt="raw")
        assert err.value.code == ErrorCode.FEATURE_DISABLED

        ready = XfyunRtasrProvider(app_id="a", api_key="b")
        assert ready.configured is True, "RTASR 只要 appId + apiKey，不需要 apiSecret"
        with pytest.raises(AppError) as err2:
            await ready.transcribe(b"ID3\x03\x00\x00", fmt="lame")
        assert err2.value.code == ErrorCode.VALIDATION
        with pytest.raises(AppError) as err3:
            await ready.transcribe(b"", fmt="raw")
        assert err3.value.code == ErrorCode.VALIDATION

    run(_case())


# ====================================================================== C-08 假服务端
def test_stream_against_fake_server_returns_text():
    """C-08 真实推流协议：帧 ≤1280B、40ms 节奏、end 标记、sid 回收。"""

    script = [
        _msg("三号工序完成", bg=370, ed=1200, type_="0"),
        _msg("三号工序完成三十件", bg=370, ed=2400, type_="1", ls=True),
    ]

    async def _case():
        async with fake_rtasr(script) as (url, seen):
            provider = XfyunRtasrProvider(app_id="a", api_key="k",
                                          base_url=url, timeout=5.0)
            result = await provider.transcribe(_pcm(6), fmt="raw")
            await asyncio.sleep(0)          # 让假服务端收尾
            assert seen["end"] == 1, "必须发 {\"end\": true} 结束会话"
            assert len(seen["frames"]) == 6, f"6 帧音频应发 6 帧，实际 {seen['frames']}"
            assert set(seen["frames"]) == {FRAME_BYTES}, "每帧必须 1280B"
            assert "/v1/ws" in seen["path"]
            assert "signa=" in seen["path"] and "appid=a" in seen["path"]

        assert result.ok and not result.degraded
        assert result.text == "三号工序完成三十件"
        assert result.provider == "xfyun_rtasr"
        assert result.extra["sid"] == "fake-sid"
        assert result.extra["segments"] == 2
        assert result.extra["chunks"] == 6
        assert set(result.extra) == {"sid", "segments", "chunks"}, "附加信息不得含凭据"

    run(_case())


def test_stream_error_raises_app_error():
    """C-09 服务端 error 帧 → AppError（未开通 → FEATURE_DISABLED，不可重试）。"""

    async def _case():
        async with fake_rtasr(error={"action": "error", "code": "10105",
                                     "desc": "illegal access|no license",
                                     "sid": "fake-sid"}) as (url, _seen):
            provider = XfyunRtasrProvider(app_id="a", api_key="k",
                                          base_url=url, timeout=5.0)
            with pytest.raises(AppError) as err:
                await provider.transcribe(_pcm(6), fmt="raw")
        assert err.value.code == ErrorCode.FEATURE_DISABLED
        assert "no license" in err.value.message
        assert err.value.detail["asrCode"] == "10105"
        assert set(err.value.detail) == {"provider", "asrCode"}, "错误细节不得含凭据"

    run(_case())


def test_empty_recognition_degrades_without_error():
    """C-10 纯音乐/静音：不是故障，返回 degraded 让工人再说一次或手输。"""

    async def _case():
        async with fake_rtasr([_msg("", bg=0, ed=0, ls=True)]) as (url, _seen):
            provider = XfyunRtasrProvider(app_id="a", api_key="k",
                                          base_url=url, timeout=5.0)
            result = await provider.transcribe(_pcm(6), fmt="raw")
        assert result.degraded is True
        assert result.fallback == "TEXT"
        assert "没有识别到有效语音内容" in result.reason
        assert result.text == ""

    run(_case())


# ====================================================================== C-11 接口层
def test_voice_transcribe_and_parse_with_rtasr():
    """C-11 端到端：上传 WAV → RTASR 转写 → 解析成报工四槽位。

    同时验证：通道由**租户配置**选择（不改环境变量、不重启），以及用完能关回去。
    """

    script = [
        _msg("三号工序完成", bg=370, ed=900, type_="0"),
        _msg("三号工序完成三十件不良两件", bg=370, ed=2400, type_="1", ls=True),
    ]

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")      # voice:config 只给管理员
            original = (await api.ok("GET", "/api/v1/voice/config"))["asrProvider"]
            try:
                async with fake_rtasr(script) as (url, seen):
                    with rtasr_endpoint(url), fake_credentials():
                        await api.ok("PUT", "/api/v1/voice/config",
                                     json={"asrProvider": "xfyun_rtasr"})
                        meta = await api.ok("GET", "/api/v1/voice/meta")
                        assert meta["asrProvider"] == "xfyun_rtasr"
                        assert meta["asrConfigured"] is True

                        wav = b"RIFF" + (36 + len(_pcm(6))).to_bytes(4, "little") \
                            + b"WAVEfmt " + (16).to_bytes(4, "little") \
                            + b"\x01\x00\x01\x00" + (16000).to_bytes(4, "little") \
                            + (32000).to_bytes(4, "little") + b"\x02\x00\x10\x00" \
                            + b"data" + len(_pcm(6)).to_bytes(4, "little") + _pcm(6)
                        result = await api.ok(
                            "POST", "/api/v1/voice/transcribe",
                            files={"file": ("voice.wav", wav, "audio/wav")},
                            data={"mode": "REPORT"},
                        )
                    assert seen["end"] == 1, "假服务端必须收到结束标记"

                assert result["degraded"] is False, result
                assert result["provider"] == "xfyun_rtasr"
                assert result["fallback"] is None
                assert result["text"] == "三号工序完成三十件不良两件"
                assert result["rawText"] == result["text"]
                assert result["durationMs"] >= 0
                assert result["audioKey"] is None, "默认不留痕音频"

                parsed = await api.ok("POST", "/api/v1/voice/parse", json={
                    "reporterId": f.seed_id("employee"),
                    "text": result["text"],
                })
                assert parsed["slots"]["goodQty"] == 30
                assert parsed["slots"]["defectQty"] == 2
                assert parsed.get("degraded") in (0, False)
            finally:
                # 关闭通道，避免污染同库的其他用例（未配置 = 降级为手输）
                await api.ok("PUT", "/api/v1/voice/config",
                             json={"asrProvider": original or ""})

    run(_case())


def test_transcribe_degrades_when_channel_unavailable():
    """C-12 未开通（10105）→ 接口降级 200，不抛 500；错误码留在 code 里。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            original = (await api.ok("GET", "/api/v1/voice/config"))["asrProvider"]
            try:
                async with fake_rtasr(error={"action": "error", "code": "10105",
                                             "desc": "illegal access",
                                             "sid": "fake-sid"}) as (url, _seen):
                    with rtasr_endpoint(url), fake_credentials():
                        await api.ok("PUT", "/api/v1/voice/config",
                                     json={"asrProvider": "xfyun_rtasr"})
                        result = await api.ok(
                            "POST", "/api/v1/voice/transcribe",
                            files={"file": ("voice.wav", b"RIFF" + b"\x00" * 60,
                                            "audio/wav")},
                            data={"mode": "REPORT"},
                        )
            finally:
                await api.ok("PUT", "/api/v1/voice/config",
                             json={"asrProvider": original or ""})

        assert result["degraded"] is True
        assert result["text"] == ""
        assert result["fallback"] == "TEXT"
        assert result["code"] == str(ErrorCode.FEATURE_DISABLED)
        assert result["reason"]

    run(_case())


def test_mp3_upload_degrades_without_ffmpeg():
    """C-13 只吃 PCM 的通道收到 mp3 且没有 ffmpeg → 明确降级（AUDIO_FORMAT）。"""

    if ffmpeg_path():
        pytest.skip("本机装了 ffmpeg，会真的转码成功，该分支不适用")

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            original = (await api.ok("GET", "/api/v1/voice/config"))["asrProvider"]
            try:
                await api.ok("PUT", "/api/v1/voice/config",
                             json={"asrProvider": "xfyun_rtasr"})
                result = await api.ok(
                    "POST", "/api/v1/voice/transcribe",
                    files={"file": ("voice.mp3", b"ID3\x03\x00\x00\x00" + b"\x00" * 200,
                                    "audio/mpeg")},
                    data={"mode": "REPORT"},
                )
            finally:
                await api.ok("PUT", "/api/v1/voice/config",
                             json={"asrProvider": original or ""})

        assert result["degraded"] is True
        assert result["code"] == "AUDIO_FORMAT"
        assert result["provider"] == "xfyun_rtasr"
        assert "PCM" in result["reason"] and result["fallback"] == "TEXT"

    run(_case())


def test_config_rejects_unknown_provider():
    """C-14 通道名写错必须当场报 40007，而不是静默存下来变成「未配置」。"""

    async def _case():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("PUT", "/api/v1/voice/config",
                           json={"asrProvider": "bogus_asr"},
                           code=ErrorCode.ENUM_INVALID)
            meta = await api.ok("GET", "/api/v1/voice/meta")
            values = [item["value"] for item in meta["asrProviders"]]
            assert "xfyun_rtasr" in values and "xfyun" in values
            labels = {item["value"]: item["label"] for item in meta["asrProviders"]}
            assert "实时语音转写" in labels["xfyun_rtasr"]
            # 别名归一化：前端写 rtasr 也认
            saved = await api.ok("PUT", "/api/v1/voice/config",
                                 json={"asrProvider": "rtasr"})
            assert saved["asrProvider"] == "xfyun_rtasr"
            await api.ok("PUT", "/api/v1/voice/config", json={"asrProvider": ""})

    run(_case())


# ====================================================================== C-15 真实联调
@pytest.mark.slow
def test_live_rtasr_transcribes_real_audio():
    """C-15 真实联调（默认跳过）：需要 ``ASR_LIVE=1`` + ``ASR_LIVE_AUDIO=<16k PCM>``。"""

    audio_path = os.getenv("ASR_LIVE_AUDIO", "")
    if os.getenv("ASR_LIVE") != "1" or not audio_path:
        pytest.skip("未开启真实联调（ASR_LIVE=1 + ASR_LIVE_AUDIO）")
    path = pathlib.Path(audio_path)
    if not path.exists():
        pytest.skip(f"联调音频不存在：{path}")

    async def _case():
        provider = XfyunRtasrProvider.from_settings()
        assert provider.configured, "先在 .env 配置 APP_VOICE_ASR_APP_ID / API_KEY"
        return await provider.transcribe(path.read_bytes(), fmt="raw")

    result = run(_case())
    assert result.ok, result.reason
    assert result.provider == "xfyun_rtasr"
    assert result.extra["sid"].startswith("rta")
    print(f"\n[live] 识别结果：{result.text}（{result.duration_ms}ms）")


# ====================================================================== C-16 收尾不自锁
def test_finishing_does_not_wait_for_ls_flag():
    """C-16 服务端不发 ``ls=true`` 且保持连接 → 靠静默收工，不能干等到超时。

    真实抓包（16k / 5.4s 官方示例音频）：最后一条结果在 ``{"end":true}`` 之后
    44ms 到达，此后服务端**再没有下发 ls 字段**，而是空闲 6.6s 才关连接。旧实现
    用 ``wait_for(reader, timeout=8)`` 死等 ``ls=true``，于是整次转写被 13.4s 的
    预算判成超时（线上表现为「明明听见了却说超时」）。
    """

    script = [
        _msg("三号工序完成三十件", bg=370, ed=1400, type_="1"),
        _msg("三号工序完成三十件", bg=370, ed=1580, type_="0"),
        _msg("。", bg=370, ed=1580, type_="0"),
    ]

    async def _case():
        async with fake_rtasr(script, linger=3.0) as (url, seen):
            with rtasr_endpoint(url), fake_credentials():
                provider = XfyunRtasrProvider.from_settings()
                started = time.monotonic()
                result = await provider.transcribe(_pcm(6), fmt="raw")
                return result, time.monotonic() - started, seen

    result, cost, seen = run(_case())
    assert result.ok and not result.degraded, result.reason
    assert result.text == "三号工序完成三十件。"
    assert seen["end"] == 1
    assert cost < 2.5, (
        f"必须在静默 {END_IDLE_SECONDS}s 后收工，实测 {cost:.1f}s"
        "（旧实现会等到 self.timeout 才失败）"
    )
