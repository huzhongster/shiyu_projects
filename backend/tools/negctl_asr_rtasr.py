"""RTASR 用例的负向对照（mutation test）：注入缺陷 → 用例必须变红 → 还原。

用途：证明 `tests/test_92_asr_rtasr.py` 真正盯住了实现，而不是"永远绿"。
每个变异体只改一处源码，跑完立即用原文回写，最后再整体复跑一遍证明还原干净。

用法：
    python -m tools.negctl_asr_rtasr          # 全量 6 个变异体
    python -m tools.negctl_asr_rtasr -k M3    # 只跑标签含 M3 的变异体

退出码：0 = 全部变异体被抓到且还原后全绿；1 = 有变异体逃逸（用例有洞）或还原失败。
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

BACKEND = pathlib.Path(__file__).resolve().parents[1]
ASR = BACKEND / "app/services/asr/xfyun_rtasr.py"
VOICE = BACKEND / "app/services/voice_service.py"

# 用例编号 → 测试函数名片段（-k 匹配的是函数名，不是文档字符串）
CASES = {
    "C-01": "signa_and_url",
    "C-01b": "build_url_supports",
    "C-02": "result_text_parses",
    "C-03": "merge_single_sentence",
    "C-04": "merge_multiple_sentences",
    "C-05": "merge_ignores_silence",
    "C-06": "error_code_mapping",
    "C-07": "requires_credentials",
    "C-08": "fake_server_returns_text",
    "C-09": "stream_error_raises",
    "C-10": "empty_recognition_degrades",
    "C-11": "transcribe_and_parse",
    "C-12": "degrades_when_channel_unavailable",
    "C-13": "mp3_upload_degrades",
    "C-14": "config_rejects_unknown",
    "C-16": "finishing_does_not_wait",
}

# (标签, 文件, 原始片段, 变异片段, 期望变红的用例)
MUTATIONS = [
    (
        "M1 签名用 sha256（摘要算法错）",
        ASR,
        "hashlib.sha1).digest()",
        "hashlib.sha256).digest()",
        ["C-01"],
    ),
    (
        "M2 累加式拼接（把整句增量直接串起来）",
        ASR,
        'state["current"] = core\n        state["bg"] = min(start, bg) if start else bg',
        'state["current"] = f"{state[\'current\']}{text}"\n'
        '        state["bg"] = min(start, bg) if start else bg',
        ["C-03", "C-04"],
    ),
    (
        "M3 关掉 PCM 独占校验（mp3 直送模型）",
        VOICE,
        'if getattr(provider, "requires_pcm", False) and str(encoding or "") != "raw":',
        'if False and getattr(provider, "requires_pcm", False) and str(encoding or "") != "raw":',
        ["C-13"],
    ),
    (
        "M4 不校验 asrProvider 枚举",
        VOICE,
        "            if name not in asr_layer.SUPPORTED:",
        "            if False:",
        ["C-14"],
    ),
    (
        "M5 错误码全部当外部错误（丢掉 10105 语义）",
        ASR,
        "    return ERROR_MAP.get(value, ErrorCode.EXTERNAL_ERROR)",
        "    return ErrorCode.EXTERNAL_ERROR",
        ["C-06", "C-09", "C-12"],
    ),
    (
        "M6 尾包死等 ls=true（服务端不发就拖到超时）",
        ASR,
        "                    await self._await_tail(reader, box)\n"
        "                else:\n"
        "                    await self._await_tail(reader, box, after_end=False)",
        "                    await asyncio.wait_for(reader, timeout=self.timeout)\n"
        "                else:\n"
        "                    await asyncio.wait_for(reader, timeout=self.timeout)",
        ["C-16"],
    ),
]

# 还原后复跑的子集：覆盖被变异过的全部用例
RECHECK = ("C-01", "C-03", "C-04", "C-06", "C-09", "C-12", "C-13", "C-14", "C-16")


def run(*names: str) -> subprocess.CompletedProcess:
    expr = " or ".join(CASES[n] for n in names)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_92_asr_rtasr.py",
         "-q", "-p", "no:cacheprovider", "-k", expr],
        cwd=str(BACKEND), capture_output=True, text=True, timeout=900,
    )


def last_line(text: str) -> str:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1] if lines else "?"


def main() -> int:
    parser = argparse.ArgumentParser(description="RTASR 负向对照（变异测试）")
    parser.add_argument("-k", dest="only", default="", help="只跑标签含该子串的变异体")
    args = parser.parse_args()

    mutations = [m for m in MUTATIONS if args.only in m[0]] if args.only else MUTATIONS
    if not mutations:
        print(f"没有标签含 {args.only!r} 的变异体")
        return 1

    bad = 0
    for label, path, old, new, expect in mutations:
        original = path.read_text(encoding="utf-8")
        if old not in original:
            print(f"[SKIP] {label}: 定位串未命中（源码已改动？）")
            bad += 1
            continue
        try:
            path.write_text(original.replace(old, new, 1), encoding="utf-8")
            proc = run(*expect)
        finally:
            path.write_text(original, encoding="utf-8")
        caught = proc.returncode != 0          # 注入缺陷后必须失败
        flagged = [n for n in expect if n in proc.stdout]
        print(f"[{'OK  ' if caught else 'LEAK'}] {label} → {last_line(proc.stdout)}"
              f" | 期望变红 {expect} | 输出命中 {flagged}")
        if not caught:
            bad += 1

    # 还原后必须全绿
    proc = run(*RECHECK)
    restored = proc.returncode == 0
    print(f"[{'OK  ' if restored else 'BAD '}] 还原后复跑 → {last_line(proc.stdout)}")
    if not restored:
        print(proc.stdout[-2000:])
    return 0 if bad == 0 and restored else 1


if __name__ == "__main__":
    raise SystemExit(main())
