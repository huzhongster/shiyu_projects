"""验证 /chat 的 SSE 帧是否逐帧到达（带 gzip 协商）。

用法：
    /root/anaconda3/envs/shiyu/bin/python tools/probe_sse_stream.py [url] [问题]

输出每帧的「到达时刻 / 类型 / 文本长度」，最后给出首帧到末帧的时间跨度。
旧代码（原生 GZipMiddleware）下所有帧会在最后一刻同时到达，跨度 ≈ 0。
"""

from __future__ import annotations

import json
import sys
import time
import uuid

import httpx


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099/chat"
    question = sys.argv[2] if len(sys.argv) > 2 else "用三句话介绍你能做什么"
    payload = {"message": question, "thread_id": f"probe-{uuid.uuid4().hex[:8]}"}
    headers = {
        "Accept": "text/event-stream",
        "Accept-Encoding": "gzip, deflate",   # 关键：协商压缩，旧代码正是因此被缓冲
    }

    t0 = time.perf_counter()
    rows: list[tuple[float, str, int]] = []
    with httpx.stream("POST", url, json=payload, headers=headers, timeout=180.0) as resp:
        print(f"HTTP {resp.status_code} | content-type={resp.headers.get('content-type')} "
              f"| content-encoding={resp.headers.get('content-encoding')}")
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            at = time.perf_counter() - t0
            raw = line[5:].strip()
            try:
                frame = json.loads(raw)
            except ValueError:
                continue
            kind = frame.get("type", "?")
            size = len(frame.get("text") or frame.get("answer") or "")
            rows.append((at, kind, size))
            print(f"{at:7.2f}s {kind:<16} {size:>5} 字  reset={bool(frame.get('reset'))}")
            if kind == "done":
                break

    if rows:
        first, last = rows[0][0], rows[-1][0]
        tokens = [row for row in rows if row[1] == "token"]
        print(f"\n帧数 {len(rows)} | token 帧 {len(tokens)} | "
              f"首帧 {first:.2f}s → 末帧 {last:.2f}s，跨度 {last - first:.2f}s")
        if len(tokens) > 1:
            span = tokens[-1][0] - tokens[0][0]
            print(f"token 首帧 {tokens[0][0]:.2f}s → 末帧 {tokens[-1][0]:.2f}s，跨度 {span:.2f}s")
            if span < 0.5:
                print("!! token 帧几乎同时到达：流式仍被缓冲")
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
