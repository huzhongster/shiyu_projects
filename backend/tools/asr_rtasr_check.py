"""语音识别（科大讯飞 RTASR）通道开关与真实联调自检。

为什么需要这个脚本
------------------
仓库里的 ``voice_config.asr_provider`` 是**按租户**存的（AI-011 多租户隔离），
而 ``.env`` 只放凭据（appid / apiKey），故意不写 ``APP_VOICE_ASR_PROVIDER``：
否则所有单元测试都会去连真实云服务，CI 会变慢且不稳定。于是把一个环境切到
「讯飞实时转写」需要一个显式的动作 —— 就是这个脚本。

三个能力
--------
* ``--show``     看当前租户的语音通道、凭据是否齐备（不打印密钥本体）；
* ``--enable``   把当前租户切到 ``xfyun_rtasr``；``--disable`` 切回未配置；
* ``--live``     拿一个 16k/16bit/单声道 PCM 文件直接跑一遍真实转写并打印结果
                 （等价于 ``POST /api/v1/voice/transcribe`` 走的同一条链路，
                 只是不经过 HTTP，便于现场排障）。

用法::

    python -m tools.asr_rtasr_check --show
    python -m tools.asr_rtasr_check --enable
    python -m tools.asr_rtasr_check --disable
    python -m tools.asr_rtasr_check --live var/iat_pcm_16k.pcm
    python -m tools.asr_rtasr_check --tenant F001 --enable

注意
----
* ``--live`` 会**真实联网并计入讯飞调用量**，一次约 1 次会话（音频时长等长）。
* 本脚本不改 ``.env``、不打印、不落盘任何密钥；``--show`` 只输出「是否配置」。
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys
import time

from sqlalchemy import select

from app.core.config import get_settings
from app.infra.db import session_scope
from app.models.tenant import Tenant
from app.models.voice import VoiceConfig
from app.services.asr import PROVIDER_LABELS, SUPPORTED, resolve_name
from app.services.asr.xfyun_rtasr import XfyunRtasrProvider

CHANNEL = "xfyun_rtasr"


async def _tenant_id(session, code: str) -> int:
    tenant = (await session.execute(
        select(Tenant).where(Tenant.code == code)
    )).scalars().first()
    if tenant is None:
        raise SystemExit(f"租户不存在：{code}（演示环境为 F001）")
    return int(tenant.id)


async def _row(session, tid: int) -> VoiceConfig | None:
    return (await session.execute(
        select(VoiceConfig).where(VoiceConfig.tenant_id == tid)
    )).scalars().first()


async def show(code: str) -> int:
    settings = get_settings()
    async with session_scope() as session:
        tid = await _tenant_id(session, code)
        row = await _row(session, tid)
    configured = bool(settings.voice_asr_app_id and settings.voice_asr_api_key)
    current = (row.asr_provider or "") if row is not None else (
        settings.voice_asr_provider or "")
    resolved = resolve_name({"asrProvider": current})   # 落库值可能是大写的 MOCK
    print(f"租户            : {code}（id={tid}）")
    print(f"语音配置行      : {'已存在' if row is not None else '未创建（用 .env 默认值）'}")
    print(f"当前通道        : {current or '(未配置，转写会降级为手输)'}"
          f"　→ 生效 {resolved or '(空，降级)'}")
    print(f"通道中文名      : {PROVIDER_LABELS.get(resolved, '-')}")
    print(f"可用通道        : {', '.join(x or '(未配置)' for x in SUPPORTED)}")
    print(f"凭据 appid      : {'已配置（尾部 ' + settings.voice_asr_app_id[-4:] + '）' if settings.voice_asr_app_id else '未配置'}")
    print(f"凭据 apiKey     : {'已配置（尾部 ' + settings.voice_asr_api_key[-4:] + '）' if settings.voice_asr_api_key else '未配置'}")
    print(f"RTASR 端点      : {settings.voice_asr_rtasr_url or 'wss://rtasr.xfyun.cn/v1/ws（默认）'}")
    print(f"超时/最长时长   : {settings.voice_asr_timeout}s / {settings.voice_asr_max_seconds}s")
    print(f"可直接转写      : {'是' if (configured and resolved == CHANNEL) else '否'}")
    if resolved == CHANNEL and not configured:
        print("  ↑ 通道已选 RTASR，但 .env 缺 APP_VOICE_ASR_APP_ID / APP_VOICE_ASR_API_KEY，"
              "接口会降级（FEATURE_DISABLED）")
    return 0


async def switch(code: str, provider: str) -> int:
    app_id = get_settings().voice_asr_app_id
    async with session_scope() as session:
        tid = await _tenant_id(session, code)
        row = await _row(session, tid)
        if row is None:
            row = VoiceConfig(tenant_id=tid)
            session.add(row)
        row.asr_provider = provider[:32]
        await session.flush()
        await session.commit()          # session_scope 只负责回滚，提交由调用方负责
        print(f"租户 {code}（id={tid}）语音通道 → {provider or '(未配置)'}"
              f"　{PROVIDER_LABELS.get(provider, '')}")
    if provider == CHANNEL and not app_id:
        print("！警告：.env 里没有 APP_VOICE_ASR_APP_ID，转写会降级。"
              "请在 backend/.env 填 APP_VOICE_ASR_APP_ID / APP_VOICE_ASR_API_KEY")
        return 1
    return 0


async def live(path: str, sample_rate: int) -> int:
    settings = get_settings()
    provider = XfyunRtasrProvider.from_settings()
    if not provider.configured:
        print("！.env 缺 APP_VOICE_ASR_APP_ID / APP_VOICE_ASR_API_KEY，无法真实联调")
        return 2
    audio = pathlib.Path(path).read_bytes()
    print(f"音频            : {path}（{len(audio)} 字节，"
          f"{len(audio) / (sample_rate * 2):.2f}s @ {sample_rate}Hz/16bit）")
    print(f"端点            : {settings.voice_asr_rtasr_url or 'wss://rtasr.xfyun.cn/v1/ws'}")
    t0 = time.monotonic()
    result = await provider.transcribe(audio, fmt="raw", sample_rate=sample_rate)
    cost = int((time.monotonic() - t0) * 1000)
    print(f"耗时            : {cost}ms（识别内部 {result.duration_ms}ms）")
    print(f"文本            : {result.text or '(空)'}")
    print(f"是否降级        : {'是：' + (result.reason or '') if result.degraded else '否'}")
    print(f"sid / 分段      : {result.extra.get('sid', '-')} / "
          f"{result.extra.get('segments', '-')}")
    print(f"错误码          : {result.code if result.code is not None else '-'}")
    return 0 if (result.ok and not result.degraded) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="语音识别（RTASR）通道开关与真实联调自检")
    parser.add_argument("--tenant", default="F001", help="租户号，默认 F001")
    parser.add_argument("--show", action="store_true", help="查看当前通道与凭据状态")
    parser.add_argument("--enable", action="store_true", help=f"切到 {CHANNEL}")
    parser.add_argument("--disable", action="store_true", help="切回未配置（降级为手输）")
    parser.add_argument("--live", metavar="PCM", help="用真实 PCM 文件跑一次转写")
    parser.add_argument("--sample-rate", type=int, default=16000, help="PCM 采样率，默认 16000")
    args = parser.parse_args(argv)

    if not any([args.show, args.enable, args.disable, args.live]):
        parser.print_help()
        return 0
    if sum(map(bool, [args.show, args.enable, args.disable])) > 1:
        parser.error("--show / --enable / --disable 只能三选一")

    rc = 0
    if args.show:
        rc = max(rc, asyncio.run(show(args.tenant)))
    if args.enable:
        rc = max(rc, asyncio.run(switch(args.tenant, CHANNEL)))
    if args.disable:
        rc = max(rc, asyncio.run(switch(args.tenant, "")))
    if args.live:
        rc = max(rc, asyncio.run(live(args.live, args.sample_rate)))
    return rc


if __name__ == "__main__":
    sys.exit(main())
