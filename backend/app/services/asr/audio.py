"""音频准备工作：格式识别与转码。

浏览器 ``MediaRecorder`` 出来的是 ``webm/opus``（Chrome）或 ``ogg/opus``（Firefox），
讯飞流式听写只吃 ``raw``(PCM) / ``speex`` / ``lame``(MP3)。因此上传接口需要：

1. 先按魔数（不信任 Content-Type）判断真实格式；
2. 能 ``ffmpeg`` 就转 16k / 16bit / 单声道 PCM —— 这是识别率最高的一路；
3. 没有 ``ffmpeg``（很多精简镜像都没有）时，``mp3`` 直传（讯飞支持 ``lame``），
   其余格式放弃转码并回落到**文本录入**，绝不因为缺依赖就把报工卡死。
"""

from __future__ import annotations

import asyncio
import shutil
from typing import Final

#: 归一化格式标识
FMT_PCM: Final = "pcm"
FMT_MP3: Final = "mp3"
FMT_WAV: Final = "wav"
FMT_WEBM: Final = "webm"
FMT_OGG: Final = "ogg"
FMT_AMR: Final = "amr"
FMT_UNKNOWN: Final = "unknown"

#: 可直接喂给讯飞编码的格式
DIRECT = {FMT_PCM: "raw", FMT_MP3: "lame", FMT_WAV: "raw"}

#: ffmpeg 可执行文件探测结果缓存（``None`` = 还没探测过）
_FFMPEG: str | None = None
_FFMPEG_PROBED = False


def ffmpeg_path() -> str | None:
    """返回 ffmpeg 路径，未安装返回 ``None``（结果缓存，探测只做一次）。"""
    global _FFMPEG, _FFMPEG_PROBED
    if not _FFMPEG_PROBED:
        _FFMPEG = shutil.which("ffmpeg")
        _FFMPEG_PROBED = True
    return _FFMPEG


def reset_ffmpeg_cache() -> None:
    """测试用：清掉探测缓存。"""
    global _FFMPEG, _FFMPEG_PROBED
    _FFMPEG = None
    _FFMPEG_PROBED = False


def detect_format(data: bytes, *, filename: str = "", content_type: str = "") -> str:
    """按魔数识别音频格式；识别不出时再退回扩展名 / Content-Type。"""
    head = data[:16]
    if head[:4] == b"\x1aE\xdf\xa3":
        return FMT_WEBM
    if head[:4] == b"OggS":
        return FMT_OGG
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return FMT_WAV
    if head[:3] == b"ID3":
        return FMT_MP3
    if head[:4] == b"#!AMR":
        return FMT_AMR
    if head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"):
        return FMT_MP3

    name = (filename or "").lower()
    for ext, fmt in ((".webm", FMT_WEBM), (".ogg", FMT_OGG), (".wav", FMT_WAV),
                     (".mp3", FMT_MP3), (".amr", FMT_AMR), (".pcm", FMT_PCM)):
        if name.endswith(ext):
            return fmt
    ctype = (content_type or "").lower()
    if "webm" in ctype:
        return FMT_WEBM
    if "ogg" in ctype:
        return FMT_OGG
    if "wav" in ctype:
        return FMT_WAV
    if "mpeg" in ctype or "mp3" in ctype:
        return FMT_MP3
    # 讯飞 raw 上传可能没有任何容器头，交给调用方按 pcm 处理
    return FMT_PCM if data else FMT_UNKNOWN


def strip_wav_header(data: bytes) -> bytes:
    """去掉 WAV 头，取出裸 PCM（找不到 ``data`` 块时原样返回）。"""
    if len(data) < 44 or data[:4] != b"RIFF":
        return data
    index = data.find(b"data", 12, 64)
    if index < 0:
        return data
    return data[index + 8:]


async def transcode_to_pcm(
    data: bytes, *, fmt: str, sample_rate: int = 16000, timeout: float = 10.0
) -> bytes | None:
    """转成 16k / 16bit / 单声道裸 PCM；无法转码时返回 ``None``。"""
    if fmt == FMT_PCM:
        return data
    if fmt == FMT_WAV:
        return strip_wav_header(data)
    binary = ffmpeg_path()
    if not binary:
        return None
    proc = await asyncio.create_subprocess_exec(
        binary, "-hide_banner", "-loglevel", "error",
        "-i", "pipe:0",
        "-f", "s16le", "-acodec", "pcm_s16le",
        "-ac", "1", "-ar", str(int(sample_rate)),
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, _err = await asyncio.wait_for(proc.communicate(data), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    if proc.returncode != 0 or not out:
        return None
    return out


async def prepare(
    data: bytes, *, fmt: str, sample_rate: int = 16000
) -> tuple[bytes, str]:
    """返回 ``(可直接送给 ASR 的字节, 编码标识)``。

    编码标识取值见 ``DIRECT``：``raw`` / ``lame``；两者都不行时返回 ``("", "")``，
    调用方据此降级为文本录入。
    """
    if not data:
        return b"", ""
    encoding = DIRECT.get(fmt)
    if encoding == "raw":
        pcm = await transcode_to_pcm(data, fmt=fmt, sample_rate=sample_rate)
        return (pcm or b""), ("raw" if pcm else "")
    if encoding == "lame":
        return data, "lame"
    pcm = await transcode_to_pcm(data, fmt=fmt, sample_rate=sample_rate)
    if pcm:
        return pcm, "raw"
    return b"", ""


__all__ = [
    "DIRECT",
    "FMT_AMR",
    "FMT_MP3",
    "FMT_OGG",
    "FMT_PCM",
    "FMT_UNKNOWN",
    "FMT_WAV",
    "FMT_WEBM",
    "detect_format",
    "ffmpeg_path",
    "prepare",
    "reset_ffmpeg_cache",
    "strip_wav_header",
    "transcode_to_pcm",
]
