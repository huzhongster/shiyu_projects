#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序 —— 落库/回放通道（sink）。

三个 sink 共用同一份「事件流」，互不影响，可组合使用：

    DryRunSink   只统计 + 打印 line protocol 样例，不连接任何外部服务
    InfluxSink   写 InfluxDB 2.x（主 measurement + 拒绝 measurement）
    MqttSink     把 CSV 当作 MQTT 生产者回放，供既有消费者消费

:class:`MqttSink` 的报文契约与江淮 M6 ``mqtt_mock/producer/jac_mqtt_producer.py``
完全对齐（7 个必填字段 + ``ext``），因此可直接被
``mqtt_mock/consumer/line_ts_consumer.py`` 消费，无需改动消费者。
"""

from __future__ import annotations

import json
import logging
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

from ts_common import (
    TsEvent, normalize_label, normalize_point_code, resolve_shift, to_float_guarded,
)
from tsdb_schema import build_point, build_reject_point, to_line_protocol

LOG = logging.getLogger("changcheng.tsdb")


# ---------------------------------------------------------------------------
# 配置解析：环境变量覆盖
# ---------------------------------------------------------------------------
def resolve_env_overrides(conf: Dict[str, Any], *, env: Optional[Dict[str, str]] = None
                          ) -> Dict[str, Any]:
    """按 ``conf["envOverride"]`` 把环境变量回填到点号路径。

    ``conf/ts_sink.json`` 里声明形如 ``{"influxdb.token": "INFLUXDB_TOKEN"}``
    的映射，本函数据此覆盖。好处是**镜像里不必烘焙任何凭据**，
    部署时用 ``-e INFLUXDB_TOKEN=xxx`` 注入即可。

    类型按原值的类型强制转换（int/float/list/str），空字符串视为「未设置」，
    以便容器里 ``INFLUXDB_TOKEN=`` 这种写法不会把有效配置清空。
    """
    import copy
    import os

    env = os.environ if env is None else env
    resolved = copy.deepcopy(conf)
    mapping: Dict[str, str] = resolved.get("envOverride") or {}

    for dotted, env_name in mapping.items():
        raw = env.get(env_name)
        if raw is None or str(raw).strip() == "":
            continue
        path = dotted.split(".")
        node: Any = resolved
        for part in path[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                break
        if not isinstance(node, dict):
            continue
        leaf = path[-1]
        current = node.get(leaf)
        try:
            if isinstance(current, list):
                node[leaf] = [float(x) for x in str(raw).split(",") if x.strip()]
            elif isinstance(current, bool):
                node[leaf] = str(raw).strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(current, int) and not isinstance(current, bool):
                node[leaf] = int(float(raw))
            elif isinstance(current, float):
                node[leaf] = float(raw)
            else:
                node[leaf] = str(raw)
        except (TypeError, ValueError):
            node[leaf] = str(raw)
    return resolved


# ---------------------------------------------------------------------------
# 基类
# ---------------------------------------------------------------------------
class BaseSink:
    """通道基类：统一计数口径。"""

    name = "base"

    def __init__(self) -> None:
        self.written = 0
        self.rejected = 0
        self.failed = 0

    def open(self) -> None:                       # pragma: no cover - 接口
        pass

    def write(self, event: TsEvent) -> bool:      # pragma: no cover - 接口
        raise NotImplementedError

    def write_reject(self, event: TsEvent, reason: str, detail: str) -> None:
        self.rejected += 1

    def write_bad_row(self, line_no: int, row: Dict[str, str],
                      reason: str, detail: str) -> None:
        """结构上无法构造事件的原始行（无 device_id / collectTime 非法等）。"""
        self.rejected += 1

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def summary(self) -> Dict[str, Any]:
        return {
            "sink": self.name,
            "written": self.written,
            "rejected": self.rejected,
            "failed": self.failed,
        }


# ---------------------------------------------------------------------------
# dry-run
# ---------------------------------------------------------------------------
class DryRunSink(BaseSink):
    """不连接任何服务，只校验并打印样例 line protocol。

    用于在没有 InfluxDB 的环境里验证字段拼装是否正确。
    """

    name = "dry-run"

    def __init__(self, measurement: str = "equipment_ts", show_lines: int = 3,
                 write_ts_utc8: bool = False) -> None:
        super().__init__()
        self.measurement = measurement
        self.show_lines = show_lines
        self.write_ts_utc8 = write_ts_utc8
        self._shown = 0
        self._line_counts: Dict[str, int] = {}

    def write(self, event: TsEvent) -> bool:
        self.written += 1
        line = to_line_protocol(event, self.measurement,
                                write_ts_utc8=self.write_ts_utc8)
        self._line_counts[event.device_id] = self._line_counts.get(event.device_id, 0) + 1
        if self._shown < self.show_lines:
            LOG.info("line protocol 样例 %d：\n  %s", self._shown + 1, line)
            self._shown += 1
        return True

    def summary(self) -> Dict[str, Any]:
        s = super().summary()
        s["lineProtocolByDevice"] = dict(self._line_counts)
        return s


# ---------------------------------------------------------------------------
# InfluxDB
# ---------------------------------------------------------------------------
class InfluxSink(BaseSink):
    """InfluxDB 2.x 写入通道。

    - 自动创建 bucket 与保留策略（与江淮 ``InfluxWriter`` 行为一致）
    - 主写 ``equipment_ts``；被质量规则拒绝的行写 ``equipment_ts_reject``
    - 手动分批 + 同步写，便于精确统计「已写/失败」条数
    """

    name = "influxdb"

    def __init__(self, *, url: str, token: str, org: str, bucket: str,
                 retention_days: int = 365,
                 measurement: str = "equipment_ts",
                 reject_measurement: str = "equipment_ts_reject",
                 batch_size: int = 2000,
                 flush_interval_ms: int = 3000,
                 create_bucket: bool = True,
                 write_rejects: bool = True,
                 write_ts_utc8: bool = False,
                 recreate_bucket: bool = False) -> None:
        super().__init__()
        self.url = url
        self.token = token
        self.org = org
        self.bucket = bucket
        self.retention_days = retention_days
        self.measurement = measurement
        self.reject_measurement = reject_measurement
        self.batch_size = max(1, batch_size)
        self.flush_interval_ms = flush_interval_ms
        self.create_bucket = create_bucket
        self.write_rejects = write_rejects
        # tsUtc8 与 _time 恒定相差 +8h，属冗余字段：208k 行/天约 6 MB/天、
        # 2.2 GB/年，且字符串不可聚合。默认不写，需要人工核对时再开。
        self.write_ts_utc8 = write_ts_utc8
        # 危险开关：删库重建。tag 集合变更后**必须**重建 —— InfluxDB 的 tag
        # 不可 UPDATE，旧序列会一直存在并与新序列并存。
        self.recreate_bucket = recreate_bucket

        self._client = None
        self._write_api = None
        self._buffer: List[Any] = []
        self._reject_buffer: List[Any] = []
        self._last_flush = 0.0

    # -- 连接与初始化 -------------------------------------------------------
    def open(self) -> None:
        from influxdb_client import InfluxDBClient, WriteOptions

        if not self.token:
            raise RuntimeError(
                "InfluxDB token 为空。请设置环境变量 INFLUXDB_TOKEN，"
                "或修改 conf/ts_sink.json 的 influxdb.token"
            )
        self._client = InfluxDBClient(url=self.url, token=self.token, org=self.org, timeout=60_000)
        if self.create_bucket:
            if self.recreate_bucket:
                self._drop_bucket()
            self._ensure_bucket()
        self._write_api = self._client.write_api(
            write_options=WriteOptions(
                batch_size=self.batch_size,
                flush_interval=self.flush_interval_ms,
                jitter_interval=0,
                retry_interval=1_000,
                max_retries=3,
                max_retry_delay=5_000,
                exponential_base=2,
            )
        )
        self._last_flush = time.time()
        LOG.info("已连接 InfluxDB %s，bucket=%s，measurement=%s",
                 self.url, self.bucket, self.measurement)

    def _drop_bucket(self) -> None:
        """删除目标 bucket（``--recreate-bucket``）。

        只在「tag 集合发生变化」时使用：InfluxDB 的 tag 无法 UPDATE，
        旧 tagset 写入的序列会永久留存，与新 tagset 的序列并存，
        造成 pivot 双列 / 差分断裂 / 计数翻倍。
        """
        buckets_api = self._client.buckets_api()
        existing = buckets_api.find_bucket_by_name(self.bucket)
        if existing is None:
            LOG.warning("要重建的 bucket 不存在，直接创建：%s", self.bucket)
            return
        buckets_api.delete_bucket(existing)
        LOG.warning("⚠️ 已删除 bucket %s 的全部数据（--recreate-bucket 显式请求）",
                    self.bucket)

    def _ensure_bucket(self) -> None:
        from influxdb_client import Bucket, BucketRetentionRules
        buckets_api = self._client.buckets_api()
        existing = buckets_api.find_bucket_by_name(self.bucket)
        if existing is not None:
            LOG.debug("bucket 已存在：%s", self.bucket)
            return
        orgs = self._client.organizations_api().find_organizations(org=self.org)
        if not orgs:
            raise RuntimeError(f"InfluxDB 中不存在 org：{self.org}")
        rules = [
            BucketRetentionRules(type="expire", every_seconds=int(self.retention_days) * 86_400)
        ] if self.retention_days and self.retention_days > 0 else []
        buckets_api.create_bucket(
            bucket=Bucket(name=self.bucket, org_id=orgs[0].id, retention_rules=rules)
        )
        LOG.info("已创建 bucket %s（保留 %s 天）", self.bucket, self.retention_days)

    # -- 写入 ---------------------------------------------------------------
    def write(self, event: TsEvent) -> bool:
        self._buffer.append(
            build_point(event, self.measurement, write_ts_utc8=self.write_ts_utc8)
        )
        self.written += 1
        if len(self._buffer) >= self.batch_size:
            self.flush()
        return True

    def write_reject(self, event: TsEvent, reason: str, detail: str) -> None:
        self.rejected += 1
        if not self.write_rejects:
            return
        self._reject_buffer.append(
            build_reject_point(event, reason, detail, self.reject_measurement,
                               write_ts_utc8=self.write_ts_utc8)
        )
        if len(self._reject_buffer) >= self.batch_size:
            self._flush_rejects()

    def write_bad_row(self, line_no: int, row: Dict[str, str],
                      reason: str, detail: str) -> None:
        """结构坏行也进 reject measurement，保证「丢了多少、为什么丢」可审计。

        tag/field 集合与 :func:`tsdb_schema.event_reject_fields` 保持一致：
        tag 只有 ``deviceId``/``paramCode``/``reason``，``deviceName`` 放 field。
        """
        self.rejected += 1
        if not self.write_rejects:
            return
        from influxdb_client import Point, WritePrecision

        ts = to_float_guarded(row.get("collectTime"))
        shift = resolve_shift(int(ts)) if ts is not None else ""
        p = (
            Point(self.reject_measurement)
            .tag("deviceId", normalize_label(row.get("device_id")) or "unknown")
            .tag("paramCode", normalize_point_code(row.get("pId")) or "unknown")
            .tag("reason", reason)
            .field("rawValue", (row.get("errorValue") or row.get("pValue") or "")[:200])
            .field("detail", f"csvLine={line_no}; {detail}"[:1000])
            .field("deviceName", normalize_label(row.get("device_name")) or "unknown")
            .field("shift", shift)
            .field("batchId", normalize_label(row.get("id")))
        )
        if self.write_ts_utc8:
            p = p.field("tsUtc8", normalize_label(row.get("createTime")))
        if ts is not None:
            p = p.time(int(ts), WritePrecision.MS)
        self._reject_buffer.append(p)
        if len(self._reject_buffer) >= self.batch_size:
            self._flush_rejects()

    def flush(self) -> None:
        if self._buffer:
            batch, self._buffer = self._buffer, []
            try:
                self._write_api.write(bucket=self.bucket, org=self.org, record=batch)
                LOG.debug("写入 %d 条到 %s", len(batch), self.measurement)
            except Exception as exc:                       # noqa: BLE001
                self.failed += len(batch)
                LOG.error("写入失败（%d 条）：%s", len(batch), exc)
        self._flush_rejects()
        self._last_flush = time.time()

    def _flush_rejects(self) -> None:
        if not self._reject_buffer:
            return
        batch, self._reject_buffer = self._reject_buffer, []
        try:
            self._write_api.write(bucket=self.bucket, org=self.org, record=batch)
        except Exception as exc:                           # noqa: BLE001
            LOG.error("拒绝行写入失败（%d 条）：%s", len(batch), exc)

    def close(self) -> None:
        self.flush()
        if self._write_api is not None:
            try:
                self._write_api.close()
            except Exception:                              # noqa: BLE001
                pass
        if self._client is not None:
            try:
                self._client.close()
            except Exception:                              # noqa: BLE001
                pass
        LOG.info("InfluxDB 通道已关闭：written=%d rejected=%d failed=%d",
                 self.written, self.rejected, self.failed)

    def summary(self) -> Dict[str, Any]:
        s = super().summary()
        s.update({
            "url": self.url,
            "org": self.org,
            "bucket": self.bucket,
            "measurement": self.measurement,
            "rejectMeasurement": self.reject_measurement,
            "retentionDays": self.retention_days,
        })
        return s


# ---------------------------------------------------------------------------
# MQTT
# ---------------------------------------------------------------------------
class MqttSink(BaseSink):
    """MQTT 回放通道 —— 把 CSV 当作设备侧 MQTT 生产者。

    * 报文与江淮 M6 契约一致：7 必填 + ``ext``
    * ``speed`` 控制回放节奏：``0`` 表示全速（压测），``1`` 表示原速（真实时间轴），
      ``10`` 表示 10 倍速
    * 断线时进本地环形缓存，重连后按序补发
    """

    name = "mqtt"

    def __init__(self, *, host: str, port: int, username: str = "", password: str = "",
                 client_id: str = "cc_line_ts_replay", topic: str = "",
                 qos: int = 1, keepalive: int = 60, offline_cache: int = 5000,
                 speed: float = 0.0, dict_meta: Optional[Dict[str, Dict[str, Any]]] = None,
                 verbose: bool = False) -> None:
        super().__init__()
        self.host = host
        self.port = int(port)
        self.username = username or None
        self.password = password or None
        self.client_id = client_id
        self.topic = topic
        self.qos = qos
        self.keepalive = keepalive
        self.speed = speed
        self.verbose = verbose
        self.dict_meta = dict_meta or {}
        self._cache: Deque[Dict[str, Any]] = deque(maxlen=max(1, offline_cache))
        self._client = None
        self._connected = False
        self._t0_event_ms: Optional[int] = None
        self._t0_wall: Optional[float] = None
        self.cache_flushed = 0

    # -- 连接 ---------------------------------------------------------------
    def open(self) -> None:
        import paho.mqtt.client as mqtt

        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
            protocol=mqtt.MQTTv5,
        )
        if self.username:
            self._client.username_pw_set(self.username, self.password)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        last_err: Optional[Exception] = None
        for attempt in range(1, 6):
            try:
                self._client.connect(self.host, self.port, self.keepalive)
                self._client.loop_start()
                for _ in range(50):
                    if self._connected:
                        break
                    time.sleep(0.1)
                if not self._connected:
                    raise RuntimeError("连接后 5 秒内未收到 CONNACK")
                LOG.info("已连接 MQTT %s:%s，topic=%s qos=%s",
                         self.host, self.port, self.topic, self.qos)
                self._flush_cache()
                return
            except Exception as exc:                       # noqa: BLE001
                last_err = exc
                LOG.warning("MQTT 连接失败（第 %d/5 次）：%s", attempt, exc)
                time.sleep(2.0)
        raise RuntimeError(f"无法连接 MQTT broker {self.host}:{self.port}：{last_err}")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self._connected = getattr(reason_code, "is_failure", None) is False or reason_code == 0
        if self._connected:
            LOG.debug("MQTT CONNACK ok")
        else:
            LOG.error("MQTT CONNACK 失败：%s", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self._connected = False
        LOG.warning("MQTT 断开：%s（未发送报文将进缓存）", reason_code)

    # -- 发送 ---------------------------------------------------------------
    def _payload_for(self, event: TsEvent) -> Dict[str, Any]:
        meta = self.dict_meta.get(f"{event.device_id}|{event.param_code}") or {}
        return event.to_mqtt_payload(
            unit=meta.get("unit"),
            lsl=meta.get("lsl"),
            usl=meta.get("usl"),
        )

    def _pace(self, event: TsEvent) -> None:
        """按 speed 控制回放节奏；speed<=0 表示全速不等待。"""
        if not self.speed or self.speed <= 0:
            return
        now = time.time()
        if self._t0_event_ms is None:
            self._t0_event_ms = event.ts_ms
            self._t0_wall = now
            return
        target = self._t0_wall + (event.ts_ms - self._t0_event_ms) / 1000.0 / self.speed
        delta = target - now
        if delta > 0:
            time.sleep(min(delta, 5.0))       # 单次最多睡 5s，避免长间隔卡死

    def write(self, event: TsEvent) -> bool:
        self._pace(event)
        payload = self._payload_for(event)
        if not self._connected:
            self._cache.append(payload)
            self.failed += 1
            return False
        ok = self._publish(payload)
        if ok:
            self.written += 1
        else:
            self.failed += 1
        return ok

    def _publish(self, payload: Dict[str, Any]) -> bool:
        try:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            info = self._client.publish(self.topic, body, qos=self.qos, retain=False)
            if info.rc != 0:
                LOG.warning("publish 返回 rc=%s（%s）", info.rc, payload.get("paramCode"))
                return False
            if self.qos > 0:
                info.wait_for_publish(timeout=5.0)
            if self.verbose:
                LOG.info("→ %s", body)
            return True
        except Exception as exc:                           # noqa: BLE001
            LOG.error("publish 异常：%s", exc)
            return False

    def _flush_cache(self) -> None:
        if not self._cache:
            return
        total = len(self._cache)
        while self._cache:
            payload = self._cache.popleft()
            if self._publish(payload):
                self.cache_flushed += 1
        LOG.info("补发离线缓存 %d 条", total)

    def close(self) -> None:
        self._flush_cache()
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:                              # noqa: BLE001
                pass
        LOG.info("MQTT 通道已关闭：published=%d failed=%d 补发=%d",
                 self.written, self.failed, self.cache_flushed)

    def summary(self) -> Dict[str, Any]:
        s = super().summary()
        s.update({
            "host": self.host,
            "port": self.port,
            "topic": self.topic,
            "qos": self.qos,
            "speed": self.speed,
            "cacheFlushed": self.cache_flushed,
        })
        return s


__all__ = ["BaseSink", "DryRunSink", "InfluxSink", "MqttSink"]
