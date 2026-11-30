#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序数据技能集 —— 连接配置解析。

设计要点（与 deepagent 的 ``influx_client.py`` 刻意不同）：

* **绝不硬编码 token**。deepagent 那个文件里写死了 fallback token 并在
  docstring 里承认是安全隐患 —— 这里反过来，token 为空就直接报错并给出
  设置方法，绝不猜。
* 配置真相源是 ``conf/ts_sink.json`` 的 ``envOverride`` 段，环境变量名统一
  ``CC_`` 前缀，避免与同机其它项目（jac / shiyu）串味。
* 任何打印路径都过 :func:`redact`，token 只露末 4 位。

用法::

    from cc_env import get_client, influx_settings, describe

    st = influx_settings()
    print(st.bucket, st.measurement)      # 不会带 token
    with get_client() as client:          # 带 health 检查
        ...
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from cc_paths import paths

DEFAULT_TIMEOUT_MS = 20_000
_TOKEN_HINT = (
    "InfluxDB token 未设置。请二选一：\n"
    "  1) export CC_INFLUXDB_TOKEN=<你的 token>\n"
    "  2) 在 conf/ts_sink.json 的 influxdb.token 里填写\n"
    "（本技能集不提供任何内置 token，也不会回退到其它项目的 token）"
)


# ---------------------------------------------------------------------------
# 配置加载
# ---------------------------------------------------------------------------
def _coerce(current: Any, raw: str) -> Any:
    """按现有值的类型把环境变量字符串转成同类型。"""
    if isinstance(current, bool):
        return raw.strip().lower() in {"1", "true", "yes", "y", "on"}
    if isinstance(current, int) and not isinstance(current, bool):
        try:
            return int(raw.strip())
        except ValueError:
            return current
    if isinstance(current, float):
        try:
            return float(raw.strip())
        except ValueError:
            return current
    if isinstance(current, (list, tuple)):
        return [x.strip() for x in raw.split(",") if x.strip()]
    return raw


def _get_dotted(cfg: Dict[str, Any], dotted: str) -> Any:
    cur: Any = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _set_dotted(cfg: Dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    cur = cfg
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = value


def load_sink_conf(path: Optional[Path] = None,
                   env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """读取 ``conf/ts_sink.json`` 并按 ``envOverride`` 应用 ``CC_*`` 覆盖。

    空字符串视为"未设置"，不会覆盖文件里的值（与 ETL 侧行为一致）。
    """
    import json

    p = Path(path) if path else paths().sink_conf
    if not p.exists():
        raise FileNotFoundError(
            f"找不到落库配置：{p}\n"
            "请先执行一次 mqtt_project/build_dictionary.py 或确认工程根目录正确"
        )
    cfg = json.loads(p.read_text(encoding="utf-8"))
    env = dict(os.environ if env is None else env)

    for dotted, var in (cfg.get("envOverride") or {}).items():
        raw = env.get(var)
        if raw is None or str(raw).strip() == "":
            continue
        _set_dotted(cfg, dotted, _coerce(_get_dotted(cfg, dotted), str(raw)))
    return cfg


# ---------------------------------------------------------------------------
# InfluxDB 设置
# ---------------------------------------------------------------------------
@dataclass
class InfluxSettings:
    url: str
    token: str
    org: str
    bucket: str
    measurement: str = "equipment_ts"
    reject_measurement: str = "equipment_ts_reject"
    write_precision: str = "ms"
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    extras: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self, *, redact_token: bool = True) -> Dict[str, Any]:
        d = {
            "url": self.url,
            "org": self.org,
            "bucket": self.bucket,
            "measurement": self.measurement,
            "reject_measurement": self.reject_measurement,
            "write_precision": self.write_precision,
            "timeout_ms": self.timeout_ms,
            "token": redact(self.token) if redact_token else self.token,
        }
        return d

    def require_token(self) -> str:
        if not self.token or not str(self.token).strip():
            raise RuntimeError(_TOKEN_HINT)
        return self.token


def influx_settings(conf: Optional[Dict[str, Any]] = None) -> InfluxSettings:
    cfg = conf if conf is not None else load_sink_conf()
    influx = cfg.get("influxdb") or {}
    timeout = influx.get("timeoutMs")
    return InfluxSettings(
        url=str(influx.get("url") or "http://localhost:8086"),
        token=str(influx.get("token") or ""),
        org=str(influx.get("org") or "shiyu"),
        bucket=str(influx.get("bucket") or "changcheng_line_ts"),
        measurement=str(influx.get("measurement") or "equipment_ts"),
        reject_measurement=str(influx.get("rejectMeasurement") or "equipment_ts_reject"),
        write_precision=str(influx.get("writePrecision") or "ms"),
        timeout_ms=int(timeout) if timeout else DEFAULT_TIMEOUT_MS,
        extras=dict(influx),
    )


def mqtt_settings(conf: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = conf if conf is not None else load_sink_conf()
    m = dict(cfg.get("mqtt") or {})
    if m.get("password"):
        m["password"] = "***"
    return m


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------
def redact(token: Optional[str]) -> str:
    """token 打码：仅保留末 4 位。"""
    if not token:
        return "<empty>"
    t = str(token)
    if len(t) <= 4:
        return "*" * len(t)
    return f"{'*' * 8}…{t[-4:]} (len={len(t)})"


def get_client(*, verify: bool = True, timeout_ms: Optional[int] = None,
               conf: Optional[Dict[str, Any]] = None):
    """构造并返回 ``InfluxDBClient``（调用方负责 ``close()`` 或用 ``with``）。

    ``verify=True`` 时做一次 ``health()``，非 ``pass`` 直接抛 ConnectionError。
    """
    try:
        from influxdb_client import InfluxDBClient
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "缺少依赖 influxdb-client。请执行：\n"
            "  pip install -r mqtt_project/requirements.txt"
        ) from exc

    st = influx_settings(conf)
    token = st.require_token()
    client = InfluxDBClient(
        url=st.url,
        token=token,
        org=st.org,
        timeout=(timeout_ms or st.timeout_ms),
    )
    if verify:
        try:
            h = client.health()
            status = getattr(h, "status", None) or "unknown"
            if str(status).lower() != "pass":
                client.close()
                raise ConnectionError(
                    f"InfluxDB 健康检查失败：status={status} "
                    f"msg={getattr(h, 'message', '')} url={st.url}"
                )
        except ConnectionError:
            raise
        except Exception as exc:  # noqa: BLE001
            client.close()
            raise ConnectionError(
                f"无法连接 InfluxDB {st.url}：{exc}\n"
                "提示：若 .env 里是 host.docker.internal，从宿主机跑请覆盖为 localhost"
            ) from exc
    return client


def ping() -> Dict[str, Any]:
    """连通性自检（供各技能脚本的 ``--check`` 使用）。"""
    st = influx_settings()
    out: Dict[str, Any] = {"settings": st.as_dict()}
    try:
        with get_client() as client:
            h = client.health()
            out["health"] = str(getattr(h, "status", "unknown"))
            out["version"] = getattr(h, "version", None)
            out["ok"] = str(out["health"]).lower() == "pass"
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def describe(conf: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回打码后的配置快照（写报告/日志用）。"""
    cfg = conf if conf is not None else load_sink_conf()
    return {
        "influxdb": influx_settings(cfg).as_dict(),
        "mqtt": mqtt_settings(cfg),
        "paths": paths().as_dict(),
    }


if __name__ == "__main__":  # pragma: no cover - 自检
    import json

    info = ping()
    print(json.dumps(info, ensure_ascii=False, indent=2))
    raise SystemExit(0 if info.get("ok") else 1)
