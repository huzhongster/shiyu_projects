#!/usr/bin/env python3
"""MQTT 订阅端 —— 等价于 `mqttx sub -h 127.0.0.1 -p 1883 -t 'YUCE/#' -v`。

每收到一条消息就把「时间 / topic / qos / retain / 字节数」和 payload 打印出来。
payload 依次尝试 UTF-8、GB18030 解码；能解成 JSON 就格式化输出，否则按原文打印，
两种都失败则打印十六进制。

用法::

    python mqtt_project/mqtt_sub.py                                  # 默认 127.0.0.1:1883 + YUCE/#
    python mqtt_project/mqtt_sub.py -t 'YUCE/#' -v
    python mqtt_project/mqtt_sub.py -h 192.168.1.10 -p 1883 -u user -P pass
    python mqtt_project/mqtt_sub.py -t 'YUCE/#' --limit 5 --json      # 收 5 条后退出

依赖：paho-mqtt（2.x 与 1.x 均可）。
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from datetime import datetime

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pragma: no cover - 环境缺依赖时的友好提示
    sys.exit("缺少依赖 paho-mqtt，请先执行：pip install paho-mqtt")

# paho-mqtt 2.x 必须显式声明回调 API 版本；1.6.x 没有这个枚举
PAHO_V2 = hasattr(mqtt, "CallbackAPIVersion")

PAYLOAD_PREVIEW = 2048  # 单条 payload 超长时截断，避免刷屏
ENCODINGS = ("utf-8", "gb18030")  # 国内设备常见两种编码


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def decode_payload(raw: bytes) -> tuple[str, bool]:
    """返回 (可打印文本, 是否成功解码)。"""
    for enc in ENCODINGS:
        try:
            return raw.decode(enc), True
        except UnicodeDecodeError:
            continue
    return raw.hex(" "), False


def render_payload(raw: bytes, pretty_json: bool) -> str:
    """把 payload 渲染成给人看的文本。"""
    text, ok = decode_payload(raw)
    if ok and pretty_json:
        stripped = text.strip()
        if stripped[:1] in "{[":
            try:
                return json.dumps(json.loads(stripped), ensure_ascii=False, indent=2)
            except (ValueError, TypeError):
                pass  # 不是合法 JSON，退回原文
    if len(text) > PAYLOAD_PREVIEW:
        return text[:PAYLOAD_PREVIEW] + f"…（截断，共 {len(text)} 字符）"
    return text


def indent(text: str, prefix: str = "    ") -> str:
    return "\n".join(prefix + line for line in text.splitlines() or [""])


def build_parser() -> argparse.ArgumentParser:
    # add_help=False 是为了让 -h 表示 host（与 mqttx 一致），帮助改用 --help
    p = argparse.ArgumentParser(
        description="订阅 MQTT topic 并打印每条消息（mqttx sub 的 Python 版）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        add_help=False,
    )
    p.add_argument("--help", action="help", help="显示本帮助")
    p.add_argument("-h", "--host", default="127.0.0.1", help="broker 地址")
    p.add_argument("-p", "--port", type=int, default=1883, help="broker 端口")
    p.add_argument("-t", "--topic", action="append", help="topic 过滤器，可重复指定")
    p.add_argument("-q", "--qos", type=int, choices=(0, 1, 2), default=0, help="订阅 QoS")
    p.add_argument("-u", "--username", default="", help="用户名（留空则匿名）")
    p.add_argument("-P", "--password", default="", help="密码")
    p.add_argument("-i", "--client-id", default="", help="clientId，留空自动生成")
    p.add_argument("-k", "--keepalive", type=int, default=60, help="心跳秒数")
    p.add_argument("--retain", choices=("all", "only", "no"), default="all",
                   help="all=全部打印 / only=只打印 retained / no=跳过 retained")
    p.add_argument("-v", "--verbose", action="store_true", help="打印连接、断开、错误等诊断信息")
    p.add_argument("--no-json", dest="pretty_json", action="store_false",
                   help="JSON payload 不格式化，按原文打印")
    p.add_argument("--raw", action="store_true", help="只打印 payload 原文，不带 topic 头")
    p.add_argument("--limit", type=int, default=0, help="收到 N 条后自动退出，0 表示不收限制")
    p.add_argument("--timeout", type=float, default=0.0, help="运行 N 秒后退出，0 表示一直收")
    p.set_defaults(pretty_json=True)
    return p


class Subscriber:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.topics = args.topic or ["YUCE/#"]
        self.count = 0
        self.retained = 0
        self.bytes = 0
        self.started = time.monotonic()
        self.deadline = self.started + args.timeout if args.timeout > 0 else 0.0
        self._stop = False

        client_id = args.client_id or f"py-sub-{int(time.time() * 1000) % 1_000_000}"
        if PAHO_V2:
            self.client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
                protocol=mqtt.MQTTv311,
            )
        else:  # paho-mqtt 1.x
            self.client = mqtt.Client(client_id=client_id, protocol=mqtt.MQTTv311)

        if args.username:
            self.client.username_pw_set(args.username, args.password or None)

        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.on_disconnect = self._on_disconnect
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

    # ---------------- 回调 ----------------

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        # paho 1.x 传的是 rc(int)，2.x 传 ReasonCode，统一转成字符串比较
        code = getattr(reason_code, "value", reason_code)
        if int(code) != 0:
            print(f"[{now_text()}] ✗ 连接失败：{reason_code}", file=sys.stderr)
            return
        if self.args.verbose:
            print(f"[{now_text()}] ✓ 已连接 {self.args.host}:{self.args.port}", file=sys.stderr)
        for topic in self.topics:
            client.subscribe(topic, qos=self.args.qos)
            if self.args.verbose:
                print(f"[{now_text()}] → 订阅 {topic} (qos={self.args.qos})", file=sys.stderr)

    def _on_disconnect(self, client, userdata, *args) -> None:
        # 1.x: (client, userdata, rc) / 2.x: (client, userdata, flags, reason_code, properties)
        if len(args) >= 2:
            code = args[-2]  # 2.x 的 reason_code（最后一个参数是 properties）
        else:
            code = args[0] if args else 0  # 1.x 的 rc
        if self._stop:
            return  # 自己主动断开，不报
        if self.args.verbose:
            print(f"[{now_text()}] 断开连接（{code}），paho 将自动重连", file=sys.stderr)

    def _on_message(self, client, userdata, msg) -> None:
        retained = bool(msg.retain)
        if self.args.retain == "only" and not retained:
            return
        if self.args.retain == "no" and retained:
            return

        self.count += 1
        self.bytes += len(msg.payload)
        if retained:
            self.retained += 1

        body = render_payload(msg.payload, self.args.pretty_json)
        if self.args.raw:
            print(body, flush=True)
        else:
            flag = " retained" if retained else ""
            print(
                f"[{now_text()}] {msg.topic}  qos={msg.qos}{flag}  "
                f"{len(msg.payload)}B  #{self.count}"
            )
            print(indent(body), flush=True)

        if self.args.limit and self.count >= self.args.limit:
            self.stop()

    # ---------------- 运行控制 ----------------

    def stop(self, *_args) -> None:
        if self._stop:
            return
        self._stop = True
        self.client.disconnect()
        self.client.loop_stop()

    def run(self) -> int:
        self.client.connect_async(self.args.host, self.args.port, keepalive=self.args.keepalive)
        self.client.loop_start()

        if self.args.verbose:
            targets = ", ".join(self.topics)
            print(f"[{now_text()}] 开始接收 {targets}（Ctrl-C 退出）", file=sys.stderr)

        try:
            while not self._stop:
                if self.deadline and time.monotonic() >= self.deadline:
                    break
                time.sleep(0.1)
        except KeyboardInterrupt:
            if not self.args.raw:
                print("\n收到 Ctrl-C，退出。", file=sys.stderr)
        finally:
            self.stop()

        elapsed = time.monotonic() - self.started
        if not self.args.raw:
            print(
                f"\n共 {self.count} 条消息（retained {self.retained} 条 / {self.bytes} 字节 / "
                f"{elapsed:.1f} 秒）",
                file=sys.stderr,
            )
        return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for sig in (signal.SIGTERM,):
        signal.signal(sig, lambda *_: sys.exit(0))
    return Subscriber(args).run()


if __name__ == "__main__":
    sys.exit(main())
