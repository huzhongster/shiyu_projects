#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MQTT 报文契约校验 —— 证明长城回放报文能被江淮那套 consumer 原样吃下。

背景
----
长城项目采用双通道落库：``--sink influx`` 直接灌库，``--sink mqtt`` 则把
CSV 当成「设备侧的 MQTT 生产者」重放，交给已有的江淮
``consumer/line_ts_consumer.py`` 去解析入库。

⚠️ 两条路**不要求表结构一致**，只要求**报文契约一致**。江淮 consumer 自己决定
落库 schema（它用 ``equipmentId`` / ``workstationCode`` / ``productionLineCode``
做 tag，并写 ``alarmStatus`` / ``alarmCode`` 字段），那套是江淮侧的既有资产；
长城直连通道用的是自己收敛后的 3 tag 模型（``deviceId`` / ``paramCode`` /
``dataType``）。两者字段名、tag 维度都不同，**不能互相查询**。

本工具校验的是「报文能不能被对方原样吃下」这一层（7 必填 + ext 类型/范围），
不校验落库结果。要做跨通道数据一致性，得在江淮 consumer 落库后再比对值。

本工具就是那条链路的验收器：订阅 topic，逐条调用**江淮自己的**
``validate_payload()``（不是抄一份规则），统计通过率并抽样打印反例。

为什么优先 import 而不是复制规则
--------------------------------
规则一旦两边各写一份就会漂移。这里默认从
``/root/projects/jac_project/mqtt_mock/consumer`` 导入 ``validate_payload`` /
``REQUIRED_FIELDS`` / ``parse_ts_utc8``；导入失败才退化成内置副本，
并在输出里**明确标注**用的是内置副本（避免误以为验过江淮真规则）。

用法::

    # 终端 A：先起订阅端（收到 200 条或 60 秒无新消息后退出）
    python3 verify_mqtt_contract.py --expect 200 --timeout 60

    # 终端 B：再跑回放
    python3 ingest_csv_to_tsdb.py --sink mqtt --limit 200

    # 不带 broker 的自检（只校验载荷构造，不连网）
    python3 verify_mqtt_contract.py --offline --limit 200

退出码：0=全部报文合规；1=有不合规；2=导入/连接失败。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ts_common import (                                          # noqa: E402
    BuildOptions, CSV_COLUMNS, iter_events, load_json, now_utc8_text,
    save_json, setup_logging,
)

LOG = logging.getLogger("changcheng.mqttcheck")

DEFAULT_JAC_CONSUMER = Path("/root/projects/jac_project/mqtt_mock/consumer")

# 内置副本（仅在导入江淮模块失败时使用，输出里会标注）
LOCAL_REQUIRED_FIELDS = ("equipmentId", "tsUtc8", "paramCode", "paramValue",
                         "dataType", "alarmCode", "alarmStatus")
LOCAL_VALID_DATA_TYPES = {"ANALOG", "SWITCH"}
LOCAL_VALID_ALARM_STATUS = {0, 1}


# ---------------------------------------------------------------------------
# 规则源
# ---------------------------------------------------------------------------
class RuleSource:
    """封装「用谁的规则校验」，并记录规则来源供报告使用。"""

    def __init__(self, jac_consumer_dir: Optional[Path]) -> None:
        self.path = None
        self.source = "builtin"
        if jac_consumer_dir is None:
            LOG.warning("未指定 --jac-consumer，使用内置规则副本（未真正验证江淮 consumer）")
            self._install_builtin()
            return
        candidate = Path(jac_consumer_dir).expanduser().resolve()
        if not (candidate / "line_ts_consumer.py").exists():
            LOG.warning("找不到 %s/line_ts_consumer.py，退回内置规则副本", candidate)
            self._install_builtin()
            return
        sys.path.insert(0, str(candidate))
        try:
            mod = __import__("line_ts_consumer")
        except Exception as exc:                                 # noqa: BLE001
            LOG.warning("导入江淮 consumer 失败（%s），退回内置规则副本", exc)
            self._install_builtin()
            return
        self.validate_payload = mod.validate_payload
        self.REQUIRED_FIELDS = tuple(getattr(mod, "REQUIRED_FIELDS", LOCAL_REQUIRED_FIELDS))
        self.parse_ts_utc8 = getattr(mod, "parse_ts_utc8", None)
        self.source = f"jac:{candidate / 'line_ts_consumer.py'}"
        self.path = candidate
        LOG.info("规则来源：江淮 %s", self.path)

    def _install_builtin(self) -> None:
        self.REQUIRED_FIELDS = LOCAL_REQUIRED_FIELDS
        self.parse_ts_utc8 = None
        self.validate_payload = self._builtin_validate

    @staticmethod
    def _builtin_validate(payload: Any):
        errs: List[str] = []
        if not isinstance(payload, dict):
            return False, ["payload 不是 JSON 对象"]
        for f in LOCAL_REQUIRED_FIELDS:
            if f not in payload:
                errs.append(f"缺少必填字段 {f}")
        if payload.get("dataType") not in LOCAL_VALID_DATA_TYPES:
            errs.append(f"dataType 非法: {payload.get('dataType')!r}")
        if payload.get("alarmStatus") not in LOCAL_VALID_ALARM_STATUS:
            errs.append(f"alarmStatus 非法: {payload.get('alarmStatus')!r}")
        return (not errs), errs


# ---------------------------------------------------------------------------
# 订阅模式
# ---------------------------------------------------------------------------
def run_subscriber(*, rules: RuleSource, host: str, port: int, topic: str,
                   username: str, password: str, qos: int,
                   expect: int, timeout: float, out: Optional[Path]) -> int:
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        LOG.error("缺少依赖：pip install 'paho-mqtt>=2,<3'")
        return 2

    received = 0
    passed = 0
    failures: List[Dict[str, Any]] = []
    samples: List[Dict[str, Any]] = []
    required_seen: Dict[str, int] = {f: 0 for f in rules.REQUIRED_FIELDS}
    done = threading.Event()
    started = time.time()
    last_msg = [time.time()]

    def on_connect(cli, userdata, flags, rc, properties=None):  # noqa: ANN001
        if int(getattr(rc, "value", rc)) != 0:
            LOG.error("连接失败 rc=%s", rc)
            done.set()
            return
        cli.subscribe(topic, qos=qos)
        LOG.info("已连接 %s:%s，订阅 %s（qos=%s），等待 %d 条…", host, port, topic, qos, expect)

    def on_message(cli, userdata, msg):                            # noqa: ANN001
        nonlocal received, passed
        received += 1
        last_msg[0] = time.time()
        raw = msg.payload.decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            failures.append({"index": received, "error": f"JSON 解析失败: {exc}",
                             "raw": raw[:300]})
            if received >= expect:
                done.set()
            return
        for f in rules.REQUIRED_FIELDS:
            if f in payload:
                required_seen[f] = required_seen.get(f, 0) + 1
        ok, errs = rules.validate_payload(payload)
        if ok:
            passed += 1
        else:
            failures.append({"index": received, "errors": errs,
                             "payload": json.loads(raw[:2000])})
        if len(samples) < 3:
            samples.append(payload)
        if received >= expect:
            done.set()

    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"cc-contract-check-{int(time.time())}",
                         protocol=mqtt.MQTTv5)
    if username:
        client.username_pw_set(username, password or None)
    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect(host, port, keepalive=30)
    except Exception as exc:                                     # noqa: BLE001
        LOG.error("连接 %s:%s 失败：%s", host, port, exc)
        return 2
    client.loop_start()
    try:
        while not done.is_set():
            if time.time() - last_msg[0] > timeout:
                LOG.warning("已 %.0f 秒没有新报文，提前结束", timeout)
                break
            time.sleep(0.2)
    except KeyboardInterrupt:
        LOG.warning("用户中断")
    finally:
        # 顺序很关键：必须先 disconnect 再 loop_stop。
        # 反过来时网络循环已停，disconnect() 会一直等 CONNACK 而挂死整个进程。
        try:
            client.disconnect()
        except Exception:                                        # noqa: BLE001
            pass
        client.loop_stop()

    elapsed = time.time() - started
    report = {
        "_meta": {
            "generatedAt": now_utc8_text(),
            "tool": "verify_mqtt_contract.py",
            "mode": "subscriber",
            "broker": f"{host}:{port}",
            "topic": topic,
            "ruleSource": rules.source,
            "requiredFields": list(rules.REQUIRED_FIELDS),
        },
        "ok": received > 0 and not failures,
        "received": received,
        "passed": passed,
        "failed": len(failures),
        "expected": expect,
        "elapsedSeconds": round(elapsed, 3),
        "fieldCoverage": required_seen,
        "failures": failures[:20],
        "samples": samples,
    }
    if out:
        save_json(out, report)
        LOG.info("报告已写入：%s", out)

    print()
    print("=" * 70)
    print("MQTT 契约校验")
    print("=" * 70)
    print(f"  规则来源      : {rules.source}")
    print(f"  订阅          : {host}:{port}  {topic}")
    print(f"  收到报文      : {received}（期望 {expect}）")
    print(f"  合规          : {passed}")
    print(f"  不合规        : {len(failures)}")
    print(f"  必填字段覆盖  :")
    for f in rules.REQUIRED_FIELDS:
        n = required_seen.get(f, 0)
        mark = "✓" if n == received and received else "✗"
        print(f"     {mark} {f:16s} {n}/{received}")
    for f in failures[:5]:
        print(f"  ✗ #{f.get('index')} {f.get('errors') or f.get('error')}")
    if samples:
        print(f"  样例行        : {json.dumps(samples[0], ensure_ascii=False)[:200]}")
    print("-" * 70)
    print(f"  总判定        : {'通过 ✓' if report['ok'] else '失败 ✗'}")
    print(f"  耗时          : {elapsed:.1f} 秒")
    print("=" * 70)
    if received == 0:
        return 1
    return 0 if report["ok"] else 1


# ---------------------------------------------------------------------------
# 离线模式：只校验载荷构造，不连 broker
# ---------------------------------------------------------------------------
def run_offline(*, rules: RuleSource, csv_path: Path, options: BuildOptions,
                dict_meta: Dict[str, Dict[str, Any]], topic: str,
                limit: int, out: Optional[Path]) -> int:
    LOG.info("离线自检：只校验载荷构造（不连 broker），取 %d 条", limit)
    received = 0
    passed = 0
    failures: List[Dict[str, Any]] = []
    required_seen: Dict[str, int] = {f: 0 for f in rules.REQUIRED_FIELDS}
    samples: List[Dict[str, Any]] = []

    for _line_no, event in iter_events(csv_path, options=options, limit=limit):
        meta = dict_meta.get(event.key) or {}
        payload = event.to_mqtt_payload(
            unit=meta.get("unit"),
            lsl=meta.get("lsl"),
            usl=meta.get("usl"),
        )
        received += 1
        for f in rules.REQUIRED_FIELDS:
            if f in payload:
                required_seen[f] = required_seen.get(f, 0) + 1
        ok, errs = rules.validate_payload(payload)
        if ok:
            passed += 1
        else:
            failures.append({"index": received, "errors": errs, "payload": payload})
        if len(samples) < 3:
            samples.append(payload)

    report = {
        "_meta": {
            "generatedAt": now_utc8_text(),
            "tool": "verify_mqtt_contract.py",
            "mode": "offline",
            "topic": topic,
            "ruleSource": rules.source,
            "csv": str(csv_path),
            "requiredFields": list(rules.REQUIRED_FIELDS),
        },
        "ok": received > 0 and not failures,
        "received": received,
        "passed": passed,
        "failed": len(failures),
        "fieldCoverage": required_seen,
        "failures": failures[:20],
        "samples": samples,
    }
    if out:
        save_json(out, report)
        LOG.info("报告已写入：%s", out)

    print()
    print("=" * 70)
    print("MQTT 契约离线自检")
    print("=" * 70)
    print(f"  规则来源      : {rules.source}")
    print(f"  样本量        : {received}")
    print(f"  合规          : {passed}")
    print(f"  不合规        : {len(failures)}")
    for f in failures[:5]:
        print(f"  ✗ #{f.get('index')} {f.get('errors')}")
    if samples:
        print(f"  样例报文      : {json.dumps(samples[0], ensure_ascii=False)[:300]}")
    print("-" * 70)
    print(f"  总判定        : {'通过 ✓' if report['ok'] else '失败 ✗'}")
    print("=" * 70)
    return 0 if report["ok"] else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    from paths import Paths
    p = Paths()
    ap = argparse.ArgumentParser(
        prog="verify_mqtt_contract.py",
        description="校验长城 MQTT 回放报文是否满足江淮 consumer 契约",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--offline", action="store_true",
                    help="不连 broker，只校验载荷构造")
    ap.add_argument("--conf", default=str(p.sink_conf), help="落库配置（取 broker/topic）")
    ap.add_argument("--project-root", default=None)
    ap.add_argument("--dict-dir", default=None, help="词典目录（补 unit/lsl/usl）")
    ap.add_argument("--input", default=None, help="CSV（--offline 时需要）")
    ap.add_argument("--jac-consumer", default=str(DEFAULT_JAC_CONSUMER),
                    help="江淮 consumer 目录（导入其 validate_payload）")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--topic", default=None)
    ap.add_argument("--username", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--qos", type=int, default=None)
    ap.add_argument("--expect", type=int, default=200,
                    help="订阅模式期望报文数（离线模式为样本量）")
    ap.add_argument("--timeout", type=float, default=60.0,
                    help="订阅模式空闲多久后退出（秒）")
    ap.add_argument("--out", default=None, help="JSON 报告输出路径")
    ap.add_argument("--log-level", default="INFO")
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    global LOG
    LOG = setup_logging(args.log_level)

    from paths import Paths
    from sinks import resolve_env_overrides

    paths = Paths(args.project_root).ensure()
    conf = resolve_env_overrides(load_json(Path(args.conf), default=None) or {})
    mq = conf.get("mqtt") or {}

    host = args.host or mq.get("host", "localhost")
    port = int(args.port or mq.get("port", 1883))
    topic = args.topic or mq.get("topic", "")
    username = args.username if args.username is not None else mq.get("username", "")
    password = args.password if args.password is not None else mq.get("password", "")
    qos = int(args.qos if args.qos is not None else mq.get("qos", 1))
    if not topic:
        LOG.error("topic 为空，请检查 conf/ts_sink.json 或 --topic")
        return 2

    rules = RuleSource(Path(args.jac_consumer) if args.jac_consumer else None)
    out = Path(args.out) if args.out else None

    if not args.offline:
        return run_subscriber(rules=rules, host=host, port=port, topic=topic,
                             username=username, password=password, qos=qos,
                             expect=args.expect, timeout=args.timeout, out=out)

    dict_dir = Path(args.dict_dir).expanduser().resolve() if args.dict_dir else paths.dict
    point_dict = load_json(dict_dir / "point_dictionary.json", default=None) or {}
    dict_meta: Dict[str, Dict[str, Any]] = point_dict.get("points") or {}
    csv_path = Path(args.input).expanduser().resolve() if args.input else paths.default_csv
    if not csv_path.exists():
        LOG.error("CSV 不存在：%s", csv_path)
        return 2
    return run_offline(rules=rules, csv_path=csv_path, options=BuildOptions(),
                       dict_meta=dict_meta, topic=topic,
                       limit=args.expect, out=out)


if __name__ == "__main__":
    raise SystemExit(main())
