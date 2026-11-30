---
name: cc-point-catalog
description: >
  长城压铸设备的点位与设备档案查询技能（完全离线，只读 dict/，不连数据库）。
  支持按设备、paramCode、关键词、物理量、语义、采样模式筛选点位；查询单点
  完整档案（含义/单位候选/规范限/可用性/存储映射/Flux 片段）；查询设备档案与
  产线拓扑；输出全景统计与 78 点离线总表。所有「这个点位是什么、能不能用、
  有没有单位」的问题都应先走本技能。
license: MIT
compatibility: 纯 Python 标准库实现，无第三方依赖，无需数据库连接；依赖项目 dict/ 下三个字典 JSON。
allowed-tools: Read Bash
metadata:
  domain: changcheng-diecast
  scripts: point_lookup, list_points, device_lookup, catalog_stats
---

# 压铸点位与设备档案（cc-point-catalog）

## 这个技能解决什么问题

Agent 在长城压铸场景里最容易犯的错是：**拿着一个 paramCode 就开始算**，
但这个点位可能全天恒定、可能全为无效哨兵、可能根本没有单位、可能压根不存在。

本技能就是那道「先查字典再动数据」的闸门：

* 这个 `paramCode` 是什么意思？→ `point_lookup.py`
* 哪些点位能做波动分析？→ `list_points.py --usable-only`
* 这台设备有哪些点位？在产线哪个工位？→ `device_lookup.py`
* 整体口径缺什么？→ `catalog_stats.py`

**完全离线**：只读 `dict/{device_dictionary,point_dictionary,ts_mapping}.json`，
断网也能跑，也不会给数据库带来任何负载。

## 目录结构

```
cc-point-catalog/
├── SKILL.md                              # 本文件
├── references/
│   ├── point_catalog.md                  # 78 点离线总表（生成物）
│   └── point_catalog.md.sha256           # dict/ 指纹（新鲜度标记）
└── scripts/
    ├── point_lookup.py                   # 单点档案
    ├── list_points.py                    # 多维筛选清单
    ├── device_lookup.py                  # 设备档案 + 产线拓扑
    └── catalog_stats.py                  # 全景统计 / 生成总表
```
## 参考文档（证据层）

`references/_index.md` 列出本技能的 1 份文档（`09-设备工装清单`）；
`references/point_catalog.md` 是原有 78 点总表。

设备字典能回答的只有 11# 机；**产线上其他设备与工装只在文档里有名字**：

| 要回答 | 文档证据 |
| --- | --- |
| 现场到底有几台压铸机 | `09-设备工装清单`：2000 T / 2200 T / 3050 T 三个单元 |
| 模温机有几台、怎么配 | 同文：模温机 **×5** |
| 11# 机是什么型号 | 停机报表抬头：`11#压铸机(布勒)(SP-YZ-JQ0443)` |
| 模具与产品的对应 | 同文：`MJ-548`（左件，ADAK000917）、`MJ-549`（右件，ADAK000918），各含 1#–4# 模 |

四条硬约束：

1. **`sources/` 不许改**（手改会被 `--check` 判 `LOCAL_EDIT`）。
2. **文档不是主数据**：设备名/型号以 `dict/device_dictionary.json` 为准；
   文档只用来补字典里**没有**的设备，并必须标注"来源：09-设备工装清单"。
3. **不许从设备名推测点位**：`09` 里没有位号信息，无法映射到 78 个 paramCode。
4. **别名必须成对登记**：任何新增别名（如 "11#机" / "布勒 2200T" / "SP-YZ-JQ0443"）
   必须三向可逆，否则后续查询会变成猜。
## 工作流

### 步骤 1 · 把用户口语翻译成查询条件

| 用户说 | 用什么 |
|---|---|
| 「循环时间是多少」 | `list_points.py --search 循环时间` → 拿到 paramCode |
| 「压铸机有哪些点」 | `list_points.py --device SP-YZ-JQ0443` |
| 「压力相关的点」 | `list_points.py --physical-quantity pressure` |
| 「哪些点能做分析」 | `list_points.py --usable-only` |
| 「这个点位靠谱吗」 | `point_lookup.py --device … --param …` |
| 「产线有几台设备」 | `device_lookup.py --topology` |
| 「一共多少点位/缺什么口径」 | `catalog_stats.py` |

### 步骤 2 · 查档案，看三个判定

`point_lookup.py` 的输出里必须读懂三块：

| 块 | 关键字段 | 意味着什么 |
|---|---|---|
| `量纲` | `confirmedValue` / `candidate` / `display` | 只有 `confirmedValue` 非空才算有单位；`?s` 只是候选 |
| `规范限` | `hasSpec` | 恒为 `false` ⇒ 不许判超标、不许算 Cpk |
| `可用性` | `guardSkip` / `guardCode` | `true` ⇒ 该点位**必须**跳过波动分析 |

`guardCode` 取值：

| code | 含义 | 正确处置 |
|---|---|---|
| `ok` | 可分析 | 正常走后续技能 |
| `all_invalid` | 全天无效哨兵 | 报「上游未接信号」，不做任何数值结论 |
| `constant_measurement` | 全天恒定 | 报「全天恒定，仅可读设定值」 |
| `no_variation` | 实测无变化 | 同恒定 |
| `binary` | 开关量 | 改看翻转次数/占空比 |
| `insufficient` | 样本不足 | 扩大窗口或降低门槛 |

### 步骤 3 · 给出带前提的答案

回答必须带上「前提三件套」：**点位身份 + 可用性判定 + 口径状态**。

✅ 正确：

> `SP-YZ-JQ0443 / PW_T_CYC`（循环时间，按属性名推测；单位 `s` 仅为候选未确认）。
> 全天 1,597 点，可统计；无规范限，不做超标判定。

❌ 错误：

> 循环时间平均 115.6 秒，正常。
> *（错在：加了单位、把 `mean` 当基线、无 spec 却判「正常」。）*

### 步骤 4 · 字典过期就重建

```bash
python3 scripts/catalog_stats.py --check-doc   # 退出码非 0 = dict/ 变了
python3 scripts/catalog_stats.py --emit-doc    # 重建总表
```

## 脚本速查

```bash
# 单点档案（md / table / json / csv / flux）
python3 scripts/point_lookup.py --device SP-YZ-JQ0443 --param PW_T_CYC
python3 scripts/point_lookup.py --param PW_T_CYC --fmt table
python3 scripts/point_lookup.py --keyword 循环时间
python3 scripts/point_lookup.py --param PW_T_CYC --fmt flux      # 直接给 Flux filter

# 筛选清单
python3 scripts/list_points.py --device SP-YZ-JQ0443
python3 scripts/list_points.py --usable-only
python3 scripts/list_points.py --skip-only
python3 scripts/list_points.py --physical-quantity pressure
python3 scripts/list_points.py --semantics cumulative
python3 scripts/list_points.py --by-device

# 设备与拓扑
python3 scripts/device_lookup.py
python3 scripts/device_lookup.py --device 压铸机
python3 scripts/device_lookup.py --topology

# 全景统计 / 生成总表
python3 scripts/catalog_stats.py
python3 scripts/catalog_stats.py --emit-doc
python3 scripts/catalog_stats.py --check-doc
```

所有脚本都支持 `--fmt md|csv|json|table` 与 `--out <路径>`。

## 当前口径事实（截至 dict/ 生成时）

| 项 | 值 |
|---|---|
| 设备 / 点位 | 4 台 / 78 个 |
| CSV 行数 | 212,847 = 实际入库 208,527 + 拒收 4,320 |
| 时间范围 | 2026-08-01 00:00:01 → 23:59:58（仅一天） |
| 可统计 / 需跳过 | 22 / 56（53 恒定 + 3 全无效） |
| 单位已确认 | **0 / 78**（64 个有候选、14 个无候选） |
| 规范限 | **0 / 78** |
| 含义已确认 | **0 / 78** |

设备清单：

| 工位 | deviceId | 设备名 | 类型 | 点位 | CSV 行数 |
|---|---|---|---|---|---|
| CC-DC-01 | `SP-YZ-JQ0443` | 11#布勒压铸机 | 压铸机 | 59 | 143,602 |
| CC-CNC-01 | `SP-YZ-JQ0648` | 加工中心 | 加工中心 | 12 | 59,064 |
| CC-WASH-01 | `SP-YZ-JQ0774` | 清洗机 | 清洗机 | 4 | 5,760 |
| CC-TIGHT-01 | `SP-YZ-JQ0796` | 拧紧机 | 拧紧机 | 3 | 4,421 |

## 红线

* 未经 `point_lookup.py` 确认的 paramCode **不许**直接进查询/分析脚本；
* `guardSkip=true` 的点位**不许**出现在「无异常」「运行平稳」这类结论里；
* `单位` 未确认时，输出里不许出现单位符号；
* `hasSpec=false` 时，不许出现「超标/合格/Cpk/不良率」；
* 不许手工改 `references/point_catalog.md`（会被下次 `--emit-doc` 覆盖）。

## 与其他技能的关系

```
cc-point-catalog  ← 所有技能的前置字典查询
      │
      ├── cc-influxdb-skill     拿 paramCode 去查数据
      ├── cc-data-quality       拿「应有行数」去核对库内实际
      ├── cc-anomaly-detection  先守卫再判异常
      ├── cc-rca                先确认点位在物理链路的哪一层
      ├── cc-cycle-time         只认 PW_T_CYC 等产出层点位
      ├── cc-shift-analysis     按点位族对比班次
      └── cc-spc                无 spec 时只给建议限
```
