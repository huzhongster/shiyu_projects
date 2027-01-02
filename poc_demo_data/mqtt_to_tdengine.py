#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MQTT → TDengine 实时入库（承接 ``mqtt_sub.py``）

订阅 ``YUCE/#``，把 OPC UA ``objectresult`` 报文解析成宽表行，自动建库/建超级表/
建子表，再通过 6041 端口的 ``/rest/sql`` 批量写入 ``paint_ts.st_equip_metric``。

与 ``mqtt_sub.py`` 的关系
------------------------
不变的部分（直接沿用同一套做法，保证行为一致）：

* ``decode_payload``：UTF-8 → GB18030 → hex 三级降级；
* paho-mqtt 2.x / 1.x 双版本（``CallbackAPIVersion`` 探测）；
* ``-h`` 表示 **host**（与 mqttx 一致），帮助走 ``--help``；
* ``--retain all|only|no``、``--limit``、``--timeout``、``--verbose``。

新增的部分：

* ``sourcePath`` 解析：严格按 ``docs/tdengine_design.md`` §7.1 七步 + D1~D5 分类；
* 设备注册表：``dict/equipment_dictionary.json`` 命中即复用（100 个物理实例）；
  未命中默认**自动建子表**，``--strict-registry`` 可切回文档的严格模式；
* 建库建表：全部 ``IF NOT EXISTS``，参数照抄 ``output/tdengine/00_create_ddl.sql``；
* 宽表合并：同 ``(子表, ts)`` 的多条测点合并成一行再写（TDengine 写入是**整行覆盖**，
  不合并会让 6 个测点互相清成 NULL，见设计文档 §8.2/§8.3）。

**零值策略：一个值都不丢。** 设计文档 §8.5 明确"0 是合法测量值"，
``speed_rpm=0`` 正是"设备停机"的信号。本脚本只统计 ``zero_samples`` 计数，
绝不做任何 ``value`` 过滤。

用法::

    # 默认连本机 broker，写 paint_ts
    python poc_demo_data/mqtt_to_tdengine.py

    # 只回放抓包文本，不连 broker / 不连 TDengine，先把 SQL 打出来看
    python poc_demo_data/mqtt_to_tdengine.py \\
        --replay poc_demo_data/real_data/real_data.txt --dry-run --print-sql

    # 回放到一个临时库做验收（不污染 paint_ts）
    python poc_demo_data/mqtt_to_tdengine.py \\
        --replay poc_demo_data/real_data/real_data.txt --td-database paint_ts_mqtt_test

    # 严格注册表模式：未注册设备一律不建表，落隔离池
    python poc_demo_data/mqtt_to_tdengine.py --strict-registry

依赖：``paho-mqtt``（仅实时模式需要；``--replay`` 不依赖）。
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import itertools
import json
import logging
import logging.handlers
import os
import queue
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
#: 生成器在仓库里的标准位置（``<repo>/tools/gen_tdengine_dictionary.py``）
GEN_RELPATH = Path("tools") / "gen_tdengine_dictionary.py"
REGISTRY_PATH = ROOT / "dict" / "equipment_dictionary.json"
DB_CONFIG_PATH = ROOT / "config" / "db_config.json"

try:  # 实时模式才需要；--replay 在没装 paho 的机器上也能跑
    import paho.mqtt.client as mqtt
    PAHO_AVAILABLE = True
except ImportError:  # pragma: no cover - 取决于环境
    mqtt = None  # type: ignore[assignment]
    PAHO_AVAILABLE = False

PAHO_V2 = bool(PAHO_AVAILABLE and hasattr(mqtt, "CallbackAPIVersion"))

ENCODINGS = ("utf-8", "gb18030")
SYSTEM_DB = "paint_ts"
STABLE = "st_equip_metric"

#: 单条 SQL 建议 < 1 MB；留出余量
MAX_SQL_BYTES = 900_000
#: 单条 INSERT 里最多拼多少张子表（TDengine 允许多子表，但一条语句别太肥）
MAX_SUBTABLES_PER_STMT = 100
#: 单子表单条 INSERT 最多多少行（设计文档 §8.1 的 500~2000 安全区下沿）
MAX_ROWS_PER_SUBTABLE = 500
#: 失败隔离拆分的最大递归深度（防御性上限，正常 7 层就到单表）
MAX_SPLIT_DEPTH = 8
#: 隔离池单次运行最多落多少行，防止坏路径以 2 Hz 刷爆
QUARANTINE_MAX_PER_RUN = 5000
#: 分钟统计里「车间 / 产线 / 设备」三张表的容量上限：现场脏路径再多也不会把内存撑爆
DIM_CAP_WORKSHOP = 64
DIM_CAP_LINE = 256
DIM_CAP_DEVICE = 4096
#: 分钟统计默认列多少台设备（``--report-top`` 可改）
DEFAULT_REPORT_TOP = 8
#: 时间戳 < 1e11 视为秒，> 1e14 视为纳秒 —— 两种都归一成毫秒
TS_SEC_LIMIT = 1e11
TS_NS_LIMIT = 1e14
#: run_state 继承：同设备相邻报文缺少 speed/current 时，允许继承最近状态的最大间隔。
#: 超过该间隔（如隔夜/断流）不再继承，写 NULL，由下游 production_mask 的多信号兜底处理。
RUN_STATE_INHERIT_MAX_GAP_MS = 5 * 60 * 1000


# ══════════════════════════════════════════════════════════════════════════
# 复用 tools/gen_tdengine_dictionary.py 的常量与命名函数
# ══════════════════════════════════════════════════════════════════════════
#: 设备编码是否"标准"（``ARU623FAN061_MA1`` 这种）——决定子表名用编码还是 crc32
_DEV_CODE_RE = re.compile(r"^[A-Z0-9]+(?:_MA\d)?$")


def _candidate_generator_paths() -> list[Path]:
    """按优先级列出可能的生成器路径。

    现场经常只把 ``poc_demo_data/`` 拷到机器上（``tools/`` 留在仓库里），
    所以不能只认 ``<脚本>/../tools``：环境变量 → 常见布局 → 限定深度的搜索。
    可用 ``JAC_GEN_DICT=/path/to/gen_tdengine_dictionary.py``（或指向其所在目录）
    直接指定。
    """
    cands: list[Path] = []
    env = os.environ.get("JAC_GEN_DICT", "").strip()
    if env:
        raw = Path(env).expanduser()
        cands.append(raw / GEN_RELPATH.name if raw.is_dir() else raw)
    for base in (ROOT, SCRIPT_DIR, Path.cwd()):
        cands.append(base / GEN_RELPATH)          # <repo>/tools/gen_...
        cands.append(base / GEN_RELPATH.name)     # 生成器与脚本同级
        cands.extend(sorted(base.glob("*/" + GEN_RELPATH.as_posix())))   # <repo>/*/tools/gen_...
        cands.extend(sorted(base.glob(GEN_RELPATH.name)))               # 子目录里
    return cands


def _find_generator() -> Path | None:
    """找到就返回绝对路径，找不到返回 ``None``（调用方回落到内置快照）。"""
    seen: set[Path] = set()
    for cand in _candidate_generator_paths():
        try:
            key = cand.resolve()
        except OSError:  # pragma: no cover - 断链等极端情况
            key = cand
        if key in seen:
            continue
        seen.add(key)
        if key.is_file():
            return key
    return None


def _load_generator(path: Path):
    """按文件路径加载生成器模块。

    不写 ``from tools.gen_tdengine_dictionary import ...`` 是刻意的：
    ``tools/`` 与 ``poc_demo_data/`` 都不是 Python 包，用 importlib 才能保证
    "脚本怎么启动都能 import 到"，也避免与已安装的同名包撞车。
    生成器只依赖标准库、且 ``main()`` 有 ``__main__`` 保护，加载无副作用。
    """
    spec = importlib.util.spec_from_file_location("_jac_gen_tdengine_dictionary", path)
    if spec is None or spec.loader is None:  # pragma: no cover - 极端环境
        raise ImportError("无法加载 %s" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _BuiltinGenerator:
    """``tools/gen_tdengine_dictionary.py`` 的**内置快照**。

    只在找不到生成器时启用（例如现场只部署了 ``poc_demo_data/``）。设备路由只需要
    下面 5 组常量 + 4 个函数，为此把整个入库脚本 SystemExit 掉是最差的选择。
    仓库里同时存在生成器时，``tests/test_mqtt_ingest.py`` 会逐项比对两边，
    任何一边改了常量而另一边没跟上，测试就会红。
    """

    #: 源清单里出现过的 6 个测点名（``objectresult`` 前一段）
    PARAM = ("温度", "轴承", "转速", "振动", "不平衡", "电流")

    #: 工段中文名 → area_code（现场编号不连续，只能白名单）
    AREACODE = {
        "1#工位送风": "SPGM01",
        "1#工位排风": "SPGM02",
        "2#工位排风": "SPGM04",
        "中涂喷房送风": "SPZT01",
        "中涂喷房排风": "SPZT02",
        "中涂烘房": "HFZ01",
        "前处理电泳": "ED01",
        "喷漆室废气处理": "WQT01",
        "套色喷房送风": "SPTS01",
        "套色喷房排风": "SPTS02",
        "套色烘房": "HFT01",
        "套色预烘干": "HFTS01",
        "调漆间送风": "SPTQ01",
        "面漆喷房送风": "SPMT01",
        "面漆喷房排风": "SPMT02",
        "面漆烘房": "HFM01",
        "面漆预烘干": "HFMQS01",
    }

    #: 工段码 → system_kind（工艺段优先，其余看 送风/排风 后缀）
    SYSTEM_KIND_BY_AREA = {
        "HFZ01": "OVEN",
        "HFT01": "OVEN",
        "HFTS01": "OVEN",
        "HFM01": "OVEN",
        "HFMQS01": "OVEN",
        "WQT01": "TREAT",
        "ED01": "PRETREAT",
        "SPTQ01": "PAINT",
    }

    #: 源测点 → (列名, 单位)；``None`` 表示没有列（D1 隔离项）
    METRIC_MAP: dict[str, tuple[str | None, str | None]] = {
        "温度": ("temp_c", "℃"),
        "转速": ("speed_rpm", "rpm"),
        "振动": ("vib_mm_s", "mm/s"),
        "电流": ("current_a", "A"),
        "不平衡": ("unbalance_um", "μm"),
        "轴承": ("bearing_index", "无量纲"),
        "轴承/温度": (None, "℃"),
        "不平衡/振动": (None, "mm/s"),
    }

    #: ``st_equip_metric`` 建表顺序 —— 顺序即 INSERT 的列序
    EQUIP_COLUMNS = [
        ("ts", "TIMESTAMP", "", "行时间戳（主键第一列）"),
        ("temp_c", "FLOAT", "℃", "温度（轴承/烘箱同列，靠 device_class 区分语义）"),
        ("bearing_index", "FLOAT", "无量纲", "轴承指标；语义待现场确认，入库置 quality=2"),
        ("bearing_temp_c", "FLOAT", "℃", "轴承温度（本项目为 FAN/PUMP 合成补充，用于 BRG 检测）"),
        ("speed_rpm", "FLOAT", "rpm", "转速"),
        ("vib_mm_s", "FLOAT", "mm/s", "振动（RMS/峰值待确认，记入 unit_map）"),
        ("unbalance_um", "FLOAT", "μm", "不平衡"),
        ("current_a", "FLOAT", "A", "电流"),
        ("voltage_v", "FLOAT", "V", "供电电压（源清单无此测点，预留）"),
        ("run_state", "TINYINT", "", "0 停机 / 1 运行 / 2 待机 / 3 故障"),
        ("quality", "TINYINT", "", "0 正常 / 1 插值 / 2 可疑 / 3 坏值"),
    ]

    EQUIP_TAGS = [
        ("area_code", "BINARY(24)", "工段码，如 SPMT01"),
        ("area_name", "NCHAR(32)", "工段中文名"),
        ("system_code", "BINARY(48)", "系统编码；D2 情况下为 sys1/sys2"),
        ("system_kind", "BINARY(16)", "SUPPLY/EXHAUST/OVEN/PRETREAT/TREAT/PAINT"),
        ("device_code", "BINARY(48)", "设备编码（**不唯一**，73 个码对应 100 个实例）"),
        ("device_name", "NCHAR(64)", "设备中文名（源清单没有，落地时由台账补）"),
        ("device_type", "BINARY(16)", "FAN/PUMP/ROBOT/ENV"),
        ("device_class", "BINARY(16)", "ASU/EAU/ARU/EA/EW/OE/PE/M12/M16"),
        ("src_level", "TINYINT", "源路径层级：0=D3 缺设备级 1=D2 双系统 2=标准"),
    ]

    #: 设备编码前缀 → device_class（**必须按长度降序匹配**）
    DEVICE_CLASSES = ("ASU", "EAU", "ARU", "EW", "OE", "EA", "PE", "M12", "M16")

    #: device_class → device_type
    DEVICE_TYPE_BY_CLASS = {
        "ASU": "FAN", "EAU": "FAN", "ARU": "FAN", "EA": "FAN",
        "EW": "FAN", "OE": "FAN", "PE": "PUMP", "M12": "FAN", "M16": "FAN",
    }

    @staticmethod
    def subtable_name(area_code: str, device_code: str, taken: dict[str, str]) -> str:
        """子表名：标准编码 → ``d_<area>_<device>``，含中文 → ``p_<crc32>``。"""
        dev = device_code
        if dev.startswith("@"):                       # D3 哨兵
            dev = dev[1:]
        if _DEV_CODE_RE.match(dev.upper()):
            body = f"d_{area_code}_{dev}"
            name = re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", body.lower())).strip("_")
            if len(name) > 60:
                crc = format(zlib.crc32(name.encode("utf-8")) & 0xFFFFFFFF, "08x")
                name = f"{name[:60]}_{crc}"
        else:                                          # 含中文：不能只把中文换成 _
            crc = format(zlib.crc32(device_code.encode("utf-8")) & 0xFFFFFFFF, "08x")
            name = f"p_{crc}"
        if name in taken:                              # 冲突 → _2/_3
            i = 2
            while f"{name}_{i}" in taken:
                i += 1
            name = f"{name}_{i}"
        return name

    @staticmethod
    def device_class(code: str) -> str:
        """设备编码前缀 → device_class；中文名设备 → ``OTHER``。"""
        up = code.upper()
        for cls in sorted(_BuiltinGenerator.DEVICE_CLASSES, key=len, reverse=True):
            if up.startswith(cls):
                return cls
        return "OTHER"

    @staticmethod
    def device_type(code: str, cls: str) -> str:
        """先看中文关键词（泵/机器人），再回落到 device_class 映射。"""
        if "泵" in code or "PUMP" in code.upper():
            return "PUMP"
        if "机器人" in code or "ROBOT" in code.upper():
            return "ROBOT"
        return _BuiltinGenerator.DEVICE_TYPE_BY_CLASS.get(cls, "FAN")

    @staticmethod
    def system_kind(area_code: str, area_name: str) -> str:
        """工段 → system_kind（工艺段优先，其次看 送风/排风 后缀）。"""
        if area_code in _BuiltinGenerator.SYSTEM_KIND_BY_AREA:
            return _BuiltinGenerator.SYSTEM_KIND_BY_AREA[area_code]
        return "EXHAUST" if area_name.endswith("排风") else "SUPPLY"


GEN_PATH = _find_generator()
GEN_WARNING = ""
if GEN_PATH is not None:
    try:
        GEN = _load_generator(GEN_PATH)
        GEN_SOURCE = str(GEN_PATH)
    except Exception as exc:  # noqa: BLE001 - 生成器坏了也要能跑
        GEN = _BuiltinGenerator
        GEN_SOURCE = "内置快照"
        GEN_WARNING = ("生成器 %s 加载失败（%s），改用内置快照；"
                       "如需最新口径请检查该文件或设置 JAC_GEN_DICT" % (GEN_PATH, exc))
else:
    GEN = _BuiltinGenerator
    GEN_SOURCE = "内置快照"
    GEN_WARNING = ("未找到 %s，改用脚本内置的字典快照（常量一致，但不会自动跟随 "
                   "生成器更新）。把仓库的 tools/ 一并部署，或用 JAC_GEN_DICT 指定路径。"
                   % GEN_RELPATH.as_posix())

PARAM: tuple[str, ...] = tuple(GEN.PARAM)
AREACODE: dict[str, str] = dict(GEN.AREACODE)
METRIC_MAP: dict[str, tuple[str | None, str | None]] = dict(GEN.METRIC_MAP)
EQUIP_COLUMNS: list[tuple[str, str, str, str]] = list(GEN.EQUIP_COLUMNS)
EQUIP_TAGS: list[tuple[str, str, str]] = list(GEN.EQUIP_TAGS)
COLUMN_NAMES: tuple[str, ...] = tuple(c[0] for c in EQUIP_COLUMNS)
AREA_NAMES: dict[str, str] = {v: k for k, v in AREACODE.items()}


# ══════════════════════════════════════════════════════════════════════════
# 0. 日志：控制台 + 滚动文件
# ══════════════════════════════════════════════════════════════════════════
LOGGER_NAME = "jac.mqtt_ingest"
DEFAULT_LOG_FILE = ROOT / "logs" / "mqtt_to_tdengine.log"
AUTO_LOG_FILE = "auto"
_LOGGER: logging.Logger | None = None


class _MaxLevel(logging.Filter):
    """只放行 <= 指定级别的记录，用来把 INFO 送 stdout、ERROR 送 stderr。"""

    def __init__(self, level: int) -> None:
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno <= self.level


def setup_logging(
    log_file: str | Path | None,
    *,
    level: str = "INFO",
    max_bytes: int = 32 * 1024 * 1024,
    backups: int = 5,
) -> Path | None:
    """把 :func:`log` 的输出接到「控制台 + 滚动文件」，返回生效的日志路径。

    长期运行的采集进程**必须**写文件日志，原因有两个：

    1. ``nohup``/supervisor 的 stdout 如果没人读取，管道缓冲区写满后
       ``print`` 会阻塞——表现就是「跑几小时突然不动了」；
    2. 每分钟的统计只有落到文件才能事后回溯（谁在什么时候掉速/丢包）。

    文件日志打不开时不能拖垮采集，自动退回只打控制台。
    """
    global _LOGGER
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | pid=%(process)d tid=%(threadName)s | "
        "%(name)s | %(filename)s:%(funcName)s:%(lineno)d | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    out = logging.StreamHandler(sys.stdout)
    out.setFormatter(fmt)
    out.addFilter(_MaxLevel(logging.INFO))
    logger.addHandler(out)
    err = logging.StreamHandler(sys.stderr)
    err.setFormatter(fmt)
    err.setLevel(logging.WARNING)
    logger.addHandler(err)

    effective: Path | None = None
    daily = log_file is not None and str(log_file).strip().lower() == AUTO_LOG_FILE
    if daily:
        try:
            from core.logging_setup import DateNamedFileHandler

            retention = int(os.environ.get("JAC_LOG_RETENTION_DAYS", "30"))
            daily_dir = Path(os.environ.get("JAC_LOG_DIR") or (ROOT / "logs"))
            if not daily_dir.is_absolute():
                daily_dir = ROOT / daily_dir
            fh = DateNamedFileHandler(daily_dir, "mqtt", retention_days=retention)
            fh.setFormatter(fmt)
            logger.addHandler(fh)
            effective = fh.current_path or fh.path_for_now()
        except Exception as exc:  # pragma: no cover - 取决于部署环境的权限
            print("[warn] 按日日志初始化失败（%s），仅输出到控制台" % exc,
                  file=sys.stderr, flush=True)
    elif log_file:
        path = Path(log_file)
        if not path.is_absolute():
            path = ROOT / path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fh = logging.handlers.RotatingFileHandler(
                path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
            )
            fh.setFormatter(fmt)
            logger.addHandler(fh)
            effective = path
        except OSError as exc:  # pragma: no cover - 取决于部署环境的权限
            print("[warn] 日志文件不可写（%s），仅输出到控制台" % exc,
                  file=sys.stderr, flush=True)
    _LOGGER = logger
    logger.info("MQTT 采集日志已初始化 | file=%s level=%s", effective or "-", level)
    return effective


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def log(text: str, *, err: bool = False) -> None:
    """统一出口：配了 :func:`setup_logging` 走 logger（同时进文件），否则直接 print。"""
    if _LOGGER is not None:
        _LOGGER.log(logging.ERROR if err else logging.INFO, "%s", text)
        return
    print(f"[{now_text()}] {text}", file=sys.stderr if err else sys.stdout, flush=True)


# ══════════════════════════════════════════════════════════════════════════
# 1. 报文解码与解析（纯函数，离线可测）
# ══════════════════════════════════════════════════════════════════════════
def decode_payload(raw: bytes) -> tuple[str, bool]:
    """返回 ``(可打印文本, 是否成功解码)``。与 ``mqtt_sub.py`` 完全一致。"""
    for enc in ENCODINGS:
        try:
            return raw.decode(enc), True
        except UnicodeDecodeError:
            continue
    return raw.hex(" "), False


@dataclass(frozen=True)
class Sample:
    """一条测量样本：一个 ``sourcePath`` 在一个时刻的一个值。"""

    source_path: str
    ts_ms: int
    value: float
    unit: str


@dataclass
class ParseResult:
    samples: list[Sample]
    bad_value: int = 0
    bad_ts: int = 0
    scaled_ts: int = 0
    skipped_block: int = 0
    zero: int = 0


def _as_float(value: Any) -> float | None:
    """数值或数值字符串 → float；``bool`` 不算数值（JSON 里 true 不是测量值）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _norm_ts(value: Any) -> tuple[int, int]:
    """归一成毫秒。返回 ``(ts_ms, kind)``，kind: 0 正常 / 1 秒级 / 2 纳秒级 / -1 非法。"""
    num = _as_float(value)
    if num is None:
        return 0, -1
    if abs(num) < TS_SEC_LIMIT:
        return int(round(num * 1000)), 1
    if abs(num) > TS_NS_LIMIT:
        return int(round(num / 1_000_000)), 2
    return int(num), 0


def iter_blocks(doc: Any) -> Iterator[dict[str, Any]]:
    """从报文里取出 ``data`` 数组。``data`` 可能缺失、是单个对象、或直接就是数组。"""
    if isinstance(doc, list):
        for item in doc:
            if isinstance(item, dict):
                yield item
        return
    if not isinstance(doc, dict):
        return
    data = doc.get("data")
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                yield item
    elif isinstance(data, dict):
        yield data
    elif "sourcePath" in doc or "source_path" in doc or "values" in doc:
        yield doc          # 单块报文，没有 data 包装


def _block_values(block: dict[str, Any]) -> list[dict[str, Any]]:
    values = block.get("values")
    if isinstance(values, dict):
        return [values]
    if isinstance(values, list):
        return [v for v in values if isinstance(v, dict)]
    return []


def parse_message(raw: bytes | str | dict | list) -> ParseResult:
    """把一条 MQTT 报文解析成 :class:`Sample` 列表。

    兼容三种 payload 形态（现场都见过）::

        {"version":"1.0","data":[{"sourcePath":"...","processDataUnit":"rpm","values":[...]}]}
        [{"sourcePath":"...","values":[...]}]          # 裸数组
        {"sourcePath":"...","values":[...]}            # 单块，无 data 包装

    以及字段别名 ``timestamp|ts|time`` / ``value|v|val``。
    """
    out = ParseResult(samples=[])

    if isinstance(raw, (dict, list)):
        doc: Any = raw
    else:
        text, ok = decode_payload(raw.encode("utf-8") if isinstance(raw, str) else raw)
        if not ok:
            out.skipped_block += 1
            return out
        try:
            doc = json.loads(text.strip())
        except (ValueError, TypeError):
            out.skipped_block += 1
            return out

    for block in iter_blocks(doc):
        psid = block.get("psid")
        if psid not in (None, "", "objectresult"):
            out.skipped_block += 1
            continue
        default_path = str(block.get("sourcePath") or block.get("source_path") or "")
        unit = str(block.get("processDataUnit") or block.get("unit") or "")
        values = _block_values(block)
        if not values:
            out.skipped_block += 1
            continue

        for item in values:
            path = str(item.get("sourcePath") or item.get("source_path") or default_path)
            if not path:
                out.skipped_block += 1
                continue
            raw_ts = item.get("timestamp", item.get("ts", item.get("time")))
            ts_ms, kind = _norm_ts(raw_ts)
            if kind < 0:
                out.bad_ts += 1
                continue
            if kind:
                out.scaled_ts += 1
            value = _as_float(item.get("value", item.get("v", item.get("val"))))
            if value is None:
                out.bad_value += 1
                continue
            if value == 0:
                out.zero += 1  # 只统计，不丢弃（§8.5：0 是合法测量值）
            out.samples.append(
                Sample(
                    source_path=path,
                    ts_ms=ts_ms,
                    value=value,
                    unit=str(item.get("processDataUnit") or item.get("unit") or unit),
                )
            )
    return out


# ══════════════════════════════════════════════════════════════════════════
# 2. sourcePath 解析（设计文档 §7.1）
# ══════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class ParsedPath:
    """``sourcePath`` 的结构化结果。``kind`` 为 ``OK``/``D1``/``D2``/``D3``，其余是拒收。

    层级：``车间 / 工段(产线) / 系统 / 设备 / 测点``。``workshop`` 以前被丢掉，
    但统计日志要能定位到「哪个车间、哪条产线、哪台设备在动」，所以留着。
    """

    kind: str
    area_code: str = ""
    area_name: str = ""
    system_code: str = ""
    device_code: str = ""
    param: str = ""
    src_level: int = 2
    #: 源路径第 1 段（如「江淮涂装车间」）；D4/OTHER 可能为空
    workshop: str = ""


def parse_source_path(source_path: str) -> ParsedPath:
    """按 §7.1 七步解析路径。

    1. ``/`` 分割 + 逐段 trim；
    2. 剥末段 ``objectresult``（**必须先剥再数段数**，否则 D1/D2 全误判）；
    3. len=5 标准 / len=4 缺设备级(D3) / len=6 拆 D1 与 D2；
    4. len≤2 或工段不在白名单 → D4；
    5. len=6 且第 5 段是六测点之一 → D1（测点自嵌套，隔离）。

    ``sys1 == sys2`` 时折叠成单个 system（§7.1 步骤 3b），否则同一台物理设备会因
    写法不同裂成两张子表。
    """
    seg = [x.strip() for x in str(source_path).split("/")]
    if seg and seg[-1].lower() == "objectresult":
        seg = seg[:-1]
    n = len(seg)

    if n < 2 or seg[1] not in AREACODE:
        return ParsedPath(kind="D4", workshop=seg[0] if n >= 2 else "")
    area_code = AREACODE[seg[1]]
    area_name = seg[1]
    workshop = seg[0]

    if n == 4 and seg[3] in PARAM:                       # D3：缺设备级
        return ParsedPath("D3", area_code, area_name, seg[2], "@SYSTEM", seg[3], 0,
                          workshop=workshop)
    if n == 5 and seg[4] in PARAM:                       # 标准形态
        return ParsedPath("OK", area_code, area_name, seg[2], seg[3], seg[4], 2,
                          workshop=workshop)
    if n == 6 and seg[5] in PARAM and seg[4] in PARAM:   # D1：7 级嵌套
        return ParsedPath("D1", area_code, area_name, seg[2], seg[4], f"{seg[4]}/{seg[5]}", 2,
                          workshop=workshop)
    if n == 6 and seg[5] in PARAM:                       # D2：双系统
        system = seg[2] if seg[2] == seg[3] else f"{seg[2]}/{seg[3]}"
        return ParsedPath("D2", area_code, area_name, system, seg[4], seg[5], 1,
                          workshop=workshop)
    return ParsedPath(kind="OTHER")


QUARANTINE_REASON = {
    "D1": "D1_NESTED",
    "D4": "D4_TRUNCATED",
    "OTHER": "OTHER_UNPARSED",
    "STRICT": "D5_UNMAPPED",
    "UNMAPPED": "UNMAPPED_PARAM",
}


# ══════════════════════════════════════════════════════════════════════════
# 3. 设备注册表
# ══════════════════════════════════════════════════════════════════════════
@dataclass
class Route:
    """一次解析的落库路由。``reason`` 非空表示该样本应进隔离池。"""

    subtable: str = ""
    column: str = ""
    tags: list[Any] | None = None
    reason: str = ""
    created: bool = False


class Registry:
    """``physical_key -> 子表名/tags`` 的进程内注册表。

    **冲突检测的顺序很关键**：生成器的 ``subtable_name()`` 见到同名会追加 ``_2``，
    所以必须先按 ``physical_key`` 查命中，只有真正的新实例才调用它。反过来做，
    同一台设备每轮都会长出 ``d_xxx_2`` / ``d_xxx_3``。
    """

    def __init__(self, path: Path = REGISTRY_PATH, strict: bool = False) -> None:
        self.strict = strict
        self.taken: dict[str, str] = {}
        self.by_phys: dict[str, str] = {}
        self.tags_by_sub: dict[str, list[Any]] = {}
        self.created: list[str] = []
        self.loaded = 0
        self.warning = ""
        self._load(path)

    def _load(self, path: Path) -> None:
        if not path.is_file():
            self.warning = "注册表 %s 不存在，全部设备按命名规则推导" % path
            return
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.warning = "注册表读取失败（%s），全部设备按命名规则推导" % exc
            return
        items = doc.get("items") or {}
        for sub, item in items.items():
            tags = item.get("tags")
            if not isinstance(tags, list) or len(tags) != len(EQUIP_TAGS):
                continue
            phys = item.get("physical_key")
            if not phys:
                continue
            self.taken[sub] = str(phys)
            self.by_phys[str(phys)] = sub
            self.tags_by_sub[sub] = list(tags)
            self.loaded += 1

    def resolve(self, parsed: ParsedPath) -> Route:
        """``ParsedPath`` → :class:`Route`。"""
        if parsed.kind in QUARANTINE_REASON:
            return Route(reason=QUARANTINE_REASON[parsed.kind])

        column, _unit = METRIC_MAP.get(parsed.param, (None, None))
        if not column:  # D1 组合键、或未登记测点
            reason = "D1_NESTED" if "/" in parsed.param else "UNMAPPED_PARAM"
            return Route(reason=reason)

        phys = f"{parsed.area_code}|{parsed.system_code}|{parsed.device_code}"
        hit = self.by_phys.get(phys)
        if hit:
            return Route(subtable=hit, column=column, tags=self.tags_by_sub.get(hit))
        if self.strict:
            return Route(reason=QUARANTINE_REASON["STRICT"])

        sub = GEN.subtable_name(parsed.area_code, parsed.device_code, self.taken)
        tags = self._derive_tags(parsed)
        self.taken[sub] = phys
        self.by_phys[phys] = sub
        self.tags_by_sub[sub] = tags
        self.created.append(sub)
        return Route(subtable=sub, column=column, tags=tags, created=True)

    @staticmethod
    def _derive_tags(parsed: ParsedPath) -> list[Any]:
        """未注册设备的 9 个 tag，口径与 ``gen_tdengine_dictionary`` 一致。"""
        cls = GEN.device_class(parsed.device_code)
        dtype = GEN.device_type(parsed.device_code, cls)
        return [
            parsed.area_code,
            parsed.area_name,
            parsed.system_code,
            GEN.system_kind(parsed.area_code, parsed.area_name),
            parsed.device_code,
            parsed.device_code,   # 源清单没有真名，用编码占位（与离线字典同口径）
            dtype,
            cls,
            parsed.src_level,
        ]


# ══════════════════════════════════════════════════════════════════════════
# 4. TDengine REST 客户端
# ══════════════════════════════════════════════════════════════════════════
def sql_str(value: Any) -> str:
    """TDengine 字符串字面量（与 ``generate_data.py::_sql_str`` 同规则）。"""
    return "'%s'" % str(value).replace("\\", "\\\\").replace("'", "\\'")


def sql_num(value: Any) -> str:
    """数值字面量；``None`` → ``NULL``（**绝不写 0**）。"""
    if value is None:
        return "NULL"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return repr(float(value))


def sql_tag(value: Any) -> str:
    return sql_num(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
        else sql_str(value)


_TYPE_WIDTH = re.compile(r"(?:BINARY|NCHAR|VARCHAR)\s*\((\d+)\)", re.IGNORECASE)


def truncate_tag(value: Any, spec: str) -> Any:
    """按 tag 声明宽度截断字符串，避免 ``TAGS (... )`` 因超长被 TDengine 拒绝。"""
    if not isinstance(value, str):
        return value
    m = _TYPE_WIDTH.match(spec or "")
    if not m:
        return value
    return value[: int(m.group(1))]


def _ensure_shared_path() -> None:
    """把 ``skills/_shared`` 放进 ``sys.path``（poc_demo_data 下的脚本也要认环境）。"""
    shared = str(ROOT / "skills" / "_shared")
    if shared not in sys.path:
        sys.path.insert(0, shared)


def _db_config() -> dict[str, Any]:
    """合并后的 db_config：``config/db_config.json`` + ``config/env/{JAC_ENV}/``。"""
    _ensure_shared_path()
    try:
        import jac_env  # noqa: PLC0415

        return jac_env.load_config_json("db_config")
    except Exception:  # noqa: BLE001 —— 环境层不可用时退回只读基础文件
        try:
            return json.loads(DB_CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}


def bootstrap_env(explicit: str | None = None) -> str:
    """加载 ``.env.{env}`` / ``.env`` 并返回环境名（test / prod）。失败返回 test。"""
    _ensure_shared_path()
    try:
        import jac_env  # noqa: PLC0415
        import jac_paths  # noqa: PLC0415

        name = jac_paths.resolve_env(explicit)
        os.environ["JAC_ENV"] = name
        jac_env.load_env_profile(name)
        return name
    except Exception as exc:  # noqa: BLE001
        log(f"环境加载失败，按默认 test 继续：{exc}", err=True)
        return "test"


def _arg_value(argv: list[str], flag: str) -> str | None:
    """从原始 argv 里取 ``--flag X`` / ``--flag=X``（argparse 之前就要用）。"""
    for i, tok in enumerate(argv):
        if tok == flag and i + 1 < len(argv):
            return argv[i + 1]
        if tok.startswith(flag + "="):
            return tok.split("=", 1)[1]
    return None


def load_td_config() -> dict[str, Any]:
    """默认值 ← ``db_config.json``（含环境覆盖），再被 ``JAC_TDENGINE_*`` 环境变量覆盖。"""
    cfg = {
        "url": "http://127.0.0.1:6041",
        "user": "root",
        "password": "taosdata",
        "token": "",
        "database": SYSTEM_DB,
        "timeout_ms": 30000,
    }
    block = _db_config().get("tdengine") or {}
    if isinstance(block, dict):
        for key in cfg:
            if block.get(key) not in (None, ""):
                cfg[key] = block[key]
    env_map = {
        "url": "JAC_TDENGINE_URL",
        "user": "JAC_TDENGINE_USER",
        "password": "JAC_TDENGINE_PASSWORD",
        "token": "JAC_TDENGINE_TOKEN",
        "database": "JAC_TDENGINE_DATABASE",
        "timeout_ms": "JAC_TDENGINE_TIMEOUT_MS",
    }
    for key, env in env_map.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


class TdClient:
    """``/rest/sql`` 客户端。纯标准库，与 ``scripts/load_tdengine.py::post`` 同约定。"""

    def __init__(
        self,
        url: str,
        user: str,
        password: str,
        token: str,
        timeout: float,
        *,
        dry_run: bool = False,
        print_sql: bool = False,
    ) -> None:
        self.endpoint = url.rstrip("/") + "/rest/sql"
        self.user = user
        self.password = password
        self.token = token
        self.timeout = timeout
        self.dry_run = dry_run
        self.print_sql = print_sql
        self.sent = 0
        self.failed = 0

    def post(self, sql: str) -> tuple[int, int, list, str]:
        """发一条语句，返回 ``(code, rows, data, desc)``；``code=0`` 为成功。"""
        self.sent += 1
        if self.print_sql:
            log("SQL> " + " ".join(sql.split())[:400])
        if self.dry_run:
            return 0, 0, [], "dry-run"

        body = sql.encode("utf-8")
        req = urllib.request.Request(self.endpoint, data=body, method="POST")
        req.add_header("Content-Type", "text/plain; charset=utf-8")
        if self.token:
            req.add_header("Authorization", "Taosd " + self.token)
        else:
            raw = ("%s:%s" % (self.user, self.password)).encode("utf-8")
            req.add_header("Authorization", "Basic " + base64.b64encode(raw).decode("ascii"))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:      # 4xx/5xx 也带 JSON 错误体
            payload = exc.read().decode("utf-8", "replace")
        except urllib.error.URLError as exc:
            self.failed += 1
            return -1, 0, [], "连接失败: %s（检查 --td-url 与服务端 6041 端口）" % exc.reason

        try:
            doc = json.loads(payload)
        except ValueError:
            self.failed += 1
            return -1, 0, [], "响应不是 JSON: %s" % payload[:200]
        code = int(doc.get("code", -1))
        if code != 0:
            self.failed += 1
        return code, int(doc.get("rows", 0) or 0), doc.get("data") or [], str(doc.get("desc") or "")


# ══════════════════════════════════════════════════════════════════════════
# 5. 建库 / 建表
# ══════════════════════════════════════════════════════════════════════════
def database_ddl(database: str, vgroups: int) -> str:
    """照抄 ``00_create_ddl.sql`` 的 ``paint_ts`` 参数。"""
    return (
        "CREATE DATABASE IF NOT EXISTS %s PRECISION 'ms' DURATION 10 KEEP 365 "
        "VGROUPS %d BUFFER 128 CACHEMODEL 'last_row' CACHESIZE 2 COMP 2 "
        "WAL_LEVEL 1 REPLICA 1 MAXROWS 4096 MINROWS 100 STT_TRIGGER 4"
    ) % (database, vgroups)


def stable_ddl(database: str) -> str:
    cols = ", ".join("%s %s" % (name, typ) for name, typ, *_ in EQUIP_COLUMNS)
    tags = ", ".join("%s %s" % (name, typ) for name, typ, _ in EQUIP_TAGS)
    return "CREATE STABLE IF NOT EXISTS %s.%s (%s) TAGS (%s)" % (
        database, STABLE, cols, tags,
    )


def quarantine_ddl(database: str) -> str:
    return (
        "CREATE STABLE IF NOT EXISTS %s.st_src_quarantine ("
        "ts TIMESTAMP, raw_path NCHAR(512), reason BINARY(32), "
        "raw_value DOUBLE, raw_unit BINARY(16)) "
        "TAGS (area_code BINARY(24), device_code BINARY(48))"
    ) % database


def subtable_ddl(database: str, subtable: str, tags: Iterable[Any]) -> str:
    values = list(tags)
    cells = []
    for i, (name, spec, _desc) in enumerate(EQUIP_TAGS):
        raw = values[i] if i < len(values) else None
        cells.append(sql_tag(truncate_tag(raw, spec)))
    return "CREATE TABLE IF NOT EXISTS %s.%s USING %s.%s TAGS (%s)" % (
        database,
        subtable,
        database,
        STABLE,
        ", ".join(cells),
    )


class Bootstrap:
    """建库/建超级表/建子表的幂等包装。"""

    def __init__(self, client: TdClient, database: str, *, quarantine: bool = True) -> None:
        self.client = client
        self.database = database
        self.quarantine_enabled = quarantine
        self.tables: set[str] = set()
        self.quarantine_tables: set[str] = set()
        self.vgroups_note = ""

    def run(self) -> None:
        code, _rows, _data, desc = self.client.post(database_ddl(self.database, 8))
        if code == 954:  # 单节点沙箱 vnodes 不够（设计文档「落地坑」）
            self.vgroups_note = "VGROUPS 8 被拒（code=954），降级为 VGROUPS 1 重试"
            log("⚠ " + self.vgroups_note, err=True)
            code, _rows, _data, desc = self.client.post(database_ddl(self.database, 1))
        if code != 0:
            raise SystemExit("建库失败（code=%d %s）：%s" % (code, desc, self.database))

        code, _rows, _data, desc = self.client.post(stable_ddl(self.database))
        if code != 0:
            raise SystemExit("建超级表失败（code=%d %s）" % (code, desc))

        if self.quarantine_enabled:
            code, _rows, _data, desc = self.client.post(quarantine_ddl(self.database))
            if code != 0:
                log("⚠ 建隔离池 st_src_quarantine 失败（code=%d %s），已关闭隔离池写入"
                    % (code, desc), err=True)
                self.quarantine_enabled = False

    def ensure_subtable(self, subtable: str, tags: Iterable[Any]) -> None:
        if subtable in self.tables:
            return
        code, _rows, _data, desc = self.client.post(
            subtable_ddl(self.database, subtable, tags)
        )
        if code != 0:
            raise RuntimeError("建子表 %s 失败（code=%d %s）" % (subtable, code, desc))
        self.tables.add(subtable)

    def ensure_quarantine_table(self, area_code: str, device_code: str) -> str:
        """隔离池子表按 ``(area, device)`` 分一张，名字确定性可复现。"""
        crc = format(zlib.crc32(device_code.encode("utf-8")) & 0xFFFFFFFF, "08x")
        safe_area = re.sub(r"[^a-z0-9_]", "_", (area_code or "unknown").lower())
        name = "q_%s_%s" % (safe_area, crc)
        if name not in self.quarantine_tables:
            sql = "CREATE TABLE IF NOT EXISTS %s.%s USING %s.st_src_quarantine TAGS (%s)" % (
                self.database, name, self.database,
                ", ".join([sql_str(area_code or "UNKNOWN"), sql_str(device_code or "UNKNOWN")]),
            )
            code, _rows, _data, desc = self.client.post(sql)
            if code != 0:
                log("⚠ 建隔离子表 %s 失败（code=%d %s）" % (name, code, desc), err=True)
                self.quarantine_enabled = False
                return ""
            self.quarantine_tables.add(name)
        return name

    def check_schema(self) -> None:
        """对已存在的超级表做一次列名核对，避免"表是别人建的、列对不上"的静默失败。"""
        code, _rows, data, desc = self.client.post("DESCRIBE %s.%s" % (self.database, STABLE))
        if code != 0:
            log("⚠ 无法 DESCRIBE %s.%s（code=%d %s），跳过列核对"
                % (self.database, STABLE, code, desc), err=True)
            return
        have = {str(row[0]).lower() for row in data if row}
        missing = [c for c in COLUMN_NAMES if c not in have]
        if missing:
            raise SystemExit(
                "超级表 %s.%s 缺少列 %s —— 现有表结构与本脚本不一致，"
                "换个库名（--td-database）或先迁移表结构。"
                % (self.database, STABLE, ", ".join(missing))
            )


# ══════════════════════════════════════════════════════════════════════════
# 6. 宽表合并缓冲
# ══════════════════════════════════════════════════════════════════════════
class PendingBuffer:
    """``(子表, ts) -> {列: 值}`` 的合并缓冲。

    这是整个脚本的核心。``st_equip_metric`` 是**宽表**，而一条 MQTT 报文只带
    一个测点；TDengine 对同一 ``(子表, ts)`` 的写入是**整行覆盖**（§8.3）。
    若 6 个测点分 6 条报文各写一行，后面的会把前面的列清成 NULL。
    所以在 flush 窗口内先把同 ``(子表, ts)`` 的列合并起来，落库时一次写全 11 列。
    """

    def __init__(self) -> None:
        self.rows: dict[tuple[str, int], dict[str, float]] = {}
        self.params: dict[tuple[str, int], set[str]] = {}

    def add(self, subtable: str, ts_ms: int, column: str, value: float, param: str) -> None:
        key = (subtable, ts_ms)
        row = self.rows.get(key)
        if row is None:
            row = self.rows[key] = {}
            self.params[key] = set()
        row[column] = value
        self.params[key].add(param)

    def __len__(self) -> int:
        return len(self.rows)

    def drain(self, limit: int | None = None) -> tuple[dict[str, list[tuple[int, dict[str, float]]]], dict]:
        """按子表分组并按 ``ts`` 升序返回，同时清空缓冲。

        ``limit`` 只取前 N 行（其余留在缓冲里下次再写）：一次 flush 的耗时
        必须可控，否则积压几十万行时一次 flush 会把写线程锁死几十秒，
        表现为「卡住」。
        """
        if limit is None or limit < 0 or len(self.rows) <= limit:
            keys = list(self.rows)
        else:
            keys = list(itertools.islice(self.rows, limit))
        grouped: dict[str, list[tuple[int, dict[str, float]]]] = {}
        params: dict[tuple[str, int], set[str]] = {}
        for key in keys:
            sub, ts_ms = key
            grouped.setdefault(sub, []).append((ts_ms, self.rows.pop(key)))
            params[key] = self.params.pop(key, set())
        for rows in grouped.values():
            rows.sort(key=lambda item: item[0])
        return grouped, params


def build_row(
    ts_ms: int,
    values: dict[str, float],
    params: set[str],
    *,
    derive_run_state: bool = True,
    inherited_run_state: int | None = None,
) -> str:
    """把合并后的行渲染成 11 列的 ``VALUES`` 元组。

    缺失列写 ``NULL``（**不是 0**，否则 AVG 会被稀释）；
    ``quality=2`` 当且仅当该行含语义待确认的 ``轴承`` 测点（§7.3）。

    ``run_state`` 入库契约：同一 ``(subtable, ts)`` 合并后，只要含 speed/current
    就用它们推导；如果该时刻只有温度/振动等测点，则继承最近一次已知状态
    （``inherited_run_state``，由 Ingestor 按 5 分钟窗口传入）；仍未知才写 NULL。
    """
    speed = values.get("speed_rpm")
    current = values.get("current_a")
    if not derive_run_state:
        run_state = None
    elif speed is not None or current is not None:
        run_state = 1 if (speed or 0) > 0 or (current or 0) > 0 else 0
    elif inherited_run_state in (0, 1):
        run_state = int(inherited_run_state)
    else:
        run_state = None
    quality = 2 if "轴承" in params else 0

    cells = [str(ts_ms)]
    for name in COLUMN_NAMES[1:]:
        if name == "run_state":
            cells.append(sql_num(run_state))
        elif name == "quality":
            cells.append(str(quality))
        elif name == "bearing_temp_c":
            # 源清单没有这个测点，本项目是靠 generate_data 合成的；
            # 实时链路不伪造数据，一律 NULL（列保留给离线回灌）。
            cells.append("NULL")
        elif name == "voltage_v":
            cells.append("NULL")
        else:
            cells.append(sql_num(values.get(name)))
    return "(" + ",".join(cells) + ")"


# ══════════════════════════════════════════════════════════════════════════
# 7. 统计
# ══════════════════════════════════════════════════════════════════════════
def _bump_bucket(mapping: dict[str, int], key: str, cap: int) -> None:
    """带容量上限的计数。

    现场 ``sourcePath`` 是外部输入：拼错/截断的路径会生成大量一次性设备名，
    无条件往字典里塞的话跑一周能把内存吃掉；超上限后统一归到「（其他）」。
    """
    if key not in mapping and len(mapping) >= cap:
        key = "（其他）"
    mapping[key] = mapping.get(key, 0) + 1


def _join_buckets(items: list[tuple[int, str]], top: int = 0) -> str:
    """``[(计数, 名字)]`` → ``"名字 计数 / 名字 计数"``（计数倒序，可只列前 N）。"""
    if not items:
        return "（无）"
    items = sorted(items, key=lambda item: (-item[0], item[1]))
    shown = items[:top] if top and top > 0 else items
    text = " / ".join("%s %d" % (name, count) for count, name in shown)
    if len(shown) < len(items):
        text += " …（共 %d 项，仅列前 %d）" % (len(items), len(shown))
    return text


def format_buckets(mapping: dict[str, int], top: int = 0) -> str:
    """累计口径的 ``{名字: 计数}`` → 单行文本。"""
    return _join_buckets([(int(count), name) for name, count in mapping.items()], top)


class Stats:
    def __init__(self) -> None:
        self.messages = 0
        self.blocks_skipped = 0
        self.samples = 0
        self.zero_samples = 0
        self.bad_value = 0
        self.bad_ts = 0
        self.scaled_ts = 0
        self.rows_buffered = 0
        self.rows_written = 0
        self.rows_dropped = 0
        self.sql_ok = 0
        self.sql_fail = 0
        self.quarantined = 0
        self.quarantine_dropped = 0
        self.created_tables: set[str] = set()
        self.path_kind: dict[str, int] = {}
        #: 测点（温度/振动/转速/…）级计数 —— 每分钟统计的核心指标
        self.param_counts: dict[str, int] = {}
        #: 层级计数：车间 → 产线(工段) → 设备，日志里用来定位
        #: 「哪个车间、哪条产线、哪台设备在动/没数据」
        self.workshop_counts: dict[str, int] = {}
        self.line_counts: dict[str, int] = {}
        self.device_counts: dict[str, int] = {}
        #: 收/写解耦：队列深度、峰值、队满丢弃
        self.queue_depth = 0
        self.queue_peak = 0
        self.queue_dropped = 0
        #: 写入耗时（ms），用来判断「慢」是慢在 SQL 还是慢在攒批
        self.flush_count = 0
        self.flush_ms_total = 0.0
        self.flush_ms_max = 0.0
        self.flush_rows_max = 0
        self.sql_ms_total = 0.0
        self.sql_ms_max = 0.0
        #: 熔断（TDengine 不可用时不再让重试拖住写线程）
        self.breaker_trips = 0
        self.breaker_dropped = 0
        self.started = time.monotonic()

    def bump(self, kind: str) -> None:
        self.path_kind[kind] = self.path_kind.get(kind, 0) + 1

    def bump_param(self, param: str, n: int = 1) -> None:
        self.param_counts[param] = self.param_counts.get(param, 0) + n

    def bump_dimension(self, parsed: ParsedPath) -> None:
        """车间 / 产线 / 设备 三级计数。

        与 :meth:`bump_param` 同口径（只算真正进了缓冲的样本），所以
        「测点合计 == 产线合计 == 设备合计」，对不上就说明有样本被丢了。

        产线展示名带工段码（``前处理电泳(ED01)``），因为工段码就是产线码；
        设备前面挂工段名，因为 ``device_code`` 不唯一（73 个码对应 100 个实例），
        只写设备名会把两条线上的同名设备混成一个。
        """
        workshop = parsed.workshop or "（未知车间）"
        area = parsed.area_name or "（未知工段）"
        line = "%s(%s)" % (area, parsed.area_code) if parsed.area_code else area
        device = parsed.device_code or "（未知设备）"
        _bump_bucket(self.workshop_counts, workshop, DIM_CAP_WORKSHOP)
        _bump_bucket(self.line_counts, line, DIM_CAP_LINE)
        _bump_bucket(self.device_counts, "%s/%s" % (area, device), DIM_CAP_DEVICE)

    def counter_snapshot(self) -> dict[str, float]:
        """所有单调计数器拍平成 ``key -> int``，供 :class:`MinuteReporter` 求增量。"""
        flat: dict[str, float] = {
            key: value
            for key, value in vars(self).items()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            and key != "started"
        }
        flat["created_tables"] = len(self.created_tables)
        for key, value in self.param_counts.items():
            flat["param." + key] = value
        for key, value in self.path_kind.items():
            flat["kind." + key] = value
        for key, value in self.workshop_counts.items():
            flat["workshop." + key] = value
        for key, value in self.line_counts.items():
            flat["line." + key] = value
        for key, value in self.device_counts.items():
            flat["dev." + key] = value
        return flat

    def as_dict(self) -> dict[str, Any]:
        elapsed = max(time.monotonic() - self.started, 1e-6)
        return {
            "messages": self.messages,
            "samples": self.samples,
            "zero_samples": self.zero_samples,
            "bad_value": self.bad_value,
            "bad_ts": self.bad_ts,
            "scaled_ts": self.scaled_ts,
            "blocks_skipped": self.blocks_skipped,
            "rows_buffered": self.rows_buffered,
            "rows_written": self.rows_written,
            "rows_dropped": self.rows_dropped,
            "sql_ok": self.sql_ok,
            "sql_fail": self.sql_fail,
            "quarantined": self.quarantined,
            "quarantine_dropped": self.quarantine_dropped,
            "created_tables": len(self.created_tables),
            "path_kind": dict(sorted(self.path_kind.items())),
            "param_counts": dict(sorted(self.param_counts.items())),
            "workshop_counts": dict(sorted(self.workshop_counts.items())),
            "line_counts": dict(sorted(self.line_counts.items())),
            "device_counts": dict(sorted(self.device_counts.items())),
            "queue_depth": self.queue_depth,
            "queue_peak": self.queue_peak,
            "queue_dropped": self.queue_dropped,
            "flush_count": self.flush_count,
            "flush_ms_avg": round(self.flush_ms_total / self.flush_count, 2)
            if self.flush_count else 0.0,
            "flush_ms_max": round(self.flush_ms_max, 2),
            "sql_ms_avg": round(self.sql_ms_total / max(self.sql_ok + self.sql_fail, 1), 2),
            "sql_ms_max": round(self.sql_ms_max, 2),
            "breaker_trips": self.breaker_trips,
            "breaker_dropped": self.breaker_dropped,
            "elapsed_s": round(elapsed, 3),
            "samples_per_s": round(self.samples / elapsed, 1),
        }


# ══════════════════════════════════════════════════════════════════════════
# 8. 入库引擎
# ══════════════════════════════════════════════════════════════════════════
class Ingestor:
    """把 ``SAMPLE`` 变成 TDengine 里的一行。线程安全（回调线程 vs 主循环线程）。"""

    def __init__(
        self,
        client: TdClient,
        boot: Bootstrap,
        registry: Registry,
        stats: Stats,
        *,
        quarantine: bool = True,
        derive_run_state: bool = True,
        max_buffer_rows: int = 500_000,
        max_rows_per_flush: int = 20_000,
        breaker_threshold: int = 5,
        breaker_cooldown: float = 20.0,
        dead_letter: str = "",
        quiet: bool = False,
    ) -> None:
        self.client = client
        self.boot = boot
        self.registry = registry
        self.stats = stats
        self.quarantine = quarantine
        self.derive_run_state = derive_run_state
        self.max_buffer_rows = max_buffer_rows
        self.max_rows_per_flush = max(1, max_rows_per_flush)
        self.breaker_threshold = breaker_threshold
        self.breaker_cooldown = breaker_cooldown
        self.dead_letter = dead_letter
        self.quiet = quiet
        self.buffer = PendingBuffer()
        self.quarantine_rows: list[tuple[str, int, str, float, str, str, str]] = []
        #: 每台设备最近一次已知的 (ts_ms, run_state)，用于温度/振动行继承状态
        self._last_run_state: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()
        self._dead_letter_fh = None
        self._fail_streak = 0
        self._breaker_until = 0.0
        self._breaker_logged = False

    # ---------------- 收 ----------------

    def feed(self, raw: bytes | str | dict | list) -> None:
        """解析一条报文并放进缓冲。"""
        result = parse_message(raw)
        self.stats.messages += 1
        self.stats.blocks_skipped += result.skipped_block
        self.stats.bad_value += result.bad_value
        self.stats.bad_ts += result.bad_ts
        self.stats.scaled_ts += result.scaled_ts
        self.stats.zero_samples += result.zero
        self.stats.samples += len(result.samples)
        if not result.samples:
            return

        with self._lock:
            for sample in result.samples:
                self._accept(sample)

    def _accept(self, sample: Sample) -> None:
        if len(self.buffer) >= self.max_buffer_rows:
            self.stats.rows_dropped += 1
            return
        parsed = parse_source_path(sample.source_path)
        self.stats.bump(parsed.kind)
        route = self.registry.resolve(parsed)

        if route.reason:
            self.stats.bump("Q_" + route.reason)
            self._quarantine(parsed, sample, route.reason)
            return

        if route.created:
            try:
                self.boot.ensure_subtable(route.subtable, route.tags or [])
            except (RuntimeError, SystemExit) as exc:
                self.stats.rows_dropped += 1
                log("✗ 新设备建表失败，样本丢弃：%s（%s）" % (route.subtable, exc), err=True)
                return
            self.stats.created_tables.add(route.subtable)
            if not self.quiet:
                log("＋ 新设备已注册：%s  (%s / %s)" % (
                    route.subtable, sample.source_path, route.tags))

        self.buffer.add(route.subtable, sample.ts_ms, route.column, sample.value, parsed.param)
        self.stats.rows_buffered += 1
        self.stats.bump_param(parsed.param)
        self.stats.bump_dimension(parsed)

    def _quarantine(self, parsed: ParsedPath, sample: Sample, reason: str) -> None:
        if not self.quarantine or not self.boot.quarantine_enabled:
            self.stats.quarantine_dropped += 1
            return
        if self.stats.quarantined >= QUARANTINE_MAX_PER_RUN:
            self.stats.quarantine_dropped += 1
            return
        self.quarantine_rows.append((
            parsed.area_code or "UNKNOWN",
            parsed.device_code or "UNKNOWN",
            sample.source_path,
            sample.ts_ms,
            reason,
            sample.value,
            sample.unit,
        ))
        self.stats.quarantined += 1

    # ---------------- 写 ----------------

    def should_flush(self) -> bool:
        return len(self.buffer) > 0

    # ---------------- 熔断 ----------------

    def _breaker_open(self) -> bool:
        return self._breaker_until > time.monotonic()

    def _note_result(self, code: int) -> None:
        """连接级失败连击到阈值就熔断；服务端有回应则清零。

        区分两者的理由：``code=534`` 这类是**语句/数据**问题，重试没用，但也不该
        把整条链路停掉；``code<0``（超时/连接拒绝）才是 TDengine 不可用，
        这时继续重试只会把写线程钉在 ``timeout`` 上。
        """
        if code >= 0:
            self._fail_streak = 0
            if self._breaker_logged:
                self._breaker_logged = False
                log("✓ TDengine 已恢复，熔断解除", err=True)
            return
        self._fail_streak += 1
        if self.breaker_threshold > 0 and self._fail_streak >= self.breaker_threshold:
            self._fail_streak = 0
            self._breaker_until = time.monotonic() + self.breaker_cooldown
            self.stats.breaker_trips += 1
            self._breaker_logged = True
            log("⚠ TDengine 连续失败，熔断 %.0f s：期间不发请求、不清缓冲"
                % self.breaker_cooldown, err=True)

    def flush(self, *, max_rows: int | None = None) -> int:
        """把缓冲写出去，返回本次成功落库的行数。

        ``max_rows`` 限制单次 flush 的行数（默认 ``self.max_rows_per_flush``）：
        积压几十万行时一次全发会把写线程锁死几十秒，表现就是「卡住」。
        熔断期间**不取缓冲**，数据留在内存等下一次机会，而不是直接丢掉。
        """
        if self._breaker_open():
            return 0
        budget = self.max_rows_per_flush if max_rows is None else max_rows
        with self._lock:
            grouped, params = self.buffer.drain(budget)
            quarantine_rows, self.quarantine_rows = self.quarantine_rows, []
        if not grouped and not quarantine_rows:
            return 0
        if self._breaker_open():  # drain 与上面那次检查之间刚打开的极窄窗口
            self.stats.breaker_dropped += sum(len(rows) for rows in grouped.values())
            return 0
        started = time.monotonic()
        before = self.stats.rows_written
        try:
            self._write_quarantine(quarantine_rows)
            if grouped:
                self._write_rows(grouped, params)
        finally:
            elapsed_ms = (time.monotonic() - started) * 1000.0
            written = self.stats.rows_written - before
            self.stats.flush_count += 1
            self.stats.flush_ms_total += elapsed_ms
            self.stats.flush_ms_max = max(self.stats.flush_ms_max, elapsed_ms)
            self.stats.flush_rows_max = max(self.stats.flush_rows_max, written)
        return written

    def _write_quarantine(self, rows: list[tuple]) -> None:
        if not rows:
            return
        grouped: dict[str, list[str]] = {}
        for area, device, path, ts, reason, value, unit in rows:
            sub = self.boot.ensure_quarantine_table(area, device)
            if not sub:
                continue
            grouped.setdefault(sub, []).append(
                "(%s,%s,%s,%s,%s)" % (
                    ts, sql_str(str(path)[:512]), sql_str(reason),
                    sql_num(value), sql_str(str(unit)[:16]),
                )
            )
        for sub, cells in grouped.items():
            for chunk in _chunks(cells, MAX_ROWS_PER_SUBTABLE):
                sql = "INSERT INTO %s.%s VALUES %s" % (self.boot.database, sub, " ".join(chunk))
                code, _r, _d, desc = self._post_with_retry(sql)
                if code != 0:
                    log("⚠ 隔离池写入失败（code=%d %s）" % (code, desc), err=True)

    def _write_rows(self, grouped: dict[str, list[tuple[int, dict[str, float]]]],
                    params: dict[tuple[str, int], set[str]]) -> None:
        segments: list[str] = []
        for sub in sorted(grouped):
            rows = grouped[sub]
            cells: list[str] = []
            prev_ts, prev_state = self._last_run_state.get(sub, (0, -1))
            for ts, values in rows:
                explicit = "speed_rpm" in values or "current_a" in values
                inherited: int | None = None
                if self.derive_run_state and explicit:
                    state = 1 if (
                        (values.get("speed_rpm") or 0) > 0
                        or (values.get("current_a") or 0) > 0
                    ) else 0
                    prev_ts, prev_state = ts, state
                elif (
                    self.derive_run_state
                    and prev_state in (0, 1)
                    and prev_ts > 0
                    and 0 <= ts - prev_ts <= RUN_STATE_INHERIT_MAX_GAP_MS
                ):
                    inherited = prev_state
                cells.append(build_row(
                    ts, values, params.get((sub, ts), set()),
                    derive_run_state=self.derive_run_state,
                    inherited_run_state=inherited,
                ))
            if self.derive_run_state and prev_state in (0, 1) and prev_ts > 0:
                self._last_run_state[sub] = (prev_ts, prev_state)
            for chunk in _chunks(cells, MAX_ROWS_PER_SUBTABLE):
                segments.append("INTO %s.%s VALUES %s" % (
                    self.boot.database, sub, " ".join(chunk)))
        self._send_segments(segments)

    def _send_segments(self, segments: list[str], depth: int = 0) -> None:
        """把 ``INTO ... VALUES ...`` 段拼成尽量少的 INSERT 语句发出去。

        一条多子表语句失败时，按子表拆成单表语句重发，定位到底是哪张表
        坏了（失败隔离）。收敛性由 "单表失败即死信" 保证，``depth`` 只是
        防御性上限，防止将来改坏逻辑后无限递归。
        """
        if not segments:
            return
        for group in pack_groups(segments):
            sql = render_statement(group)
            if self._send_statement(sql):
                self.stats.sql_ok += 1
                self.stats.rows_written += count_row_tuples(sql)
                continue
            if len(group) == 1:
                self.stats.sql_fail += 1
                self._dead_letter("单表语句失败", sql)
                continue
            if depth >= MAX_SPLIT_DEPTH:
                self.stats.sql_fail += 1
                self._dead_letter("拆分深度超限", sql)
                continue
            log("↻ %d 张子表的语句失败，拆成单表重试" % len(group), err=True)
            for seg in group:
                self._send_segments([seg], depth + 1)

    def _send_statement(self, sql: str) -> bool:
        code, _rows, _data, desc = self._post_with_retry(sql)
        if code == 0:
            return True
        if code == -2:  # 熔断跳过，计入丢弃但不刷屏
            self.stats.breaker_dropped += count_row_tuples(sql)
            return False
        log("✗ 写入失败（code=%d %s）%s" % (code, desc, " ".join(sql.split())[:200]),
            err=True)
        return False

    def _post_with_retry(self, sql: str) -> tuple[int, int, list, str]:
        last: tuple[int, int, list, str] = (-1, 0, [], "")
        for attempt in range(3):
            if self._breaker_open():
                return -2, 0, [], "熔断中（跳过请求）"
            started = time.monotonic()
            last = self.client.post(sql)
            cost_ms = (time.monotonic() - started) * 1000.0
            self.stats.sql_ms_total += cost_ms
            self.stats.sql_ms_max = max(self.stats.sql_ms_max, cost_ms)
            self._note_result(last[0])
            if last[0] == 0 or self.client.dry_run:
                return last
            if attempt < 2:
                time.sleep(0.5 * (2 ** attempt))
        return last

    def _dead_letter(self, reason: str, sql: str) -> None:
        if not self.dead_letter:
            return
        if self._dead_letter_fh is None:
            self._dead_letter_fh = open(self.dead_letter, "a", encoding="utf-8")
        record = {
            "at": datetime.now().isoformat(timespec="milliseconds"),
            "reason": reason,
            "sql": sql,
        }
        self._dead_letter_fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._dead_letter_fh.flush()

    def close(self) -> None:
        if self._dead_letter_fh is not None:
            self._dead_letter_fh.close()
            self._dead_letter_fh = None


def _chunks(items: list[str], size: int) -> Iterator[list[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def count_row_tuples(sql: str) -> int:
    """``INSERT ... VALUES (...) (...)`` 里数有多少个行元组（跳过字符串内的括号）。"""
    total = 0
    in_str = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == "'":
                in_str = False
        elif ch == "'":
            in_str = True
        elif ch == "(":
            total += 1
        i += 1
    return total


def pack_groups(segments: list[str]) -> list[list[str]]:
    """按 900 KB 或 100 张子表的上限把段分组，每组渲染成一条 INSERT。"""
    groups: list[list[str]] = []
    cur: list[str] = []
    size = len("INSERT ")
    for seg in segments:
        seg_bytes = len(seg.encode("utf-8")) + 2
        if cur and (size + seg_bytes > MAX_SQL_BYTES
                    or len(cur) >= MAX_SUBTABLES_PER_STMT):
            groups.append(cur)
            cur, size = [], len("INSERT ")
        cur.append(seg)
        size += seg_bytes
    if cur:
        groups.append(cur)
    return groups


def render_statement(group: list[str]) -> str:
    """把一组 ``INTO ...`` 段渲染成一条 TDengine 多表 INSERT。

    TDengine 的语法是 ``INSERT INTO t1 VALUES (..) t2 VALUES (..)``——
    **只有第一张表前面写 INTO**；每张表都写 INTO 会报
    ``code=534 syntax error ... (table_name is expected)``（3.4.2.8 实测）。
    """
    head = group[0]
    rest = [seg[len("INTO "):] if seg.upper().startswith("INTO ") else seg
            for seg in group[1:]]
    return " ".join(["INSERT " + head] + rest)


# ══════════════════════════════════════════════════════════════════════════
# 9. 写线程 + 每分钟统计
# ══════════════════════════════════════════════════════════════════════════
_EMPTY = object()


class WriterWorker:
    """``收(paho 线程) → 有界队列 → 写(本线程)``，把两件事彻底分开。

    为什么必须这么分：

    * paho 回调线程一旦被 ``urlopen(timeout=30)`` 卡住，MQTT 心跳/收包就一起停，
      broker 侧甚至会踢掉连接；
    * 反过来，写线程忙的时候 ``push()`` 只是 ``put_nowait``，微秒级返回。

    队列满时直接丢弃并计入 ``queue_dropped``——在回调线程里做任何阻塞等待
    都会把「TDengine 慢」放大成「MQTT 断线」。
    """

    def __init__(
        self,
        ingestor: Ingestor,
        *,
        queue_size: int = 200_000,
        flush_interval: float = 2.0,
        batch_max: int = 2_000,
        tick: float = 0.2,
    ) -> None:
        self.ingestor = ingestor
        self.flush_interval = max(0.1, flush_interval)
        self.batch_max = max(1, batch_max)
        self.tick = max(0.02, tick)
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=max(1, queue_size))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.consumed = 0

    # ---------------- 生产端（paho 回调 / 回放）----------------

    def push(self, payload: Any) -> bool:
        """永不阻塞。队列满返回 ``False`` 并计数。"""
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            self.ingestor.stats.queue_dropped += 1
            return False
        stats = self.ingestor.stats
        depth = self._queue.qsize()
        stats.queue_depth = depth
        if depth > stats.queue_peak:
            stats.queue_peak = depth
        return True

    def push_blocking(self, payload: Any, timeout: float = 120.0) -> bool:
        """回放用：队满时等一会儿再试（不是热路径，不必丢数据）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.push(payload):
                return True
            time.sleep(0.01)
        self.ingestor.stats.queue_dropped += 1
        return False

    # ---------------- 消费端 ----------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="td-writer", daemon=True)
        self._thread.start()

    def _consume(self, item: Any) -> None:
        self.ingestor.feed(item)
        self.consumed += 1

    def _drain_batch(self) -> None:
        for _ in range(self.batch_max):
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            self._consume(item)

    def _loop(self) -> None:
        last_flush = time.monotonic()
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=self.tick)
            except queue.Empty:
                item = _EMPTY
            if item is not _EMPTY:
                self._consume(item)
                self._drain_batch()
            self.ingestor.stats.queue_depth = self._queue.qsize()
            now = time.monotonic()
            if now - last_flush >= self.flush_interval:
                self._flush_once()
                last_flush = now

    def _flush_once(self) -> None:
        try:
            self.ingestor.flush()
        except Exception as exc:  # 写线程绝不能死——死了就再也不落库了
            log("✗ flush 异常（已隔离，线程继续）：%s: %s"
                % (type(exc).__name__, exc), err=True)

    def stop(self, *, drain: bool = True, timeout: float = 30.0) -> None:
        """先把队列排空（最多 ``timeout`` 秒），再停线程并做最后一次 flush。"""
        if self._thread is None:
            return
        deadline = time.monotonic() + max(0.0, timeout)
        if drain:
            while not self._queue.empty() and time.monotonic() < deadline:
                time.sleep(0.05)
        self._stop.set()
        self._thread.join(timeout=5.0)
        self._thread = None
        self.ingestor.stats.queue_depth = self._queue.qsize()
        self.ingestor.flush()


class MinuteReporter:
    """每 ``interval`` 秒输出一段统计（同时打到控制台与日志文件）。

    两个口径都会给出：

    * **本区间**（默认 60 s）——消费了多少、落库多少、各测点 / 各产线 / 各设备分别多少；
    * **累计**——从进程启动到现在。

    增量用 :meth:`Stats.counter_snapshot` 的快照相减得到，所以不需要在热路径
    上维护第二套计数器（避免给收包线程增加任何负担）。
    """

    def __init__(
        self,
        stats: Stats,
        *,
        interval: float = 60.0,
        ingestor: Ingestor | None = None,
        top_devices: int = DEFAULT_REPORT_TOP,
    ) -> None:
        self.stats = stats
        self.interval = max(1.0, interval)
        self.ingestor = ingestor
        self.top_devices = max(0, int(top_devices))
        self._prev = stats.counter_snapshot()
        self._last_at = time.monotonic()

    def tick(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        span = now - self._last_at
        if not force and span < self.interval:
            return False
        self.report(span)
        self._last_at = now
        self._prev = self.stats.counter_snapshot()
        return True

    def report(self, span: float | None = None) -> str:
        span = float(span if span is not None else self.interval)
        span = max(span, 1e-3)
        cur = self.stats.counter_snapshot()
        prev = self._prev

        def delta(key: str) -> int:
            return int(cur.get(key, 0) - prev.get(key, 0))

        def total(key: str) -> int:
            return int(cur.get(key, 0))

        params = []
        for key in cur:
            if not key.startswith("param."):
                continue
            d = delta(key)
            if d:
                params.append((d, key[6:]))
        param_text = _join_buckets(params)

        def buckets(prefix: str, top: int = 0) -> str:
            """某个层级（workshop./line./dev.）在本区间内的增量。"""
            items = []
            for key in cur:
                if not key.startswith(prefix):
                    continue
                d = delta(key)
                if d:
                    items.append((d, key[len(prefix):]))
            return _join_buckets(items, top)

        backlog = len(self.ingestor.buffer) if self.ingestor is not None else 0
        lines = [
            "── 最近 %.0f s ──" % max(1.0, span),
            "消费：消息 %d / 样本 %d（零值 %d）/ 坏值 %d | 队满丢弃 %d"
            % (delta("messages"), delta("samples"), delta("zero_samples"),
               delta("bad_value") + delta("bad_ts"), delta("queue_dropped")),
            "落库：行 %d | SQL ok %d fail %d | 合并后丢弃行 %d | 隔离 %d"
            % (delta("rows_written"), delta("sql_ok"), delta("sql_fail"),
               delta("rows_dropped"), delta("quarantined")),
            "速率：%.1f 消息/s | %.1f 样本/s | %.1f 行/s"
            % (delta("messages") / span, delta("samples") / span,
               delta("rows_written") / span),
            "测点：%s" % param_text,
            "车间：%s" % buckets("workshop."),
            "产线：%s" % buckets("line."),
            "设备：%s" % buckets("dev.", self.top_devices),
            "耗时：flush %d 次，峰 %.0f ms | SQL 均 %.1f ms / 峰 %.0f ms | 积压 %d 行（队列深度 %d，峰值 %d）"
            % (delta("flush_count"), self.stats.flush_ms_max,
               self.stats.sql_ms_total / max(self.stats.sql_ok + self.stats.sql_fail, 1),
               self.stats.sql_ms_max, backlog, total("queue_depth"), total("queue_peak")),
            "累计：消息 %d / 样本 %d / 写入 %d 行 / 建表 %d 张 / 熔断 %d 次 | 覆盖 %d 车间 / %d 产线 / %d 设备"
            % (total("messages"), total("samples"), total("rows_written"),
               total("created_tables"), total("breaker_trips"),
               len(self.stats.workshop_counts), len(self.stats.line_counts),
               len(self.stats.device_counts)),
        ]
        text = "\n".join(lines)
        log(text)
        return text


# ══════════════════════════════════════════════════════════════════════════
# 10. 抓包文本回放（不需要 broker）
# ══════════════════════════════════════════════════════════════════════════
def iter_json_payloads(text: str) -> Iterator[Any]:
    """从 ``mqtt_sub.py`` 的输出文本里扫出所有 JSON 对象。

    抓包文本形如::

        [2026-12-02 17:30:51.914] YUCE/bf57.../objectresult  qos=0  489B  #1
         { "version": "1.0", "data": [ ... ] }

    头部行不含 ``{``，所以直接对每个 ``{`` 尝试 ``raw_decode`` 即可，
    不需要写一个针对打印格式的正则（打印格式随时会改）。
    """
    decoder = json.JSONDecoder()
    i = 0
    n = len(text)
    while i < n:
        j = text.find("{", i)
        if j < 0:
            return
        try:
            obj, end = decoder.raw_decode(text, j)
        except ValueError:
            i = j + 1
            continue
        yield obj
        i = end


def replay_file(path: Path) -> Iterator[Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = text.replace("\x1b[200~", "").replace("[200~", "")
    yield from iter_json_payloads(text)


# ══════════════════════════════════════════════════════════════════════════
# 11. MQTT 订阅端（沿用 mqtt_sub.py 的连接/回调约定）
# ══════════════════════════════════════════════════════════════════════════
class MqttIngestor:
    def __init__(self, args: argparse.Namespace, ingestor: Ingestor,
                 worker: WriterWorker, reporter: MinuteReporter | None = None) -> None:
        if not PAHO_AVAILABLE:
            raise SystemExit("缺少依赖 paho-mqtt，请先执行：pip install paho-mqtt")
        self.args = args
        self.ingestor = ingestor
        self.worker = worker
        self.reporter = reporter
        self.topics = args.topic or ["YUCE/#"]
        self.received = 0
        self.retained = 0
        self._stop = False
        self._wake = threading.Event()

        client_id = args.client_id or "py-ing-%d" % (int(time.time() * 1000) % 1_000_000)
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

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        code = getattr(reason_code, "value", reason_code)
        if int(code) != 0:
            log("✗ MQTT 连接失败：%s" % reason_code, err=True)
            return
        if self.args.verbose:
            log("✓ 已连接 %s:%d" % (self.args.host, self.args.port), err=True)
        for topic in self.topics:
            client.subscribe(topic, qos=self.args.qos)
            if self.args.verbose:
                log("→ 订阅 %s (qos=%d)" % (topic, self.args.qos), err=True)

    def _on_disconnect(self, client, userdata, *args) -> None:
        if self._stop:
            return
        if self.args.verbose:
            log("断开连接，paho 将自动重连", err=True)

    def _on_message(self, client, userdata, msg) -> None:
        retained = bool(getattr(msg, "retain", False))
        if self.args.retain == "only" and not retained:
            return
        if self.args.retain == "no" and retained:
            return
        if retained:
            self.retained += 1
        self.received += 1
        # 关键：回调线程只做入队（微秒级），解析/建表/写库全在 td-writer 线程；
        # 即使 TDengine 卡 30 s，MQTT 心跳也照常走。
        self.worker.push(msg.payload)
        if self.args.limit and self.received >= self.args.limit:
            self.stop()

    def stop(self, *_args) -> None:
        if self._stop:
            return
        self._stop = True
        self._wake.set()
        try:
            self.client.disconnect()
            self.client.loop_stop()
        except Exception:  # pragma: no cover - 断开阶段的竞态无关紧要
            pass

    def run(self) -> int:
        self.worker.start()
        self.client.connect_async(self.args.host, self.args.port,
                                  keepalive=self.args.keepalive)
        self.client.loop_start()
        if self.args.verbose:
            log("开始接收 %s（Ctrl-C 退出）" % ", ".join(self.topics), err=True)

        deadline = time.monotonic() + self.args.timeout if self.args.timeout > 0 else 0.0
        try:
            while not self._stop:
                self._wake.wait(0.2)
                self._wake.clear()
                if self.reporter is not None:
                    self.reporter.tick()
                if deadline and time.monotonic() >= deadline:
                    break
        except KeyboardInterrupt:
            log("收到 Ctrl-C，落盘后退出。", err=True)
        finally:
            self.stop()
            # 先排空队列（回放/退出时不能丢最后一批），再最后 flush 一次
            self.worker.stop(drain=True, timeout=30.0)
            self.ingestor.flush()
        return 0


# ══════════════════════════════════════════════════════════════════════════
# 12. CLI
# ══════════════════════════════════════════════════════════════════════════
def build_parser() -> argparse.ArgumentParser:
    # add_help=False：让 -h 表示 host（与 mqttx / mqtt_sub.py 一致）
    p = argparse.ArgumentParser(
        description="MQTT → TDengine 实时入库（paint_ts.st_equip_metric）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        add_help=False,
    )
    p.add_argument("--help", action="help", help="显示本帮助")

    g = p.add_argument_group("MQTT")
    g.add_argument("-h", "--host", default="127.0.0.1", help="broker 地址")
    g.add_argument("-p", "--port", type=int, default=1883, help="broker 端口")
    g.add_argument("-t", "--topic", action="append", help="topic 过滤器，可重复指定")
    g.add_argument("-q", "--qos", type=int, choices=(0, 1, 2), default=0, help="订阅 QoS")
    g.add_argument("-u", "--username", default=os.environ.get("MQTT_USERNAME", ""),
                   help="用户名（默认取 MQTT_USERNAME；留空则匿名）")
    g.add_argument("-P", "--password", default=os.environ.get("MQTT_PASSWORD", ""),
                   help="MQTT 密码（默认取 MQTT_PASSWORD）")
    g.add_argument("-i", "--client-id", default="", help="clientId，留空自动生成")
    g.add_argument("-k", "--keepalive", type=int, default=60, help="心跳秒数")
    g.add_argument("--retain", choices=("all", "only", "no"), default="all",
                   help="all=全部入 / only=只入 retained / no=跳过 retained")

    g = p.add_argument_group("TDengine")
    td = load_td_config()
    g.add_argument("--td-url", default=str(td["url"]), help="REST 基地址")
    g.add_argument("--td-user", default=str(td["user"]), help="用户名")
    g.add_argument("--td-password", default=str(td["password"]), help="口令")
    g.add_argument("--td-token", default=str(td["token"]),
                   help="非空时改用 Authorization: Taosd <token>")
    g.add_argument("--td-database", default=str(td["database"]), help="目标库名")
    g.add_argument("--td-timeout", type=float, default=float(td["timeout_ms"]) / 1000.0,
                   help="单条 SQL 超时（秒）")

    g = p.add_argument_group("写入")
    g.add_argument("--flush-interval", type=float, default=5.0,
                   help="攒批间隔（秒）；同 (子表,ts) 的合并窗口就是这个值")
    g.add_argument("--max-buffer-rows", type=int, default=500_000,
                   help="内存缓冲行数上限，超过后新样本计入 rows_dropped")
    g.add_argument("--max-rows-per-flush", type=int, default=20_000,
                   help="单次 flush 最多写多少行（防止积压时一次写死写线程）")
    g.add_argument("--queue-size", type=int, default=200_000,
                   help="收→写队列深度；满了丢弃并计数（回调线程绝不阻塞）")
    g.add_argument("--worker-batch", type=int, default=2_000,
                   help="写线程一次从队列取多少条再去看是不是该 flush")
    g.add_argument("--breaker-threshold", type=int, default=5,
                   help="TDengine 连续多少次连接级失败后熔断（0=不熔断）")
    g.add_argument("--breaker-cooldown", type=float, default=20.0,
                   help="熔断后多少秒再试一次")
    g.add_argument("--strict-registry", action="store_true",
                   help="未注册设备不建表，落隔离池（设计文档 §7.1 第 8 步严格模式）")
    g.add_argument("--no-quarantine", action="store_true", help="不写隔离池，只计数")
    g.add_argument("--no-derive-run-state", action="store_true",
                   help="run_state 一律写 NULL（不根据 speed_rpm/current_a 推导）")
    g.add_argument("--dead-letter", default="", help="写失败的行追加到这个 JSONL 文件")

    g = p.add_argument_group("日志")
    g.add_argument("--log-file", default=AUTO_LOG_FILE,
                   help="日志文件（默认按日写 logs/mqtt-YYYYMMDD.log）；每 60 s 的统计也写这里")
    g.add_argument("--no-log-file", action="store_true", help="不写文件，只打控制台")
    g.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"),
                   help="日志级别")
    g.add_argument("--log-max-mb", type=int, default=32, help="单个日志文件上限（MB）")
    g.add_argument("--log-backups", type=int, default=5, help="滚动保留多少个历史文件")

    g = p.add_argument_group("运行")
    g.add_argument("--env", "-e", default=None,
                   help="运行环境 test / prod（默认取 JAC_ENV，否则 test）；决定读哪份 db_config")
    g.add_argument("--replay", default="", help="回放抓包文本（mqtt_sub.py 的输出），不连 broker")
    g.add_argument("--limit", type=int, default=0, help="收到 N 条消息后退出，0 表示不限")
    g.add_argument("--timeout", type=float, default=0.0, help="运行 N 秒后退出，0 表示一直跑")
    g.add_argument("--report-interval", type=float, default=60.0,
                   help="每 N 秒打印一次消费/落库/测点统计，0 表示不打印")
    g.add_argument("--report-top", type=int, default=DEFAULT_REPORT_TOP,
                   help="每分钟统计里最多列多少台设备（按样本数倒序，0=全列）")
    g.add_argument("--dry-run", action="store_true", help="不真发任何 SQL")
    g.add_argument("--print-sql", action="store_true", help="打印每条 SQL")
    g.add_argument("--stats-json", action="store_true", help="结束时输出 JSON 统计")
    g.add_argument("-v", "--verbose", action="store_true", help="打印连接/订阅诊断")
    g.add_argument("--quiet", action="store_true", help="不打印新设备注册等提示")
    return p


def print_stats(stats: Stats, *, as_json: bool) -> None:
    data = stats.as_dict()
    if as_json:
        print(json.dumps(data, ensure_ascii=False))
        return
    log("—— 统计 ——")
    log("消息 %d / 样本 %d（零值 %d，只计数不丢弃）/ 坏值 %d / 坏时间戳 %d / 秒级时间戳归一 %d"
        % (data["messages"], data["samples"], data["zero_samples"], data["bad_value"],
           data["bad_ts"], data["scaled_ts"]))
    log("缓冲 %d 行 / 已写 %d 行 / 丢弃 %d 行 / SQL ok=%d fail=%d"
        % (data["rows_buffered"], data["rows_written"], data["rows_dropped"],
           data["sql_ok"], data["sql_fail"]))
    log("隔离 %d 条 / 因上限丢弃 %d 条 / 新建子表 %d 张 / 路径分类 %s"
        % (data["quarantined"], data["quarantine_dropped"], data["created_tables"],
           data["path_kind"]))
    log("测点：%s" % (data["param_counts"] or "（无）"))
    log("车间：%s" % format_buckets(data["workshop_counts"]))
    log("产线：%s" % format_buckets(data["line_counts"]))
    log("设备：%s" % format_buckets(data["device_counts"], top=20))
    log("队列：深度 %d / 峰值 %d / 队满丢弃 %d"
        % (data["queue_depth"], data["queue_peak"], data["queue_dropped"]))
    log("耗时：flush %d 次（均 %.1f ms / 峰 %.0f ms）SQL 均 %.1f ms / 峰 %.0f ms / 熔断 %d 次"
        % (data["flush_count"], data["flush_ms_avg"], data["flush_ms_max"],
           data["sql_ms_avg"], data["sql_ms_max"], data["breaker_trips"]))
    log("用时 %.1f s（%.1f 样本/秒）" % (data["elapsed_s"], data["samples_per_s"]))


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    # --env 必须先于 build_parser：TDengine 默认值就是在那里从 db_config 读出来的。
    bootstrap_env(_arg_value(raw_argv, "--env"))
    args = build_parser().parse_args(argv)

    # 日志最先装：后面建库/建表失败也要能落到文件里
    log_path = setup_logging(
        None if args.no_log_file else args.log_file,
        level=args.log_level,
        max_bytes=max(1, args.log_max_mb) * 1024 * 1024,
        backups=max(0, args.log_backups),
    )

    for sig in (signal.SIGTERM,):
        signal.signal(sig, lambda *_: sys.exit(0))

    if GEN_WARNING:
        log("⚠ " + GEN_WARNING, err=True)

    stats = Stats()
    registry = Registry(strict=args.strict_registry)
    if registry.warning:
        log("⚠ " + registry.warning, err=True)

    client = TdClient(
        args.td_url, args.td_user, args.td_password, args.td_token, args.td_timeout,
        dry_run=args.dry_run, print_sql=args.print_sql,
    )
    boot = Bootstrap(client, args.td_database, quarantine=not args.no_quarantine)
    boot.run()
    if not args.dry_run:
        boot.check_schema()

    ingestor = Ingestor(
        client, boot, registry, stats,
        quarantine=not args.no_quarantine,
        derive_run_state=not args.no_derive_run_state,
        max_buffer_rows=args.max_buffer_rows,
        max_rows_per_flush=args.max_rows_per_flush,
        breaker_threshold=args.breaker_threshold,
        breaker_cooldown=args.breaker_cooldown,
        dead_letter=args.dead_letter,
        quiet=args.quiet,
    )
    worker = WriterWorker(
        ingestor,
        queue_size=args.queue_size,
        flush_interval=args.flush_interval,
        batch_max=args.worker_batch,
    )
    reporter = (MinuteReporter(stats, interval=args.report_interval, ingestor=ingestor,
                               top_devices=args.report_top)
                if args.report_interval > 0 else None)

    if args.verbose or not args.quiet:
        areas = {str(tags[0]) for tags in registry.tags_by_sub.values() if tags}
        log("字典：%s" % GEN_SOURCE)
        log("目标 %s.%s（注册表命中 %d 个物理实例 / %d 个工段产线）"
            % (args.td_database, STABLE, registry.loaded, len(areas)))
        log("写入：队列 %d / 缓冲 %d 行 / 单次 flush ≤ %d 行 / 攒批 %.1f s / 熔断 %d 次×%.0f s"
            % (args.queue_size, args.max_buffer_rows, args.max_rows_per_flush,
               args.flush_interval, args.breaker_threshold, args.breaker_cooldown))
        if reporter is not None:
            log("统计：每 %.0f s 输出 消费/落库/测点/车间/产线/设备（设备最多列 %d 台）"
                % (args.report_interval, args.report_top))
        if log_path:
            log("日志：%s（%d MB × %d 滚动）" % (log_path, args.log_max_mb, args.log_backups))
        if args.dry_run:
            log("dry-run：不会真发任何 SQL")

    try:
        if args.replay:
            path = Path(args.replay)
            if not path.is_file():
                raise SystemExit("回放文件不存在：%s" % args.replay)
            worker.start()
            count = 0
            for payload in replay_file(path):
                worker.push_blocking(payload)
                count += 1
                if args.limit and count >= args.limit:
                    break
                if reporter is not None:
                    reporter.tick()
            worker.stop(drain=True, timeout=120.0)
        else:
            MqttIngestor(args, ingestor, worker, reporter).run()
    finally:
        # 收尾：SIGTERM/Ctrl-C 也要走到这里，把队列写空、把最后一段统计落进日志
        ingestor.flush()
        ingestor.close()
        if reporter is not None:
            reporter.tick(force=True)
        print_stats(stats, as_json=args.stats_json)
    return 0 if stats.sql_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
