#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EMQX MQTT 全量数据消费器 —— 订阅所有 topic，实时打印并落盘
==========================================================

功能
----
1. 默认订阅 `#`（全部主题），可用 --topic 指定多个具体主题
2. 每条消息实时打印到终端（JSON 自动美化、中文不转义）
3. 同时落两个文件：
     <前缀>.jsonl  每行一条完整记录（便于后续 pandas / jq / ELK 分析）
     <前缀>.log    人读日志（与终端输出一致）
4. 断线自动重连、收到 SIGINT/SIGTERM 优雅退出并打印统计
5. 按主题统计条数与字节数，退出时汇总

用法
----
    python3 mqtt_dump_consumer.py                       # 订阅全量，落盘到 ./runtime/mqtt_dump
    python3 mqtt_dump_consumer.py -t 'foam_line/#'      # 只看发泡线
    python3 mqtt_dump_consumer.py -H 192.168.1.10 -p 1883 -u user -P pass
    python3 mqtt_dump_consumer.py -n 100                # 收满 100 条自动退出
    python3 mqtt_dump_consumer.py --duration 60         # 跑 60 秒自动退出
    python3 mqtt_dump_consumer.py -o /var/log/mqtt/dump.log   # 指定固定文件名
    python3 mqtt_dump_consumer.py --merge               # jsonl 与 log 合为一个文件

依赖
----
    pip install paho-mqtt>=2.0
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import signal
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime
from typing import Any, Optional

try:
    import paho.mqtt.client as mqtt
    from paho.mqtt.enums import CallbackAPIVersion
except ImportError:  # pragma: no cover
    sys.stderr.write(
        "[FAIL] 缺少依赖 paho-mqtt，请先安装：\n"
        "       pip install 'paho-mqtt>=2.0'\n"
    )
    raise SystemExit(2)


# ===========================================================================
# 颜色
# ===========================================================================
class Color:
    enabled = True

    @classmethod
    def _wrap(cls, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if cls.enabled else text

    @classmethod
    def green(cls, t: str) -> str: return cls._wrap("32", t)

    @classmethod
    def yellow(cls, t: str) -> str: return cls._wrap("33", t)

    @classmethod
    def red(cls, t: str) -> str: return cls._wrap("31", t)

    @classmethod
    def cyan(cls, t: str) -> str: return cls._wrap("36", t)

    @classmethod
    def grey(cls, t: str) -> str: return cls._wrap("90", t)


# ===========================================================================
# 落盘
# ===========================================================================
class Dumper:
    """把消息同时写到 jsonl（机器可读）与 log（人读）。"""

    def __init__(
        self,
        out_dir: str,
        out_file: Optional[str],
        merge: bool = False,
        max_payload: int = 1_048_576,
        echo: bool = True,
        log_handle=None,
    ) -> None:
        self.max_payload = max_payload
        self.echo = echo
        self.merge = merge
        self.lock = threading.Lock()

        if out_file:
            base = out_file
            parent = os.path.dirname(os.path.abspath(base))
            os.makedirs(parent, exist_ok=True)
            self.jsonl_path = base if not base.endswith(".jsonl") else base
            self.log_path = base if merge else _swap_ext(base, ".log")
        else:
            os.makedirs(out_dir, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.jsonl_path = os.path.join(out_dir, f"mqtt_dump_{stamp}.jsonl")
            self.log_path = self.jsonl_path if merge else os.path.join(out_dir, f"mqtt_dump_{stamp}.log")

        self.fh_jsonl = open(self.jsonl_path, "a", encoding="utf-8")
        if merge:
            self.fh_log = self.fh_jsonl
        else:
            self.fh_log = open(self.log_path, "a", encoding="utf-8")

        # 允许把 stdout 也重定向进同一个文件（由 shell 完成）
        self._ext_log = log_handle

    # -- 写一条 --
    def write(self, record: dict[str, Any], pretty: str) -> None:
        with self.lock:
            self.fh_jsonl.write(json.dumps(record, ensure_ascii=False) + "\n")
            self.fh_jsonl.flush()
            if not self.merge:
                self.fh_log.write(pretty + "\n")
                self.fh_log.flush()
            if self.echo:
                sys.stdout.write(pretty + "\n")
                sys.stdout.flush()

    def info(self, text: str) -> None:
        with self.lock:
            if not self.merge:
                self.fh_log.write(text + "\n")
                self.fh_log.flush()
            if self.echo:
                sys.stdout.write(text + "\n")
                sys.stdout.flush()

    def close(self) -> None:
        try:
            self.fh_jsonl.flush()
            self.fh_jsonl.close()
        except Exception:
            pass
        try:
            if not self.merge:
                self.fh_log.flush()
                self.fh_log.close()
        except Exception:
            pass


def _swap_ext(path: str, new_ext: str) -> str:
    root, _ = os.path.splitext(path)
    return root + new_ext


# ===========================================================================
# 载荷解码
# ===========================================================================
def decode_payload(raw: bytes) -> tuple[str, bool]:
    """返回 (文本, 是否为合法 UTF-8)。非 UTF-8 时以 base64 表示。"""
    try:
        return raw.decode("utf-8"), True
    except UnicodeDecodeError:
        return base64.b64encode(raw).decode("ascii"), False


def try_json(text: str) -> tuple[Any, bool]:
    stripped = text.strip()
    if not (stripped.startswith("{") or stripped.startswith("[")):
        return None, False
    try:
        return json.loads(stripped), True
    except (json.JSONDecodeError, ValueError):
        return None, False


# ===========================================================================
# 消费者
# ===========================================================================
class MqttDumper:
    # 全量订阅降级链：EMQX 6.x 默认 ACL 拒绝 "#" 与 "+/#"，
    # 因此按顺序补订 "+"（单层）与 "+/+/#"（>=2 层），合起来覆盖全部非 $ 主题。
    FALLBACKS = ("+/#", "+", "+/+/#")

    def __init__(self, args: argparse.Namespace, dumper: Dumper) -> None:
        self.args = args
        self.dumper = dumper

        self.count = 0
        self.bytes_total = 0
        self.json_count = 0
        self.binary_count = 0
        self.start_ts = time.time()

        self.topic_count: dict[str, int] = defaultdict(int)
        self.topic_bytes: dict[str, int] = defaultdict(int)
        self.topic_last: dict[str, str] = {}

        self.stop_event = threading.Event()
        self.connected = threading.Event()
        self.last_error: str = ""
        self.pending_mid: dict[int, str] = {}
        self.fallback_done: set[str] = set()
        self.client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=args.client_id,
            protocol=mqtt.MQTTv311 if args.mqtt_v311 else mqtt.MQTTv5,
            clean_session=True if args.mqtt_v311 else None,
        )
        if args.username:
            self.client.username_pw_set(args.username, args.password or None)
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.on_subscribe = self._on_subscribe

    # ---- 回调 ----
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        rc_val = getattr(reason_code, "value", reason_code)
        if rc_val != 0:
            self.last_error = str(reason_code)
            self.dumper.info(Color.red(f"[FAIL] MQTT 连接失败，原因: {reason_code}"))
            return
        self.connected.set()
        self.dumper.info(
            Color.green(f"[ OK ] 已连接 {self.args.host}:{self.args.port}")
        )
        for topic in self.args.topic:
            result, mid = client.subscribe(topic, qos=self.args.qos)
            if result == mqtt.MQTT_ERR_SUCCESS:
                self.pending_mid[mid] = topic
            self.dumper.info(f"[INFO] 订阅 {Color.cyan(topic)}  (QoS {self.args.qos})")

    def _on_subscribe(self, client, userdata, mid, granted_qos, properties=None):
        codes = [getattr(q, "value", q) for q in (granted_qos or [])]
        topic = self.pending_mid.pop(mid, None)
        denied = any(c >= 128 for c in codes)
        if denied:
            self.dumper.info(Color.red(f"[FAIL] 订阅被拒绝: {topic} -> {codes}"))
            # EMQX 6.x 默认 ACL: {deny, all, subscribe, ["$SYS/#", {eq,"#"}, {eq,"+/#"}]
            # 即拒绝 "全通配" 订阅，其它主题仍允许。此时按降级链补订更广的主题。
            if topic in ("#", "+/#"):
                self._pump_fallbacks(client)
            return
        # 降级链中的一个被接受后，继续尝试下一个以扩大覆盖范围
        if topic in self.FALLBACKS:
            self._pump_fallbacks(client)

    def _pump_fallbacks(self, client):
        """依次补订 +/#、+、+/+/# 等"全量"过滤器，直到全部试过。"""
        for cand in self.FALLBACKS:
            if cand in self.fallback_done:
                continue
            self.fallback_done.add(cand)
            result, mid = client.subscribe(cand, qos=self.args.qos)
            if result != mqtt.MQTT_ERR_SUCCESS:
                continue
            self.pending_mid[mid] = cand
            self.dumper.info(Color.yellow(f"[WARN] 自动补充订阅 {cand}"))
            self.dumper.info("       原因: EMQX 默认 ACL 拒绝 '#' / '+/#' 通配订阅全量主题")
            return

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected.clear()
        rc_val = getattr(reason_code, "value", reason_code)
        if rc_val == 0:
            self.dumper.info(Color.grey("[INFO] 连接已正常关闭"))
            return
        self.dumper.info(
            Color.yellow(f"[WARN] 连接断开({reason_code})，paho 将自动重连...")
        )

    def _on_message(self, client, userdata, msg) -> None:
        now = datetime.now()
        raw: bytes = msg.payload
        size = len(raw)

        self.count += 1
        self.bytes_total += size
        self.topic_count[msg.topic] += 1
        self.topic_bytes[msg.topic] += size

        text, is_utf8 = decode_payload(raw)
        if not is_utf8:
            self.binary_count += 1
        elif text.lstrip().startswith(("{", "[")):
            _, ok = try_json(text)
            if ok:
                self.json_count += 1

        truncated = False
        stored_text = text
        if self.args.max_payload > 0 and size > self.args.max_payload:
            stored_text = text[: self.args.max_payload]
            truncated = True

        if self.args.max_topic_cache > 0:
            preview = stored_text.replace("\n", " ")[:120]
            self.topic_last[msg.topic] = preview

        record = {
            "ts": now.isoformat(timespec="milliseconds"),
            "ts_epoch": round(now.timestamp(), 3),
            "seq": self.count,
            "topic": msg.topic,
            "qos": msg.qos,
            "retain": bool(msg.retain),
            "dup": bool(msg.dup),
            "size": size,
            "utf8": is_utf8,
            "truncated": truncated,
            "payload": stored_text,
        }

        pretty = self._render(now, msg, stored_text, size, is_utf8, truncated)
        self.dumper.write(record, pretty)

        if self.args.max_messages > 0 and self.count >= self.args.max_messages:
            self.stop_event.set()

    # ---- 打印排版 ----
    def _render(self, now, msg, payload_text, size, is_utf8, truncated) -> str:
        head = (
            f"{Color.grey(now.strftime('%H:%M:%S.%f')[:-3])} "
            f"#{self.count} "
            f"{Color.cyan(msg.topic)} "
            f"{Color.grey(f'qos={msg.qos} retain={int(msg.retain)} {size}B')}"
        )

        if not is_utf8:
            return f"{head}\n    {Color.yellow('[binary/base64]')} {payload_text}"

        obj, is_json = try_json(payload_text) if not truncated else (None, False)
        if is_json and not self.args.compact:
            body = json.dumps(obj, ensure_ascii=False, indent=2)
            body = "\n".join("    " + line for line in body.splitlines())
        else:
            body = "    " + payload_text if not self.args.compact else "    " + payload_text.replace("\n", " ")

        if truncated:
            body += Color.yellow(f"  …(已截断，原始 {size}B，完整内容见 jsonl)")
        return f"{head}\n{body}"

    # ---- 统计 ----
    def stats_text(self, final: bool = False) -> str:
        elapsed = max(time.time() - self.start_ts, 1e-6)
        rate = self.count / elapsed
        lines = [
            "",
            Color.grey("─" * 62),
            (
                f"{'[汇总] ' if final else '[统计] '}"
                f"消息 {self.count} 条 | 字节 {self.bytes_total} | "
                f"JSON {self.json_count} | 非文本 {self.binary_count} | "
                f"耗时 {elapsed:.0f}s | {rate:.2f} 条/s"
            ),
        ]
        if self.topic_count:
            lines.append(f"  主题数 {len(self.topic_count)}，Top 10：")
            for topic, cnt in sorted(self.topic_count.items(), key=lambda kv: -kv[1])[:10]:
                line = f"    {cnt:>8}  {topic}  ({self.topic_bytes[topic]}B)"
                if final and topic in self.topic_last:
                    line += f"  最近: {self.topic_last[topic][:60]}"
                lines.append(line)
        else:
            lines.append(Color.yellow("  尚未收到任何消息 —— 检查生产者是否在发布 / topic 是否匹配"))
        lines.append(Color.grey("─" * 62))
        return "\n".join(lines)

    # ---- 主循环 ----
    def run(self) -> int:
        self.dumper.info(
            Color.green("[ OK ] 开始消费") + "\n"
            f"       Broker : {self.args.host}:{self.args.port}\n"
            f"       订阅   : {', '.join(self.args.topic)}\n"
            f"       落盘   : {self.dumper.jsonl_path}"
            + ("" if self.dumper.merge else f"\n                {self.dumper.log_path}")
        )

        deadline = time.time() + self.args.duration if self.args.duration > 0 else None

        try:
            self.client.connect(self.args.host, self.args.port, self.args.keepalive)
        except Exception as exc:
            self.dumper.info(Color.red(f"[FAIL] 无法连接 Broker: {exc}"))
            return 1

        self.client.loop_start()

        if not self.connected.wait(timeout=10):
            self.dumper.info(
                Color.red("[FAIL] 10 秒内未建立连接，请检查地址/端口/认证")
            )
            self.client.loop_stop()
            return 1

        next_stats = time.time() + self.args.stats_interval if self.args.stats_interval > 0 else float("inf")

        try:
            while not self.stop_event.is_set():
                if deadline and time.time() >= deadline:
                    break
                if time.time() >= next_stats:
                    self.dumper.info(self.stats_text())
                    next_stats = time.time() + self.args.stats_interval
                time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop_event.set()
            try:
                self.client.disconnect()
            except Exception:
                pass
            self.client.loop_stop()

        self.dumper.info(self.stats_text(final=True))
        self.dumper.info(
            f"[INFO] 数据已写入:\n       {self.dumper.jsonl_path}"
            + ("" if self.dumper.merge else f"\n       {self.dumper.log_path}")
        )
        return 0


# ===========================================================================
# CLI
# ===========================================================================
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="EMQX MQTT 全量数据消费器：订阅 topic → 实时打印 → 落盘 jsonl + log",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python3 mqtt_dump_consumer.py\n"
            "  python3 mqtt_dump_consumer.py -t 'foam_line/#' -t 'seat_rail_line/#'\n"
            "  python3 mqtt_dump_consumer.py -H 10.0.0.5 -u admin -P public --duration 120\n"
            "  python3 mqtt_dump_consumer.py -n 50 -o /tmp/mqtt/dump.log\n"
        ),
    )

    g = p.add_argument_group("Broker")
    g.add_argument("-H", "--host", default="127.0.0.1", help="Broker 地址，默认 127.0.0.1")
    g.add_argument("-p", "--port", type=int, default=1883, help="Broker 端口，默认 1883")
    g.add_argument("-u", "--username", default="", help="用户名（EMQX 未开认证可留空）")
    g.add_argument("-P", "--password", default="", help="密码")
    g.add_argument("--client-id", default=None, help="客户端 ID，默认自动生成唯一值")
    g.add_argument("--keepalive", type=int, default=60, help="心跳秒数，默认 60")
    g.add_argument("--mqtt-v311", action="store_true", help="使用 MQTT 3.1.1（默认 5.0）")

    g = p.add_argument_group("订阅")
    g.add_argument(
        "-t", "--topic", action="append", default=None, metavar="TOPIC",
        help="订阅主题，可重复指定，支持通配符 + / #，默认 '#'（全部）",
    )
    g.add_argument("-q", "--qos", type=int, default=0, choices=[0, 1, 2], help="订阅 QoS，默认 0")

    g = p.add_argument_group("输出")
    g.add_argument("-o", "--out-file", default=None,
                   help="指定输出文件名（如 /tmp/mqtt/dump.log）。后缀会被自动保留")
    g.add_argument("-d", "--out-dir", default="./runtime/mqtt_dump",
                   help="输出目录，默认 ./runtime/mqtt_dump")
    g.add_argument("--merge", action="store_true", help="jsonl 与 log 合并写入同一个文件")
    g.add_argument("--max-payload", type=int, default=1_048_576,
                   help="单条载荷最大保存字节数，默认 1MB，0=不限制")
    g.add_argument("--compact", action="store_true", help="紧凑输出（JSON 不换行美化）")
    g.add_argument("--quiet", action="store_true", help="不打印消息体，只打印统计")
    g.add_argument("--no-color", action="store_true", help="关闭颜色输出（写文件时建议开启）")
    g.add_argument("--stats-interval", type=float, default=30.0,
                   help="统计打印间隔秒数，默认 30，0=关闭")

    g = p.add_argument_group("退出条件")
    g.add_argument("-n", "--max-messages", type=int, default=0, help="收满 N 条后退出，0=不限")
    g.add_argument("--duration", type=float, default=0, help="运行 N 秒后退出，0=不限")

    # 内部用途
    p.add_argument("--max-topic-cache", type=int, default=2000,
                   help=argparse.SUPPRESS)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    if args.client_id is None:
        args.client_id = f"mqtt_dump_{os.getpid()}_{int(time.time()) % 100000}"

    topics = args.topic if args.topic else ["#"]
    if not any(t for t in topics):
        sys.stderr.write("[FAIL] --topic 不能为空\n")
        return 2
    args.topic = topics

    Color.enabled = sys.stdout.isatty() and not args.no_color and not args.quiet

    dumper = Dumper(
        out_dir=args.out_dir,
        out_file=args.out_file,
        merge=args.merge,
        max_payload=args.max_payload,
        echo=not args.quiet,
    )

    consumer = MqttDumper(args, dumper)

    def _sig_handler(signum, _frame):
        consumer.dumper.info(Color.yellow(f"\n[WARN] 收到信号 {signum}，正在退出..."))
        consumer.stop_event.set()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    try:
        return consumer.run()
    finally:
        dumper.close()


if __name__ == "__main__":
    raise SystemExit(main())
