---
name: cc-influxdb-skill
description: >
  长城汽车压铸车间时序数据库（InfluxDB 2.1.1）读写与分析技能。覆盖
  equipment_ts 单 measurement 长表（4 台设备 / 78 个点位 / 3 个 tag：
  deviceId、paramCode、dataType）、equipment_ts_reject 拒收审计表、
  1 分钟降采样表；提供连通性自检、Flux 查询、窗口聚合、series 枚举、
  bucket 管理与按范围删除。内置数据字典与 schema sha256 新鲜度校验，
  只读优先，写删必须二次确认。
license: MIT
compatibility: 需要 influxdb-client>=1.50.0 与 Python 3.8+；连接参数读 conf/ts_sink.json，token 支持 CC_INFLUXDB_TOKEN 环境变量覆盖；实测于 InfluxDB 2.1.1 OSS。
allowed-tools: Read Write Bash
metadata:
  domain: changcheng-diecast
  data-owner: 长城汽车压铸车间
  scripts: cc_influx_client, query_equipment_ts, manage_bucket, delete_data, gen_schema_doc
---

# 长城压铸时序库操作技能（cc-influxdb-skill）

## 技能概述

封装对长城压铸 InfluxDB 2.1.1 的全部数据操作。数据源是车间设备采集 CSV，
经 `mqtt_project/` 下的入库工具（`ingest_csv_to_tsdb`）双通道写入（直连 + MQTT 重放）。
入库与 schema 导出属于 ETL 侧，不在本技能目录内。

**最能救命的三个事实**（违反必然得出错误结论）：

1. 数据只有 **2026-08-01 一天**（208,527 个点，00:00:01 → 23:59:58）。
   不带时间窗的 `-24h` 一定空。
2. `dict/` 里的 `unit` / `lsl` / `usl` / `target` 为 null；实际规范限以
   `conf/cc_spec_limits.json` 为准（可能已有派生/试运行限）。
   **不得**给数值加单位、**不得**判定超标。
3. `equipment_status` / `equipment_alarm` 两张表**当前 0 行**。
   OEE 可用率、报警 Top-N、MTBF 一律不可算。

## 目录结构

```
cc-influxdb-skill/
├── SKILL.md                                # 本文件（Agent 入口）
├── requirements.txt
├── schema/
│   └── changcheng_diecast.json             # 机器可读 schema（派生投影，178 KB）
├── references/
│   ├── schema-changcheng_diecast.md        # 数据字典（生成物，313 行）
│   ├── schema-changcheng_diecast.md.sha256 # 新鲜度标记
│   ├── flux_cookbook.md                    # 2.1.1 可用 Flux 写法（实测）
│   └── gotchas.md                          # 踩坑清单（先看这个）
└── scripts/
    ├── cc_influx_client.py                 # 底层客户端 + Flux 模板（其余脚本都依赖它）
    ├── query_equipment_ts.py               # 业务查询：raw/agg/rollup/latest/series/schema
    ├── manage_bucket.py                    # bucket 列表/详情/创建/删除
    ├── delete_data.py                      # 按范围 + predicate 删除（默认 dry-run）
    └── gen_schema_doc.py                   # schema JSON → 数据字典 Markdown
```

## 适用场景 / 不适用场景

| 适用 | 不适用（请转对应技能） |
|---|---|
| 探查库里到底有什么、某点位有多少数据 | 判断某点位是否异常 → `cc-anomaly-detection` |
| 查原始值 / 窗口均值 / 最新值 / series 清单 | 找根因 → `cc-rca` |
| 查某个点位的历史时间范围与采样间隔 | 算 OEE / 节拍 → `cc-cycle-time` |
| 数据完整性核对（主表 + 拒收表对账） | 班次对比 → `cc-shift-analysis` |
| bucket 保留策略调整、按范围清理脏数据 | 算 Cpk → `cc-spc` |
| 数据字典查询（字段/含义/单位候选） | 压铸工艺知识 → `cc-diecast-domain` |

## 工作流

### 步骤 1 · 识别意图

先归到四类之一，再决定走哪条路：

| 意图 | 动作 |
|---|---|
| 要**事实**（有没有数据、多少行、什么范围） | 步骤 2 直接跑脚本 |
| 要**字典**（这字段啥意思、单位是什么） | 步骤 0 读参考文档 |
| 要**聚合/趋势** | 步骤 2 用 `agg`/`rollup`，不满意才步骤 3 动态生成 |
| 要**写入/删除/改保留策略** | 步骤 2 脚本 + 步骤 4 二次确认 |

### 步骤 0 · 先读数据字典（强制）

在做任何数值解释之前，**必须先读** `references/schema-changcheng_diecast.md`。
退一步至少读 `references/gotchas.md` 的 A 节速查表。

理由：这个库里 78 个点位有 53 个全天恒定、3 个全天无效、单位全缺、
锁模力点位的量纲明显是错的。不先读字典就会在错误前提上叠加一百行分析代码。

要用程序方式读字典（例如批量判定某点位能否做统计）：

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path("<项目根>/skills/_shared")))
from cc_dict import get_point, guard, require_point

p = get_point("SP-YZ-JQ0443", "PW_T_CYC")
g = guard(p)
if g["skip"]:
    print(f"不可用：{g['code']} / {g['reason']} / {g['hint']}")
```

### 步骤 2 · 优先用现成脚本

| 需求 | 命令 |
|---|---|
| 连通性 + 配置自检 | `python3 scripts/cc_influx_client.py --check` |
| 结构断言（3 tag / 字段 / 保留表） | `python3 scripts/query_equipment_ts.py schema` |
| 库内有哪些 measurement | `python3 scripts/cc_influx_client.py --measurements` |
| 数据时间范围与行数 | `python3 scripts/cc_influx_client.py --range` |
| 有哪些 series（点位数） | `python3 scripts/query_equipment_ts.py series` |
| 原始点 | `python3 scripts/query_equipment_ts.py raw --device <id> --param <code> --start <t> --stop <t>` |
| 原始点 + 附带 shift/batchId/arriveLagMs | 上面的加 `--with-fields` |
| 窗口聚合 | `python3 scripts/query_equipment_ts.py agg --param <code> --start <t> --stop <t> --window 1h` |
| 1 分钟降采样表 | `python3 scripts/query_equipment_ts.py rollup --param <code> --start <t> --stop <t>` |
| 最新有效值 | `python3 scripts/query_equipment_ts.py latest --start <t> --stop <t>` |
| bucket 列表 / 详情 | `python3 scripts/manage_bucket.py --list` / `--describe <name>` |
| 删除数据 | `python3 scripts/delete_data.py --device <id> --param <code> --start … --stop …`（先 dry-run） |

所有查询脚本支持 `--fmt md|csv|json`，`--out <path>` 落盘。
分析类产物默认写到 `tmp/skills_report/`。

### 步骤 3 · 动态生成 Flux（只读）

脚本覆盖不到时，**照抄 `references/flux_cookbook.md` 的骨架**，不要凭记忆写。

最低可用模板：

```flux
from(bucket: "changcheng_line_ts")
  |> range(start: 2026-08-01T00:00:00+08:00, stop: 2026-08-02T00:00:00+08:00)
  |> filter(fn: (r) => r._measurement == "equipment_ts"
                    and r.deviceId == "SP-YZ-JQ0443"
                    and r.paramCode == "PW_T_CYC"
                    and r._field == "paramValue")
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false, timeSrc: "_start")
```

四条不可省略的写法：

* `range()` 只传 RFC3339（传整数纳秒会**静默返回 0 行**）；
* 必带 `r._field == "paramValue"`（否则混入 string/int 字段，聚合直接 400）；
* `aggregateWindow` 带 `timeSrc: "_start"`；
* 跨 series 合并前先 `group()`，且只保留数值列。

临时执行可用：

```bash
python3 scripts/cc_influx_client.py --flux '<你的 Flux>'
```

生成 Python 脚本时，用 `cc_influx_client.open_client()` + `query_records()`，
**不要**自己拼 URL / header / token。

### 步骤 4 · 返回结果

结果必须带上下文，否则等于没查：

1. **范围**：时间窗、bucket、measurement、设备、点位；
2. **样本量**：行数 / 窗口数；
3. **可用性判定**：该点位 `valueMode` 是否为恒定/无效，`unit` 是否确认，
   是否落在降采样覆盖范围；
4. **诚实声明**：单位缺失就写「单位待确认」；没有 spec 就写「无量程依据，
   不做超标判定」。

**示例（正确）**：

> `SP-YZ-JQ0443 / PW_T_CYC`（循环时间，单位待确认）在 2026-08-01 共 1,440 点，
> 按小时均值 49.4–50.2 之间，全天波动 1.6%。该点位未纳入 1 分钟降采样表，
> 上述结果由原始表 `aggregateWindow(every:1h)` 得出。

**示例（错误，不要这样）**：

> 循环时间平均 49.6 秒，最大 50.2 秒，未超标，设备运行正常。
> *（错在：加了单位、拿 null 的 usl 判超标、把恒定点位的「无异常」当正常。）*

## 数据模型速查

| 项 | 值 |
|---|---|
| bucket | `changcheng_line_ts`（365 天）/ `changcheng_line_ts_1m`（1095 天） |
| 主表 | `equipment_ts`（单 measurement 长表） |
| tag | `deviceId` / `paramCode` / `dataType`（**只有这 3 个，不可增删**） |
| field | `paramValue`(float) / `batchId`(str) / `arriveLagMs`(int) / `shift`(str) |
| 拒收表 | `equipment_ts_reject`（tag: deviceId/paramCode/reason）4,320 行 |
| 降采样 | `equipment_ts_1m`，字段 `paramMean` / `sampleCount`，**仅 8 个高频 series** |
| 保留表 | `equipment_status` / `equipment_alarm`，schema 已定、**0 行** |
| 设备 | `SP-YZ-JQ0443` 布勒压铸机(59) / `SP-YZ-JQ0648` 加工中心(12) / `SP-YZ-JQ0774` 清洗机(4) / `SP-YZ-JQ0796` 拧紧机(3) |

行数对账：`208,527`（主表 paramValue）+ `4,320`（拒收）= `212,847`（源 CSV 行数 ✓）

## 安全与红线

| 项 | 规则 |
|---|---|
| token | 只从 `conf/ts_sink.json` 或 `CC_INFLUXDB_TOKEN` 读；**脚本内禁止写死**；输出一律经 `cc_env.redact()` |
| 删除 | `delete_data.py` 默认 dry-run；需 `--yes` 才执行；必须同时给 `--start` 和 `--stop`，拒绝 `now()`；删除是**不可回滚**的物理删除且落盘异步 |
| 删 bucket | `manage_bucket.py --delete` 需 `--yes` **且** `--confirm-name <同名>` 双确认 |
| 写入 | 单次 ≤ 5,000 点；同 tag 组合的 field 类型**不可变**（改了要新建 bucket） |
| Flux 注入 | 设备 ID / paramCode 只允许 `[A-Za-z0-9_-]`（`cc_influx_client.check_device/check_param` 已强制），其余一律拒绝拼接 |
| predicate | 只允许 `_measurement` / tag / `_field` 等值比较，禁止任意表达式 |
| 时间窗 | 分析默认必须显式给 `--start`；`raw`/`agg` 不给时间窗会读全表 |
| 目录 | 所有临时与分析产物写 `tmp/`；`changcheng_project/bin/` 必须保持为空 |

## 三个高频坑（完整清单见 `references/gotchas.md`）

1. **降采样表只覆盖 8 个 series**（采样间隔 ≤ 30s）。查 `PW_T_CYC` 这类慢点位的
   `rollup` 会返回空并提示「未纳入降采样表」—— 改用 `agg --window` 查原始表。
2. **`shift` 是 field 不是 tag**。`filter(r.shift == "A")` 查不到，要先
   `map()` 现算（cookbook §10 有现成片段）。
3. **恒定点位 ≠ 设备正常**。53 个 `constant_measurement` 点位跑异常检测会得到
   「0 个异常」，必须在结论里写「⏭️ 跳过（全天恒定）」而不是「正常」。

## 依赖与自检

```bash
pip install -r requirements.txt
python3 scripts/cc_influx_client.py --check          # 连通性 + 版本
python3 scripts/query_equipment_ts.py schema         # 3 tag 断言 + 空表检查
python3 scripts/gen_schema_doc.py --check            # 数据字典是否与 schema 同步
```

`gen_schema_doc.py --check` 返回非 0 说明 `schema/*.json` 已重新导出但参考文档
未重建，此时**先重建文档再分析**：

```bash
python3 scripts/gen_schema_doc.py
```
