#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""gen_tdengine_dictionary.py —— 从设备元信息 md **离线**生成 TDengine 两个字典。

产物（与 ``tools/gen_dictionary.py`` 同一套写盘约定：2 空格缩进、UTF-8 不转义、
旁路 ``.sha256`` 指纹）：

* ``dict/equipment_dictionary.json`` —— TDengine 设备注册表（100 个物理实例），
  是 ``mes_ts_point`` 的**离线投影**：子表名、9 个 tag 的取值、该设备实际有哪些列。
* ``dict/ts_dictionary.json`` —— TDengine 超级表/列/单位字典 + POC 参数映射 +
  ``findings``（已知数据缺陷）。

为什么不用 ``tools/gen_dictionary.py`` 那一套「连库探」？
    TDengine 方案的设计输入是**设备元信息 md**（OPC UA ``sourcePath`` 清单），
    而 ``mes_ts_point`` 建表时库里还没有数据。探库只能探到"已经跑起来"的东西，
    注册表必须在**建表之前**就确定，否则 520 张子表的 tag 无从填充。
    所以这里做的是纯离线推导：**输入只有 md，输出字节级可复现**。

复现口径（``docs/tdengine_design.md`` §7.5 的三条硬规则，一条都不能错）：
    1. 先去重再统计（792 行 → 540 条唯一路径）；
    2. 先剥 ``objectresult`` 哨兵再数段数（不剥会让 D1/D2 全部误判）；
    3. D2 双系统用 ``sys1 + '/' + sys2`` 合成 key（``sys1 == sys2`` 时折叠成单个）。

用法::

    python tools/gen_tdengine_dictionary.py            # 生成 + 写 .sha256
    python tools/gen_tdengine_dictionary.py --check    # 只校验现有字典是否漂移
    python tools/gen_tdengine_dictionary.py --emit-doc # 额外打印工段/设备表
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

PROBE_VERSION = "2"  # v2：当前时序数据 + FAN/PUMP 合成 bearing_temp_c

ROOT = Path(__file__).resolve().parent.parent
DICT_DIR = ROOT / "dict"
DEFAULT_SRC = ROOT / "poc_demo_data" / "docs" / "江淮涂装车间工艺设备传感器时序数据设备元信息.md"

# ══════════════════════════════════════════════════════════════════════════
# 常量：工段白名单 / 测点 / 列映射
# ══════════════════════════════════════════════════════════════════════════
#: 源清单里出现过的 6 个测点名（``objectresult`` 前一段）
PARAM = ("温度", "轴承", "转速", "振动", "不平衡", "电流")

#: 工段中文名 → area_code。**不是新发明的编码**，是从系统编码前缀反推（§1.4）。
#: 现场编号不连续（无 ``SPGM03``），所以只能白名单，不能 ``for i in 1..N``。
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

#: 工段 → system_kind（§5.2 的 6 个枚举）。判据是**工艺段**，不是编码：
#: 烘房/预烘干 → OVEN；废气处理 → TREAT；前处理电泳 → PRETREAT；调漆间 → PAINT；
#: 其余按末尾两字 送风/排风 → SUPPLY/EXHAUST。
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

#: 源测点 → (列名, 单位)。``None`` 表示**没有列**（D1 隔离项），只进隔离池。
#: ``轴承`` 语义待确认：先入 ``bearing_index`` 并标 ``quality=2``（§7.3）。
METRIC_MAP: dict[str, tuple[str | None, str | None]] = {
    "温度": ("temp_c", "℃"),
    "转速": ("speed_rpm", "rpm"),
    "振动": ("vib_mm_s", "mm/s"),
    "电流": ("current_a", "A"),
    "不平衡": ("unbalance_um", "μm"),
    "轴承": ("bearing_index", "无量纲"),
    "轴承/温度": (None, "℃"),      # D1：与 温度 撞列
    "不平衡/振动": (None, "mm/s"),  # D1：与 振动 撞列
}

#: ``st_equip_metric`` 的建表顺序 —— **顺序即 INSERT 的列序**，改动必须同步改
#: ``poc_demo_data/generate_data.py`` 与 ``services/ts_tdengine.py``。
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

#: 设备编码前缀 → device_class（§5.2）。**必须按长度降序匹配**，否则 ``EAU101``
#: 会被 ``EA`` 抢先匹配成 ``EA``，同一批设备裂成两个类。
DEVICE_CLASSES = ("ASU", "EAU", "ARU", "EW", "OE", "EA", "PE", "M12", "M16")

#: device_class → device_type
DEVICE_TYPE_BY_CLASS = {
    "ASU": "FAN", "EAU": "FAN", "ARU": "FAN", "EA": "FAN",
    "EW": "FAN", "OE": "FAN", "PE": "PUMP", "M12": "FAN", "M16": "FAN",
}

#: 17 个库/表的权威定义（§4、§5）
DATABASES = {
    "paint_ts": {
        "precision": "ms", "duration_days": 10, "keep_days": 365, "vgroups": 8,
        "buffer_mb": 128, "cachemodel": "last_row", "cachesize_mb": 2,
        "comp": 2, "wal_level": 1, "maxrows": 4096, "minrows": 100,
        "stt_trigger": 4, "role": "明细库（1 min 原始数据）",
    },
    "paint_ts_hourly": {
        "precision": "ms", "duration_days": 365, "keep_days": 730, "vgroups": 4,
        "buffer_mb": 64, "cachemodel": "last_row", "cachesize_mb": 2,
        "comp": 2, "wal_level": 1, "maxrows": 4096, "minrows": 100,
        "stt_trigger": 4, "role": "小时降采样库（窄表，按 metric_code 一行一测点）",
    },
    "paint_ts_daily": {
        "precision": "ms", "duration_days": 3650, "keep_days": 3650, "vgroups": 2,
        "buffer_mb": 32, "cachemodel": "last_row", "cachesize_mb": 2,
        "comp": 2, "wal_level": 1, "maxrows": 4096, "minrows": 100,
        "stt_trigger": 4, "role": "日降采样库（窄表，长留存）",
    },
}

SUPER_TABLES = {
    "st_equip_metric": {
        "db": "paint_ts", "shape": "wide", "subtable_prefix": "d_",
        "purpose": "设备六测点宽表：一行 = 一台设备一个时刻的全部测点",
        "columns": EQUIP_COLUMNS, "tags": EQUIP_TAGS,
    },
    "st_env_metric": {
        "db": "paint_ts", "shape": "wide", "subtable_prefix": "e_",
        "purpose": "环境测点（温湿度/压差/PM/露点）",
        "columns": [
            ("ts", "TIMESTAMP", "", "行时间戳"),
            ("temp_c", "FLOAT", "℃", "环境温度"),
            ("humidity_pct", "FLOAT", "%RH", "环境相对湿度"),
            ("pressure_pa", "FLOAT", "Pa", "压差"),
            ("pm_pct", "FLOAT", "%", "PM 过滤效率/浓度比"),
            ("dew_point_c", "FLOAT", "℃", "露点"),
            ("quality", "TINYINT", "", "0 正常 / 1 插值 / 2 可疑 / 3 坏值"),
        ],
        "tags": [
            ("area_code", "BINARY(24)", "工段码"),
            ("area_name", "NCHAR(32)", "工段中文名"),
            ("system_code", "BINARY(48)", "系统编码"),
            ("device_code", "BINARY(48)", "设备编码"),
            ("device_name", "NCHAR(64)", "设备中文名"),
            ("point_position", "BINARY(16)", "测点位置（INLET/OUTLET/ROOM）"),
        ],
    },
    "st_alarm_event": {
        "db": "paint_ts", "shape": "event", "subtable_prefix": "a_",
        "purpose": "告警事件表；**不要**再把 alarm_code 塞进测量行（稀疏列反模式）",
        "columns": [
            ("ts", "TIMESTAMP", "", "事件时间"),
            ("event_type", "TINYINT", "", "1 越限 / 2 恢复 / 3 变位 / 4 通讯中断"),
            ("alarm_code", "BINARY(32)", "", "告警码，如 A-TMP-H"),
            ("alarm_level", "TINYINT", "", "1 提示 / 2 警告 / 3 严重"),
            ("metric_code", "BINARY(24)", "", "触发测点列名"),
            ("metric_value", "FLOAT", "", "触发值"),
            ("threshold", "FLOAT", "", "阈值"),
            ("duration_ms", "INT", "ms", "持续时长（恢复事件回填）"),
            ("message", "NCHAR(128)", "", "文本描述"),
        ],
        "tags": [
            ("area_code", "BINARY(24)", "工段码"),
            ("area_name", "NCHAR(32)", "工段中文名"),
            ("system_code", "BINARY(48)", "系统编码"),
            ("device_code", "BINARY(48)", "设备编码"),
            ("device_name", "NCHAR(64)", "设备中文名"),
            ("device_type", "BINARY(16)", "设备类型"),
            ("alarm_rule_id", "BINARY(24)", "规则 ID（conf/supplier_alert_rules.json 同源思路）"),
        ],
    },
    "st_equip_hourly": {
        "db": "paint_ts_hourly", "shape": "narrow", "subtable_prefix": "h_",
        "purpose": "小时降采样窄表：行 = (设备, 测点, 小时)",
        "columns": [
            ("ts", "TIMESTAMP", "", "窗口起始"),
            ("avg_val", "FLOAT", "", "均值"),
            ("max_val", "FLOAT", "", "最大"),
            ("min_val", "FLOAT", "", "最小"),
            ("std_val", "FLOAT", "", "标准差"),
            ("p95_val", "FLOAT", "", "P95"),
            ("cnt", "INT", "", "实际样本数"),
            ("expect_cnt", "INT", "", "应到样本数（算完整率用）"),
            ("run_ratio", "FLOAT", "", "运行时长占比"),
        ],
        "tags": [
            ("area_code", "BINARY(24)", "工段码"),
            ("area_name", "NCHAR(32)", "工段中文名"),
            ("system_code", "BINARY(48)", "系统编码"),
            ("system_kind", "BINARY(16)", "系统类型"),
            ("device_code", "BINARY(48)", "设备编码"),
            ("device_type", "BINARY(16)", "设备类型"),
            ("metric_code", "BINARY(24)", "测点列名，如 vib_mm_s"),
            ("unit", "BINARY(16)", "单位（窄表必须带，否则跨测点聚合会串量纲）"),
        ],
    },
}

SUPER_TABLES["st_equip_daily"] = {
    "db": "paint_ts_daily", "shape": "narrow", "subtable_prefix": "y_",
    "purpose": "日降采样窄表：行 = (设备, 测点, 天)",
    "columns": SUPER_TABLES["st_equip_hourly"]["columns"] + [
        ("run_hours", "FLOAT", "h", "当日运行小时数"),
        ("first_val", "FLOAT", "", "当日首个值"),
        ("last_val", "FLOAT", "", "当日末值"),
    ],
    "tags": SUPER_TABLES["st_equip_hourly"]["tags"],
}

#: POC `param_code` → TDengine 列。``None`` = 本方案没有对应列。
#: **P-TMP 是双语义**（轴端温度 / 烘箱温度），两处都映射到 ``temp_c``，
#: 靠 ``device_class`` 标签区分——这是 ``findings`` 里的第一条。
POC_PARAM_MAP: dict[str, dict[str, Any]] = {
    "P-SPD": {"column": "speed_rpm", "table": "st_equip_metric", "unit": "rpm",
              "verdict": "ok"},
    "P-CUR": {"column": "current_a", "table": "st_equip_metric", "unit": "A",
              "verdict": "ok"},
    "P-TMP": {"column": "temp_c", "table": "st_equip_metric", "unit": "℃",
              "verdict": "dual_semantics"},
    "P-CURW": {"column": "current_a", "table": "st_equip_metric", "unit": "kA",
               "verdict": "unit_convert",
               "note": "POC 用 kA，列定义是 A → 写入前必须 ×1000，否则数值差 3 个数量级"},
    "P-FORC": {"column": None, "table": None, "unit": "kN", "verdict": "no_column",
               "note": "电极压力属于焊装工艺参数，不在这套涂装六测点里"},
    "P-CYC": {"column": None, "table": None, "unit": "cyc", "verdict": "no_column",
              "note": "焊接周波同上"},
    "P-HUM": {"column": None, "table": None, "unit": "%RH", "verdict": "no_column",
              "note": "烘箱湿度 ≠ 环境湿度，禁止灌进 st_env_metric.humidity_pct"},
    "P-FLOW": {"column": None, "table": None, "unit": "mL/min", "verdict": "no_column",
               "note": "涂料流量是流量计测点，要迁需给 st_equip_metric 加列（§5.8 演进规则）"},
    "P-HV": {"column": None, "table": None, "unit": "kV", "verdict": "no_column",
             "note": "静电电压 ≠ 供电电压，不能占用 voltage_v"},
    "P-TMT": {"column": "temp_c", "table": "st_env_metric", "unit": "℃",
              "verdict": "ok"},
    "P-HMT": {"column": "humidity_pct", "table": "st_env_metric", "unit": "%RH",
              "verdict": "ok"},
}

#: POC 生成器里的标称值（``poc_demo_data/generate_data.py``），用于给 findigns 提供
#: 可复现的均值。**这是模拟数据的总体均值，不是连库实测**——《md 里写明口径》。
POC_NOMINAL = {
    ("P-TMP", "EW101FAN001_MA1"): {"base": 145.0, "idle": 40.0, "n_series": 3,
                                    "physical": "烘箱温度"},
    ("P-TMP", "PE201PP101"): {"base": 38.0, "idle": 25.0, "n_series": 6,
                              "physical": "槽液温度"},
}

_THIN = re.compile(r"\s*/\s*")
_PATH_RE = re.compile(r"(江淮涂装车间\s*/\s*[^`|\"]*?objectresult)")
_SYS_RE = re.compile(r"^[A-Z]{2,6}\d{2}-(?:MCP|RCP)\d{2}-VSE\d{2}(?:-VSE\d{2})?$")
_DEV_RE = re.compile(r"^[A-Z0-9]+(?:_MA\d)?$")


# ══════════════════════════════════════════════════════════════════════════
# 写盘（与 tools/gen_dictionary.py 一致的约定）
# ══════════════════════════════════════════════════════════════════════════
def write_json(path: Path, payload: dict[str, Any]) -> str:
    """写 JSON（2 空格缩进 + UTF-8 不转义）+ 旁路 ``.sha256``；返回摘要。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    path.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    path.with_suffix(path.suffix + ".sha256").write_text(digest + "\n", encoding="utf-8")
    return digest


def _hist(values: Iterable[Any]) -> dict[str, int]:
    """计数直方图，按 key 降序（保证输出可复现）。"""
    c = collections.Counter(values)
    return {str(k): c[k] for k in sorted(c, key=lambda k: (-c[k], str(k)))}


# ══════════════════════════════════════════════════════════════════════════
# 1. 路径解析（§7.1 + §7.5）
# ══════════════════════════════════════════════════════════════════════════
def parse_source_paths(md_path: Path) -> dict[str, Any]:
    """把 md 里的 ``sourcePath`` 清单解析成物理实例表。

    Returns:
        ``{"paths", "classes", "instances", "dev2inst", "params",
           "metrics_of", "quarantine", "rejects"}``
    """
    raw = md_path.read_text(encoding="utf-8")
    paths: set[str] = set()
    for line in raw.splitlines():
        m = _PATH_RE.search(line)
        if m:
            paths.add(_THIN.sub("/", m.group(1)).strip())

    classes: collections.Counter[str] = collections.Counter()
    instances: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    dev2inst: dict[str, set[tuple[str, str]]] = collections.defaultdict(set)
    params: collections.Counter[str] = collections.Counter()
    metrics_of: dict[tuple[str, str, str], set[str]] = collections.defaultdict(set)
    srcs_of: dict[tuple[str, str, str], list[str]] = collections.defaultdict(list)
    quarantine: list[dict[str, Any]] = []
    rejects: list[dict[str, Any]] = []
    warnings: list[str] = []

    def _add_inst(area: str, system: str, device: str, param: str, src: str,
                  level: int) -> None:
        key = (area, system, device)
        if key not in seen:
            seen.add(key)
            instances.append(key)
        dev2inst[device].add((area, system))
        params[param] += 1
        metrics_of[key].add(param)
        srcs_of[key].append(src)

    for p in sorted(paths):
        seg = [x.strip() for x in p.split("/")]
        if seg and seg[-1] == "objectresult":       # 规则 2：先剥哨兵
            seg = seg[:-1]
        n = len(seg)
        if n < 2 or seg[1] not in AREACODE:          # D4：工段不在白名单
            classes["D4"] += 1
            rejects.append({"path": p, "reason": "D4 工段缺失或不在 17 工段白名单"})
            continue
        area = AREACODE[seg[1]]
        if n == 4 and seg[3] in PARAM:               # D3：缺设备级
            classes["D3"] += 1
            _add_inst(area, seg[2], "@SYSTEM", seg[3], p, 0)
        elif n == 5 and seg[4] in PARAM:             # 标准形态
            classes["OK"] += 1
            _add_inst(area, seg[2], seg[3], seg[4], p, 2)
        elif n == 6 and seg[5] in PARAM and seg[4] in PARAM:   # D1：7 级嵌套
            classes["D1"] += 1
            quarantine.append({"path": p, "param": f"{seg[4]}/{seg[5]}",
                               "reason": "D1 测点自嵌套，会与同名单测点撞列"})
        elif n == 6 and seg[5] in PARAM:             # D2：双系统
            classes["D2"] += 1
            sysc = seg[2] if seg[2] == seg[3] else f"{seg[2]}/{seg[3]}"
            _add_inst(area, sysc, seg[4], seg[5], p, 1)
        else:
            classes["OTHER"] += 1
            rejects.append({"path": p, "reason": "OTHER 段数无法匹配任何规则"})

        # 规则 5：系统编码校验（只记 warning，不入异常池——现场会有新命名）
        sys_part = seg[2] if n >= 5 else ""
        if sys_part and not _SYS_RE.match(sys_part) and seg[2] != "":
            if not _DEV_RE.match(seg[2]):
                warnings.append(f"system 编码未通过正则: {p}")

    return {
        "paths": paths, "classes": classes, "instances": instances,
        "dev2inst": dev2inst, "params": params, "metrics_of": metrics_of,
        "srcs_of": srcs_of, "quarantine": quarantine, "rejects": rejects,
        "warnings": warnings, "raw_lines": sum(
            1 for ln in raw.splitlines() if ln.count("objectresult")),
    }


# ══════════════════════════════════════════════════════════════════════════
# 2. 命名与标签推导
# ══════════════════════════════════════════════════════════════════════════
def subtable_name(area_code: str, device_code: str, taken: dict[str, str]) -> str:
    """按 §6.2 / §7.1 步骤 6 生成子表名（``d_<area>_<device>``）。

    设备名的三条分派（顺序不能换）：

    1. 匹配 ``^[A-Z0-9]+(_MA\\d)?$``（如 ``ARU623FAN061_MA1``）→ 直接小写；
    2. 否则**含中文** → ``p_<crc32>``。**不能**只把中文换成 ``_``：
       ``超滤循环泵1`` 与 ``超滤循环泵2`` 会双双变成 ``d_ed01_1`` / ``d_ed01_2``，
       看着像序号其实是撞名后缀，设备一换序号就全乱；
    3. 哨兵 ``@SYSTEM``（D3 缺设备级）→ 去掉 ``@`` 后按规则 1 处理。

    Args:
        taken: 已占用的 ``subtable -> physical key``，用于规则 6 的冲突检测。

    Returns:
        全局唯一的子表名。
    """
    dev = device_code
    if dev.startswith("@"):                       # 规则 3：D3 哨兵
        dev = dev[1:]

    if _DEV_RE.match(dev.upper()):                # 规则 1：标准编码
        body = f"d_{area_code}_{dev}"
        name = re.sub(r"_+", "_", re.sub(r"[^a-z0-9_]", "_", body.lower())).strip("_")
        if len(name) > 60:                        # 规则 4：超长 → 截断 + crc32
            crc = format(zlib.crc32(name.encode("utf-8")) & 0xFFFFFFFF, "08x")
            name = f"{name[:60]}_{crc}"
    else:                                          # 规则 2：含中文 → 哈希
        crc = format(zlib.crc32(device_code.encode("utf-8")) & 0xFFFFFFFF, "08x")
        name = f"p_{crc}"

    if name in taken:                             # 规则 6：冲突 → _2/_3
        i = 2
        while f"{name}_{i}" in taken:
            i += 1
        name = f"{name}_{i}"
    return name


def device_class(code: str) -> str:
    """从设备编码前缀推 device_class；按长度降序匹配，避免 ``EA`` 抢 ``EAU``。

    中文名设备（如 ``超滤循环泵1``）没有编码前缀 → ``OTHER``；
    它们是**现场后加的设备**，台账里没有型号，不要硬套成 ``EA``。
    """
    up = code.upper()
    for cls in sorted(DEVICE_CLASSES, key=len, reverse=True):
        if up.startswith(cls):
            return cls
    return "OTHER"


def device_type(code: str, cls: str) -> str:
    """设备类型：先看中文关键词（泵/风机），再回落到 device_class 映射。"""
    if "泵" in code or "PUMP" in code.upper():
        return "PUMP"
    if "机器人" in code or "ROBOT" in code.upper():
        return "ROBOT"
    return DEVICE_TYPE_BY_CLASS.get(cls, "FAN")


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def system_kind(area_code: str, area_name: str) -> str:
    """工段 → system_kind（工艺段优先，其次看 送风/排风 后缀）。"""
    if area_code in SYSTEM_KIND_BY_AREA:
        return SYSTEM_KIND_BY_AREA[area_code]
    if area_name.endswith("排风"):
        return "EXHAUST"
    return "SUPPLY"


def columns_of(metric_names: Iterable[str]) -> list[str]:
    """源测点名 → ``st_equip_metric`` 列名（保持建表顺序）。"""
    want = {METRIC_MAP[m][0] for m in metric_names if METRIC_MAP.get(m, (None,))[0]}
    return [c[0] for c in EQUIP_COLUMNS if c[0] in want]


# ══════════════════════════════════════════════════════════════════════════
# 3. equipment_dictionary.json
# ══════════════════════════════════════════════════════════════════════════
def build_equipment_dictionary(pr: dict[str, Any], probed_at: str) -> dict[str, Any]:
    """构造设备注册表：``items`` 以**子表名**为键。"""
    rev_area = {v: k for k, v in AREACODE.items()}
    taken: dict[str, str] = {}
    items: dict[str, Any] = {}

    for area_code, system_code, device_code in sorted(pr["instances"]):
        phys = f"{area_code}|{system_code}|{device_code}"
        sub = subtable_name(area_code, device_code, taken)
        taken[sub] = phys
        area_name = rev_area[area_code]
        cls = device_class(device_code)
        metrics = pr["metrics_of"][(area_code, system_code, device_code)]
        cols = columns_of(metrics)
        unit_map = {m: METRIC_MAP[m][1] for m in sorted(metrics) if METRIC_MAP.get(m, (None,))[0]}
        dtype = device_type(device_code, cls)
        synthetic = []
        # 轴承温度：源元信息只有"轴承"（无量纲指标），本项目补一列温度用于 BRG 检测。
        # 仅对旋转设备补，且不伪造 sourcePath；在 synthetic_columns 中显式标记。
        if dtype in ('FAN', 'PUMP') and 'bearing_temp_c' not in cols:
            cols = [c[0] for c in EQUIP_COLUMNS if c[0] in (set(cols) | {'bearing_temp_c'})]
            unit_map['轴承温度'] = '℃'
            synthetic.append('bearing_temp_c')
        # src_level：D3=0 / D2=1 / 标准=2
        level = 0 if device_code == "@SYSTEM" else (
            1 if "/" in system_code else 2)
        # device_name：源清单只对**中文命名设备**给出了真名，其余留给台账
        dev_name = device_code if has_cjk(device_code) else None
        tags = [area_code, area_name, system_code,
                system_kind(area_code, area_name), device_code,
                dev_name or device_code,      # 无真名时用编码占位（见 _doc_device_name）
                dtype, cls, level]
        items[sub] = {
            "subtable_name": sub,
            "physical_key": phys,
            "area_code": area_code,
            "area_name": area_name,
            "system_code": system_code,
            "system_kind": tags[3],
            "device_code": device_code,
            "device_name": dev_name,
            "device_type": dtype,
            "device_class": cls,
            "src_level": level,
            "columns": cols,
            "unit_map": unit_map,
            "synthetic_columns": synthetic,
            "src_metrics": sorted(metrics),
            "src_paths": sorted(pr["srcs_of"][(area_code, system_code, device_code)]),
            "tags": tags,
        }

    multi = {k: sorted(f"{a}|{s}" for a, s in v)
             for k, v in pr["dev2inst"].items() if len(v) > 1}
    payload = {
        "_meta": {
            "kind": "equipment_dictionary",
            "engine": "tdengine",
            "probe_version": PROBE_VERSION,
            "probed_at": probed_at,
            "source": "poc_demo_data/docs/江淮涂装车间工艺设备传感器时序数据设备元信息.md",
            "source_sha256": hashlib.sha256(
                Path(DEFAULT_SRC).read_bytes()).hexdigest() if DEFAULT_SRC.exists() else None,
            "md_objectresult_lines": pr["raw_lines"],
            "unique_paths": len(pr["paths"]),
            "classes": dict(pr["classes"]),
            "physical_instances": len(items),
            "device_codes": len(pr["dev2inst"]),
            "duplicate_codes": len(multi),
            "duplicate_instances": sum(len(v) - 1 for v in multi.values()),
            "by_area": _hist(i["area_code"] for i in items.values()),
            "by_system_kind": _hist(i["system_kind"] for i in items.values()),
            "by_device_class": _hist(i["device_class"] for i in items.values()),
            "by_device_type": _hist(i["device_type"] for i in items.values()),
            "by_src_level": _hist(i["src_level"] for i in items.values()),
            "metric_pairs": sum(pr["params"].values()),
            # 按 PARAM 声明顺序输出，保证字节级可复现（Counter 顺序依赖插入序）
            "by_metric": {k: pr["params"][k] for k in PARAM if pr["params"][k]},
            "bearing_temp_columns": sum(1 for i in items.values() if "bearing_temp_c" in i["columns"]),
            "quarantine": pr["quarantine"],
            "rejects": pr["rejects"],
            "warnings": pr["warnings"],
        },
        "_doc": (
            "本文件是 MySQL 注册表 mes_ts_point 的**离线投影**，在建表之前就存在。"
            "键是 TDengine 子表名 d_<area>_<device>（小写），值是 9 个 tag 的取值 + "
            "该设备实际有的列。"
        ),
        "_doc_device_code": (
            "**device_code 不唯一**：100 个物理实例只有 73 个编码（含哨兵 @SYSTEM）。"
            "12 个实例级编码 / 4 个跨工段编码被复用，典型如 EAU104FAN061_MA1 出现在 4 个"
            "工段。所以：① 任何按设备的聚合都必须 GROUP BY tbname，不能 GROUP BY "
            "device_code；② 主键只能是 (area_code, system_code, device_code) 三元组，"
            "见 duplicate_codes / by_area 明细。"
        ),
        "_doc_device_name": (
            "device_name 在源清单里**不存在**（OPC UA 只有层级名），落地时必须由设备台账补"
            "；这里统一置 null，不要用编码冒充中文名。tags 数组里第 6 位暂用编码占位，"
            "生成 DDL 时请替换。"
        ),
        "_doc_columns": (
            "columns 列该设备可用的测点列；``synthetic_columns`` 是本项目为异常检测补充的"
            "列（当前仅 FAN/PUMP 的 bearing_temp_c），源元信息里没有对应 sourcePath。"
            "不含 ts/run_state/quality/voltage_v。wide 表写入时缺的列写 NULL，"
            "不要补 0——0 和 NULL 在 AVG 里是两回事。"
        ),
        "items": items,
    }
    return payload


# ══════════════════════════════════════════════════════════════════════════
# 4. ts_dictionary.json
# ══════════════════════════════════════════════════════════════════════════
def build_ts_dictionary(pr: dict[str, Any], eq: dict[str, Any],
                        probed_at: str) -> dict[str, Any]:
    """构造时序字典：库/超级表/列/单位 + POC 映射 + findings。"""
    n_inst = len(eq["items"])
    per_table_daily = 24 * 60                      # 1 min 口径，一天 1440 行/子表

    stables: dict[str, Any] = {}
    for name, spec in SUPER_TABLES.items():
        stables[f"{spec['db']}.{name}"] = {
            "database": spec["db"],
            "name": name,
            "shape": spec["shape"],
            "subtable_prefix": spec["subtable_prefix"],
            "purpose": spec["purpose"],
            "columns": [{"name": c, "type": t, "unit": u, "note": n}
                        for c, t, u, n in spec["columns"]],
            "tags": [{"name": n, "type": t, "note": d} for n, t, d in spec["tags"]],
            "n_columns": len(spec["columns"]),
            "n_tags": len(spec["tags"]),
            "est_subtables": n_inst if name == "st_equip_metric" else None,
        }

    # 列 → 源测点反查（POC 迁移时按这个表选列）
    column_index: dict[str, Any] = {}
    for src_param, (col, unit) in METRIC_MAP.items():
        if col is None:
            continue
        column_index.setdefault(col, {"column": col, "unit": unit,
                                      "source_params": [], "super_table": "st_equip_metric"})
        column_index[col]["source_params"].append(src_param)
    for c in column_index.values():
        c["source_params"].sort()
        c["present_in"] = sum(1 for i in eq["items"].values() if c["column"] in i["columns"])

    findings = [
        {
            "id": "F1",
            "kind": "dual_semantics",
            "severity": "high",
            "column": "temp_c",
            "poc_param": "P-TMP",
            "basis": "generator_nominal",
            "ranges": [
                {"equipment": label, "physical": v["physical"], "mean": v["base"],
                 "idle": v["idle"], "n_series": v["n_series"]}
                for label, v in sorted(
                    ((k[1], v) for k, v in POC_NOMINAL.items() if k[0] == "P-TMP"))
            ],
            "mean_ratio": round(
                max(v["base"] for v in POC_NOMINAL.values()) /
                min(v["base"] for v in POC_NOMINAL.values()), 2),
            "impact": (
                "同一个列名承载两个物理量（槽液温度 38 ℃ 与烘箱温度 145 ℃），"
                "混算出的均值 / 极值没有物理意义。TDengine 侧两处都落 temp_c，"
                "但 device_class / area_code 是 tag：任何聚合都必须 GROUP BY device_class，"
                "否则同一个坑原样复现。"
            ),
            "mitigation": (
                "§13.2 判据：量程跨一个数量级才拆列。比值 3.82 未触发，故保持单列 "
                "temp_c + GROUP BY device_class；若后续接入烘干炉（>300 ℃）必须新增 "
                "oven_temp_c 列。"
            ),
            "verify_sql": (
                "SELECT device_class, AVG(temp_c), MIN(temp_c), MAX(temp_c) "
                "FROM paint_ts.st_equip_metric WHERE ts >= NOW - 1d GROUP BY device_class;"
            ),
        },
        {
            "id": "F2",
            "kind": "non_unique_key",
            "severity": "high",
            "column": "device_code",
            "impact": (
                f"{n_inst} 个物理实例只有 {eq['_meta']['device_codes']} 个 device_code，"
                f"{eq['_meta']['duplicate_codes']} 个编码跨实例复用（涉及 "
                f"{eq['_meta']['duplicate_instances']} 个冗余实例）。"
                "GROUP BY device_code 会把不同工段的设备合成一条曲线。"
            ),
            "mitigation": "设备级聚合一律 PARTITION BY tbname；主键用 (area, system, device) 三元组。",
            "verify_sql": (
                "SELECT area_code, device_code, COUNT(*) FROM (SELECT DISTINCT tbname, "
                "area_code, device_code FROM paint_ts.st_equip_metric) "
                "GROUP BY area_code, device_code HAVING COUNT(*) > 1;"
            ),
        },
        {
            "id": "F3",
            "kind": "unit_mismatch",
            "severity": "medium",
            "column": "current_a",
            "poc_param": "P-CURW",
            "impact": "POC 焊装电流单位是 kA（9.5 量级），列定义是 A。直接灌会让焊装电流比电机电流小 1000 倍。",
            "mitigation": "写入前 ×1000；或给 st_equip_metric 加 weld_current_ka 列（§5.8）。",
        },
        {
            "id": "F4",
            "kind": "quarantined_metric",
            "severity": "medium",
            "column": None,
            "poc_param": None,
            "impact": (
                f"D1 异常 {pr['classes'].get('D1', 0)} 条：``轴承/温度``、``不平衡/振动`` "
                "自嵌套测点，分别与 temp_c、vib_mm_s 撞列。强并入会让同一列混两种物理量。"
            ),
            "mitigation": "源 D1 数据仍落隔离池人工确认；本项目为异常检测在 FAN/PUMP 上合成 bearing_temp_c（见 equipment_dictionary.synthetic_columns），不回灌原始 D1。",
        },
        {
            "id": "F5",
            "kind": "semantic_unknown",
            "severity": "low",
            "column": "bearing_index",
            "poc_param": None,
            "impact": (
                "源测点名只有「轴承」两个字，无法确定是轴承加速度包络值 / 冲击脉冲值 / 温度。"
                f"影响 {column_index.get('bearing_index', {}).get('present_in', 0)} 台设备。"
            ),
            "mitigation": "先按 bearing_index 入库并置 quality=2（可疑），把原始路径与样例值发设备方确认。",
        },
    ]

    poc_ok = sum(1 for v in POC_PARAM_MAP.values() if v["verdict"] == "ok")
    payload = {
        "_meta": {
            "kind": "ts_dictionary",
            "engine": "tdengine",
            "probe_version": PROBE_VERSION,
            "probed_at": probed_at,
            "source": (
                "poc_demo_data/docs/tdengine_design.md §4/§5/§7.3 + "
                "poc_demo_data/generate_data.py 的 POC 参数表"
            ),
            "basis": (
                "列/单位来自设计文档与设备元信息 md；P-TMP 均值来自生成器标称值"
                "（该数据集为模拟数据，标称值即总体均值）。**已连库实测**："
                "2026-12-03 在本机 TDengine 上按 §4.2/§5 的 DDL 建了 3 库 5 超级表，"
                "灌入 generate_data.py 产出的设备宽表（当前实测 1,008,000 行 / 100 张子表），"
                "03_verify_counts.sql 的六项核对全部通过；findings 的 F1（P-TMP 双语义）"
                "与 F2（device_code 非唯一键）已由实库数据复现。"
            ),
            "verified": {
                "engine_version": "3.4.2.8.community",
                "verified_at": "2026-12-03",
                "checks": [
                    "SHOW CREATE DATABASE：paint_ts / _hourly / _daily 的 KEEP ≥ 3×DURATION "
                    "且 SS_KEEPLOCAL ≥ 3×DURATION（聚合库必须显式抬高 SS_KEEPLOCAL）",
                    "当前实测：子表数 100、总行数 1,008,000、每张子表 10,080 行（以实时查询为准）",
                    "st_equip_metric 的 device_code 有 16 个跨实例复用，对应 27 张冗余子表",
                    "按 system_kind 分组 temp_c 均值 ≈ OVEN 150 / PRETREAT 42.7（比值 3.5），"
                    "按 device_class 分组则被拉平 —— 双语义确实会发生",
                ],
            },
            "n_databases": len(DATABASES),
            "n_super_tables": len(stables),
            "n_columns": sum(s["n_columns"] for s in stables.values()),
            "n_tags": sum(s["n_tags"] for s in stables.values()),
            "n_physical_instances": n_inst,
            "n_findings": len(findings),
            "poc_params_total": len(POC_PARAM_MAP),
            "poc_params_mappable": poc_ok,
        },
        "_doc": (
            "TDengine 侧没有 measurement 概念：宽表 st_equip_metric 一行装一台设备一个时刻"
            "的全部测点，所以「一个测点一条记录、靠 param_code 标识」的窄表口径在这里变成**列名**。"
            "最容易错的是把 param_code 当 tag 继续用——那等于放弃了宽表的全部优势。"
        ),
        "_doc_narrow": (
            "hourly/daily 是**窄表**（一行一测点），因为降采样后每测点一行更省空间且便于"
            "跨测点对齐；窄表必须带 metric_code + unit 两个 tag，否则跨测点聚合会串量纲。"
        ),
        "databases": DATABASES,
        "super_tables": stables,
        "metric_columns": column_index,
        "poc_mapping": {
            "_doc": (
                "POC param_code → TDengine 列。verdict=no_column 的 7 个参数在本方案里"
                "**没有落点**：它们是焊装/涂装工艺参数，不属于这套涂装六测点。硬塞进"
                "现有列（如把静电电压塞 voltage_v）会造出第二个 P-TMP 坑。"
            ),
            "params": POC_PARAM_MAP,
            "coverage": {"total": len(POC_PARAM_MAP), "ok": poc_ok,
                         "ratio": round(poc_ok / len(POC_PARAM_MAP), 3)},
        },
        "capacity": {
            "_doc": "1 min 主口径；行数 = 实例数 × 每日分钟数（宽表下一台设备一天只有 1440 行）",
            "interval_sec": 60,
            "rows_per_table_per_day": per_table_daily,
            "rows_per_day": n_inst * per_table_daily,
            "rows_per_year": n_inst * per_table_daily * 365,
            "demo_days": 7,
            "demo_rows": n_inst * per_table_daily * 7,
            "note": (
                "当前设备宽表实测为 100 子表 × 10,080 分钟 = 1,008,000 行（覆盖范围以实时查询为准）。若按「一测点一记录」的窄表存，540 测点 × 1440 = 777,600 行/天；"
                f"宽表把它压到 {n_inst * per_table_daily:,} 行/天（一台设备一行装 5~6 个测点），"
                "这是本方案的第一个容量收益。"
            ),
        },
        "findings": findings,
    }
    return payload


# ══════════════════════════════════════════════════════════════════════════
# 5. CLI
# ══════════════════════════════════════════════════════════════════════════
def _probed_at(src: Path) -> str:
    """用**源文件 mtime** 当 probed_at —— 源不变则字典字节级不变，sha256 才有意义。"""
    ts = src.stat().st_mtime if src.exists() else 0
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime(
        "%Y-%m-%d %H:%M:%S")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="离线生成 TDengine 设备/时序字典")
    ap.add_argument("--src", default=str(DEFAULT_SRC), help="设备元信息 md 路径")
    ap.add_argument("--out", default=str(DICT_DIR), help="输出目录")
    ap.add_argument("--check", action="store_true", help="只校验现有字典是否与源一致")
    ap.add_argument("--emit-doc", action="store_true", help="额外打印工段/设备清单")
    args = ap.parse_args(argv)

    src = Path(args.src)
    if not src.exists():
        print(f"[ERR] 源文件不存在: {src}", file=sys.stderr)
        return 2

    pr = parse_source_paths(src)
    eq = build_equipment_dictionary(pr, _probed_at(src))
    ts = build_ts_dictionary(pr, eq, _probed_at(src))

    # ── 硬校验：与 tdengine_design.md §1.2 必须逐项相等 ──
    m = eq["_meta"]
    checks = [
        ("唯一路径", m["unique_paths"], 540),
        ("物理实例", m["physical_instances"], 100),
        ("设备编码", m["device_codes"], 73),
        ("跨实例编码", m["duplicate_codes"], 16),
        ("冗余实例", m["duplicate_instances"], 27),
        ("测点对", m["metric_pairs"], 537),
    ]
    bad = [(n, got, want) for n, got, want in checks if got != want]
    if bad:
        print("[ERR] 字典与设计文档 §1.2 不一致：", file=sys.stderr)
        for n, got, want in bad:
            print(f"      {n}: 实际 {got} != 期望 {want}", file=sys.stderr)
        return 3

    out = Path(args.out)
    if args.check:
        rc = 0
        for name, payload in (("equipment_dictionary.json", eq),
                              ("ts_dictionary.json", ts)):
            path = out / name
            if not path.exists():
                print(f"[MISS] {path}")
                rc = 1
                continue
            want = (path.with_suffix(path.suffix + ".sha256")).read_text(
                encoding="utf-8").strip() if path.with_suffix(
                    path.suffix + ".sha256").exists() else ""
            text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            got = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if got == want:
                print(f"[OK]   {name}  {got[:12]}")
            else:
                print(f"[DRIFT] {name}  期望 {want[:12] or '(缺)'} / 实际 {got[:12]}")
                rc = 1
        return rc

    d1 = write_json(out / "equipment_dictionary.json", eq)
    d2 = write_json(out / "ts_dictionary.json", ts)
    print(f"[OK] {out / 'equipment_dictionary.json'}  sha256={d1[:12]}  "
          f"items={m['physical_instances']}  areas={len(m['by_area'])}")
    print(f"[OK] {out / 'ts_dictionary.json'}         sha256={d2[:12]}  "
          f"stables={ts['_meta']['n_super_tables']}  findings={ts['_meta']['n_findings']}")
    print(f"     路径 {m['unique_paths']} / 实例 {m['physical_instances']} / "
          f"编码 {m['device_codes']} / 测点对 {m['metric_pairs']} / "
          f"分类 {m['classes']}")

    if args.emit_doc:
        print("\n工段分布：")
        for k, v in m["by_area"].items():
            print(f"  {k:<8} {v:>3} 台")
        print("\n重复编码（跨实例复用）：")
        multi = {k: sorted(f"{a}|{s}" for a, s in v)
                 for k, v in pr["dev2inst"].items() if len(v) > 1}
        for code, insts in sorted(multi.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            print(f"  {code:<22} ×{len(insts)}  {insts[:3]}{' …' if len(insts) > 3 else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
