# 江淮涂装车间设备传感器时序数据 · TDengine 建库建表与存储方案

> **业务边界说明**：本文仅属于**设备预测性维护（PdM）**的涂装设备时序存储设计；`paint_ts` 等为历史库名，仅用于设备健康与异常检测，不构成知识库/图谱/PFMEA 的涂装业务口径。当前知识库、图谱、PFMEA 与工艺质量业务对象为车门拧紧。

> **版本** v1.0 · 2026-12-03
> **依据** 《江淮涂装车间工艺设备传感器时序数据设备元信息》、《…Mermaid 拓扑图（车身主流程 + 配套系统并行）》、
> 现场测点字典（`dict/ts_dictionary.json`）、设备注册表（`dict/equipment_dictionary.json`）、服务层 `services/ts.py`
> **适用** TDengine **3.3.x 社区版**，单机、`REPLICA 1`；三节点集群参数见附录 A
> **规模口径** 500+ 台设备 × 每台 6~8 个测点，主采样周期 **1 min**（5 min / 10 s / 1 s 的换算见 §2.3）

---

## 0. 结论摘要（先看这 10 条）

| # | 结论 | 依据 |
|---|---|---|
| 1 | **一台设备一张子表（宽表，6 个测点列为 6 列）**，全部设备共用一个超级表 `st_equip_metric` | 500 张表 vs 3900 张表；同设备同刻多测点同一行，列压缩率最高；见 §3.1 |
| 2 | **不按工段/产线分库**。分库的唯一正当理由是**保留期不同** | 按工段拆库会把跨工段聚合变成多库 UNION，且 17 个库的 `DURATION/KEEP` 无法独立演进；见 §3.3 |
| 3 | 建 **3 个库**：`paint_ts`（明细，KEEP 365d）、`paint_ts_hourly`（小时汇总，KEEP 730d）、`paint_ts_daily`（日汇总，KEEP 3650d） | 明细、小时、日三层的保留期天然不同；见 §4 |
| 4 | 子表名 **必须带工段前缀**，不能只用设备编码 | 实测：**73** 个设备编码（含哨兵 `@SYSTEM`）对应 **100** 个物理设备实例，其中 **16** 个编码跨实例复用，`EAU104FAN061_MA1` 更是分布在 3 个工段 4 处。只用设备编码会把 4 台风机写进同一张表 → 静默数据串台；见 §6.1 |
| 5 | 测点**列名自带单位**（`temp_c` / `speed_rpm` / `vib_mm_s` / `current_a`） | TDengine 无列注释，且老的测点码 `P-TMP` 同时表示"轴端温度"和"烘箱温度"（`dict/ts_dictionary.json::_findings`），列名是唯一的结构性解法；见 §5.6 |
| 6 | `PRECISION 'ms'`、`DURATION 10`、`MAXROWS 4096`、`COMP 2`、`CACHEMODEL 'last_row'` | 1 min 采样下每表每天 1440 行，`DURATION 10` 刚好 ≈3.5 个数据块；见 §2.4 与 §4.3 |
| 7 | **`DURATION` 必须按数据密度重算**，不能照抄默认 10 天 | 5 min 采样下 `DURATION 10` 每文件只有 2880 行（< 1 个 `MAXROWS` 块）→ 文件数暴涨、压缩失效；应改 30；见 §2.4 |
| 8 | 报警走**独立事件型超级表** `st_alarm_event`（发生/恢复两行 + `duration_ms`），不与测量值混表 | 报警是稀疏事件，混进宽表会让 99.9% 的行携带 NULL 报警列；见 §5.4 |
| 9 | `轴承`、`轴承/温度`、`不平衡/振动`、系统级测点、截断路径 —— **6 类脏数据必须显式处理**，其中嵌套子测点**不得**与同名主测点共用列 | `不平衡/振动` 与 `振动` 会撞同一 `(子表, ts)`；见 §7 |
| 10 | 1 min 采样、520 台设备、8 列，压缩后**约 6 MB/天、2.2 GB/年**；写入压力 8.7 行/s | 估算，落地后须用 §12 复测；见 §2.2 |

> **数字可信度声明**：容量、文件数、耗时都是**按行宽与压缩比推导的规划值**，
> 不是生产实测值。**但 DDL 与查询已实测**：本文 §4.2 / §5 的建库建表语句在
> TDengine **3.4.2.8.community** 上原样执行通过，并灌入 `poc_demo_data` 生成的
> 当前设备宽表实测基线（100 张子表，约 1,008,000 行）跑通了 §12.1 的 6 项核对与 §9 的样例 SQL；
> 因此文中标注"实测"的段落（§1.3、§1.5、§4.3、§5.4、§6.2）可复现，
> 而 §2.2 的容量表仍需在真实生产库上按压测结果回填。

---

## 1. 数据画像

### 1.1 采集树

附件是 OPC UA 采集点的 `sourcePath` 清单，层级语义为：

```
车间 / 工段(area) / 系统(system: XXXnn-MCP|RCP|...-VSEnn) / 设备(device) / 测点(param) / objectresult
  1        2                3                                    4            5            6
```

- **车间**：固定 `江淮涂装车间`（全库唯一，不是维度，见 §3.4 红线 1）
- **工段**：17 个，如 `1#工位送风`、`中涂喷房排风`、`面漆烘房`、`前处理电泳`、`喷漆室废气处理`、`调漆间送风`、`套色烘房`
- **系统**：37 个 `(工段, 系统)` 组合，编码形如 `SPMT01-RCP01-VSE01`、`HFZ01-RCP02-VSE02`、`ED01-RCP02-VSE03`、`SPZT02-RCP01-VSE01-VSE02`
- **设备**：风机/泵/机器人，编码形如 `ARU623FAN061_MA1`、`EAU104FAN061_MA1`、`PE201PP101`、`M12FAN101_MA1`，另有纯中文名 `超滤循环泵1/2`
- **测点**：`温度` / `轴承` / `转速` / `振动` / `不平衡` / `电流` 六类
- **objectresult**：OPC UA 节点结果标记，**不是测点**，解析时必须剥离

### 1.2 附件实测统计（作为建模依据）

统计方法：正则提取全部含 `objectresult` 的路径 → 统一 `/` 分隔并 trim 各段 → 剥离末段
`objectresult` → 按段数分类。结果可完全复现（脚本见 §7.5）。

| 指标 | 数值 | 说明 |
|---|---:|---|
| `sourcePath` 原始行数 | 792 | |
| **去重后唯一路径** | **540** | 重复块占 252 行（31.8%） |
| 剥离 `objectresult` 后的段数分布 | 5 段 477 / 6 段 50 / 4 段 12 / 2 段 1 | 5 段是标准形态 |
| 有效工段数 | **17** | 另有 1 条把 `温度` 当工段（D4） |
| `(工段, 系统)` 数 | **37** | |
| **设备编码数** | **73**（含哨兵 `@SYSTEM`） | ⚠️ 不等于物理设备数 |
| **物理设备实例** `(工段, 系统, 设备)` | **100** | **真实子表数口径** |
| 唯一 `(实例, 测点)` 对 | **537** | 平均 5.37 测点/台 |
| 测点分布 | 轴承 93 / 振动 91 / 不平衡 91 / 转速 89 / 温度 87 / 电流 86 | 六类基本均衡 |
| 跨 2+ 个实例的编码 | **16**（含 `@SYSTEM`） | 涉及 43 个实例，**冗余 27 个** |
| 跨 2+ 个工段的编码 | **15**（含 `@SYSTEM`） | 见 §6.1，这是子表命名必须带工段前缀的直接原因 |

> 现场口径是 **500+ 台**，本附件是子集。**子表数量以设备注册表为准，不以本文件为准**（§6.4）。

### 1.3 六类脏数据（实测，必须处理）

按 §1.2 的方法对 540 条唯一路径分类，六类互斥且完全覆盖（477 + 48 + 12 + 2 + 1 = 540）：

| # | 类型 | 判定条件（剥离 `objectresult` 后） | 样例 | 条数 | 处理（详见 §7） |
|---|---|---|---|---:|---|
| D1 | 7 级嵌套子测点 | 6 段，且第 5、6 段都是六测点之一 | `…/ASU105FAN061_MA1/不平衡/振动`<br>`…/EAU103FAN061_MA1/轴承/温度` | **2** | **隔离**，不进明细表 |
| D2 | 双系统级 | 6 段，第 6 段是测点、第 5 段是设备 | `…/面漆烘房/HFM01-MCP-VSE01/HFM01-RCP02-VSE01/EW101FAN001_MA1/不平衡` | **48** | 两级系统编码用 `/` 合成 `system_code` |
| D3 | 缺设备级 | 4 段 | `…/2#工位排风/SPGM04-RCP01-VSE01/电流` | **12** | 记 `device_code='@SYSTEM'`，独立子表 |
| D4 | 路径截断/工段非法 | 2 段，或第 2 段不在 17 工段白名单 | `江淮涂装车间/温度` | **1** | **拒收**，进异常池 |
| D5 | 非编码设备名 | 设备名含 CJK 且不匹配编码规则 | `超滤循环泵1`、`超滤循环泵2` | **2** | 稳定哈希子表名 + 注册表映射 |
| D6 | 重复块 | `(工段,系统,设备,测点)` 已出现 | — | **252** | 按四元组去重（已体现在 540 中） |

> 注意 D1 只有 **2** 条（去重后）。按原始 792 行计是 6 条——**统计口径必须先声明去重与否**，
> 否则同一个仓库里会出现三套"脏数据数量"。本文一律用**去重后**的 540 为分母。

### 1.4 17 个工段 → `area_code` 权威映射

`area_code` 不是新发明的编码，而是**从现场已有的系统编码前缀反推**——
`SPMT01-RCP01-VSE01` 的前 6 位 `SPMT01` 就是工段码。这样采集侧不需要额外维护映射表，
系统编码自带工段归属，纠错成本最低。

| `area_code` | `area_name` | 系统数 | 系统编码示例 |
|---|---|---:|---|
| `SPGM01` | 1#工位送风 | 2 | `SPGM01-MCP-VSE01` / `SPGM01-RCP01-VSE01` |
| `SPGM02` | 1#工位排风 | 3 | `SPGM02-RCP01-VSE01` |
| `SPGM04` | 2#工位排风 | 3 | `SPGM04-RCP03-VSE01` |
| `SPZT01` | 中涂喷房送风 | 1 | `SPZT01-RCP01-VSE01` |
| `SPZT02` | 中涂喷房排风 | 3 | `SPZT02-RCP01-VSE01-VSE02` |
| `HFZ01` | 中涂烘房 | 2 | `HFZ01-RCP02-VSE01` |
| `ED01` | 前处理电泳 | 3 | `ED01-RCP02-VSE03` |
| `WQT01` | 喷漆室废气处理 | 1 | `WQT01-RCP01-VSE01` |
| `SPTS01` | 套色喷房送风 | 1 | `SPTS01-MCP-VSE01` |
| `SPTS02` | 套色喷房排风 | 4 | `SPTS02-RCP02-VSE01` |
| `HFT01` | 套色烘房 | 2 | `HFT01-MCP-VSE01` |
| `HFTS01` | 套色预烘干 | 1 | `HFTS01-MCP-VSE01` |
| `SPTQ01` | 调漆间送风 | 1 | `SPTQ01-MCP-VSE01` |
| `SPMT01` | 面漆喷房送风 | 2 | `SPMT01-RCP01-VSE01` |
| `SPMT02` | 面漆喷房排风 | 5 | `SPMT02-RCP04-VSE02` |
| `HFM01` | 面漆烘房 | 2 | `HFM01-MCP-VSE01` |
| `HFMQS01` | 面漆预烘干 | 1 | `HFMQS01-MCP-VSE01` |
| | **合计** | **37** | 与 §1.2 一致 |

**现场编码的两个坑**：

1. **编号不连续**：`SPGM01 / SPGM02 / SPGM04`，`SPGM03` 不存在。**代码里不要用 `for i in 1..N` 枚举工段**，
   必须用白名单常量；否则会造出一个空的 `SPGM03` 子表，且没有任何报错。
2. **同一工段多系统**：`SPMT02`（面漆喷房排风）有 5 个系统，`SPTS02` 有 4 个。
   `area` 与 `system` 是**一对多**，不可合并成一个 tag。

### 1.5 与 POC 演示数据集的对应关系

现场测点字典与 `poc_demo_data` 提供的三类记录，在本方案里的落点：

| 老口径（测点码窄表） | 系列数 | 读数 | 本方案对应 | 处理 |
|---|---:|---:|---|---|
| `tool_metric`（设备 + `param_code`） | 76 | 1,194,796 | `st_equip_metric`（宽表） | 窄→宽需 pivot |
| `env_metric`（设备 + `param_code`） | 4 | 73,232 | `st_env_metric` | 低风险 |
| `mes_paint_param_result`（涂装参数事件） | 56 | 230,048 | **仍留 MySQL**（事件型，非设备测点） | 不入时序库 |

**关键差异**：老口径用 `P-TMP` 一个码同时表示"轴端温度（38℃）"和"烘箱温度（145℃）"，
均值和极值被混成伪值（`dict/ts_dictionary.json` 的 `findings[0]` 已记录该缺陷，比值 3.82）。
本方案用 `temp_c` 单列 + **`system_kind`（工段类型）** 标签强制分组（§5.6 的拆列判据是"量程跨一个数量级"，
3.82 倍未触发，故不拆列）——不是靠约定，而是靠 `GROUP BY system_kind` 在语法层面挡住混算。

> **为什么是 `system_kind` 而不是 `device_class`**：`device_class`（`ASU/EAU/ARU/EA/EW/OE/PE/M12/M16`）
> 描述的是**设备类型**（风机/水泵/机器人），同一个 `ASU` 里既有 `OVEN` 烘房也有 `SUPPLY` 送风；
> 而 `temp_c` 的量级取决于**工艺**：`OVEN` 炉温 ≈145 ℃、`PRETREAT` 槽液 ≈38 ℃。
> 实测（本机 3.4.2.8，POC 生成数据灌入 `paint_ts` 后 `run_state=1`）：按 `system_kind` 分组得
> `OVEN ≈150 ℃` / `PRETREAT ≈42.7 ℃`（比值 3.5，标称值 145/38=3.82，生成器另叠加了 0~6 ℃ 漂移），
> 按 `device_class` 分组则各类均值被拉平到 37~144 ℃ —— 混算依旧发生。

---

## 2. 规模测算

### 2.1 基本假设

| 项 | 取值 | 备注 |
|---|---:|---|
| 设备数 `D` | 520 | 现场 500+，取 520 做基数；**每加 100 台按比例线性放大** |
| 每台测点数 `P` | 6 | 六类测点；预留 2 列（`voltage_v`、`run_state`） |
| 列宽 | 6×FLOAT(4B) + TIMESTAMP(8B) + 2×TINYINT(1B) = **34 B/行**（原始） | |
| 压缩后行宽 | **3~8 B/行**（规划取 8） | delta-delta + zstd；平滑工艺量通常 1~3 B/行 |
| 生产节拍 | 24 h 连续采集 | 若只采 06:00–22:30，行数 ×0.69 |

### 2.2 容量测算（规划值）

| 采样周期 | 行/天 | 行/年 | 压缩后/天 | 1 年保留 | 单表行/天 | 每文件行数（`DURATION 10`） | 结论 |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 s | 44,928,000 | 164 亿 | 359 MB | 131 GB | 86,400 | 864,000 | 需 `DURATION 3~7`，`VGROUPS 8~16` |
| 10 s | 4,492,800 | 16.4 亿 | 36 MB | 13.1 GB | 8,640 | 86,400 | 可用默认 |
| **1 min（主口径）** | **748,800** | **2.73 亿** | **6.0 MB** | **2.2 GB** | **1,440** | **14,400** | **`DURATION 10` 正合适** |
| 5 min | 149,760 | 5,470 万 | 1.2 MB | 438 MB | 288 | 2,880 | **必须改 `DURATION 30`**，否则每文件不足 1 个块 |

**换算公式**（可直接代入）：

```
行/天   = D × 86400 / 采样秒数
压缩后  = 行/天 × 压缩后行宽
子表数  = 物理设备实例数（本例 520）        ← 不是 D × P
汇总行  = 子表数 × 测点数 × 每窗口行数
```

> **为什么子表数不是 `D × P`**：宽表把 `P` 个测点塞进一行，所以子表数只等于设备实例数。
> 若选窄表（一测点一子表），子表数就是 520×6 = **3,120**，元数据与文件数都要 ×6。这是宽表的第一个收益。

### 2.3 文件数与 `DURATION` 的正确定法

TDengine 按 `(vnode, 子表, DURATION 窗口)` 切分数据文件。定 `DURATION` 的经验规则：

> **单个数据文件的行数应落在 `2 × MAXROWS` 到 `30 × MAXROWS` 之间**
> （`MAXROWS 4096` → 每文件 8,192 ~ 122,880 行），且单文件 ≥ 50 KB。
> 低于 2 个块 → 文件太碎，元数据开销和打开文件数都上升，压缩器也拿不到足够样本。

按 520 台、单表行/天推：

| 采样 | 单表行/天 | `DURATION 10` 每文件行数 | 是否达标 | 推荐 `DURATION` | 推荐后每文件行数 | 年文件数（520 表） |
|---|---:|---:|---|---:|---:|---:|
| 1 s | 86,400 | 864,000 | 偏大 | 3（259,200 行/2 MB） | 259,200 | 63,267 |
| 10 s | 8,640 | 86,400 | ✅ | 10 | 86,400 | 18,980 |
| **1 min** | 1,440 | **14,400** | ✅ | **10** | 14,400 | 18,980 |
| 5 min | 288 | 2,880 | ❌ 不足 1 块 | **30** | 8,640 | 6,327 |
| 15 min | 96 | 960 | ❌ | **90** | 8,640 | 2,110 |

> 一句话：**采样越慢，`DURATION` 越大**。照抄默认 10 天是 5 min 场景下最常见的性能事故来源。

### 2.4 `VGROUPS` 怎么定

`VGROUPS` 决定**并行度**与**写放大**，不决定容量。规则：

1. **写入侧**：单 vnode 稳定写入 ≈ 1~2 万行/s（含 WAL）。1 min 采样只要 8.7 行/s，1 个 vgroup 都够。
2. **查询侧**：`PARTITION BY device_code` 的并发扫描按 vgroup 并行。做多设备看板时，vgroup 数 ≥ 并发查询数才有意义。
3. **文件/元数据侧**：每 vgroup 有独立 WAL、缓存、文件句柄。vgroup 过多 → 内存碎片化、`BUFFER` 总量失控。

**取值建议**：

| 场景 | `VGROUPS` | `BUFFER` | 内存总量 |
|---|---:|---:|---:|
| 1 min，单机 16 GB，520 表 | **8** | 128 MB | 1.0 GB |
| 10 s 或以上 | 8 | 128 MB | 1.0 GB |
| 1 s | 16 | 128 MB | 2.0 GB |
| POC 单机 4 GB | 2 | 64 MB | 128 MB |

约束：`BUFFER × VGROUPS + CACHESIZE × VGROUPS ≤ 物理内存 / 3`。

---

## 3. 建模决策

### 3.1 宽表 vs 窄表

| 维度 | 宽表（一设备一行六测点） | 窄表（一测点一行，`metric_code` 作 tag） |
|---|---|---|
| 子表数（520 台 × 6） | **520** | 3,120 |
| 同刻多测点 | 同一行，天然对齐 | 6 行，查询要 pivot 或 `PARTITION BY metric_code` |
| 列压缩 | **同列同物理量，量程一致，delta 压缩率最高** | 一列混装 6 种物理量（温度/转速/电流），delta 失效 |
| 单位/量纲 | 列名即单位，不可能混 | 靠 `metric_code` 约定，容易重蹈 `P-TMP` 覆辙 |
| 新增测点 | `ALTER STABLE ADD COLUMN`（元数据操作，不重写数据） | 加 tag 值即可（更灵活） |
| 稀疏测点（只有 3 个测点的设备） | 其余列为 NULL，有 `NULL` 位图开销 | 无浪费 |

**结论：明细用宽表，汇总用窄表。**

- 明细（`st_equip_metric`）：宽表。6 个测点是同一台设备同一时刻的物理快照，天然同行。
- 汇总（`st_equip_hourly` / `st_equip_daily`）：窄表。因为汇总要跨设备、跨测点做 `GROUP BY metric_code`，
  且不同测点的聚合列语义相同（avg/max/min/std/p95），窄表更省行数。

> 本方案**不采用**"一测点一子表"。理由：附件里 537 个 `(实例, 测点)` 对 → 3,222 张表，元数据膨胀 6 倍，
> 且风机"温度+转速+振动"必须三表 JOIN 才能看同一时刻状态，正好是 TDengine 最不擅长的形态。

### 3.2 一设备一张子表，不等于"一设备一库/一设备一超级表"

- **一个超级表** `st_equip_metric` 容纳所有设备 → 跨设备聚合一条 SQL 搞定。
- 每台设备一张**子表** → 每台设备的 tag 值只存一份（在表头），行内不重复存 9 个 tag。
- 若反过来（所有设备写同一张普通表），tag 就得变成列，每行重复 ~200 B，压缩率崩塌。

### 3.3 分库的唯一正当理由：保留期不同

分库的代价：跨库查询不能 JOIN、`taosdump` 要多次、权限要多次授权、监控要多次配。
所以**只有当两个数据集的生命周期不同**时才值得分库。

| 数据集 | 保留期 | 理由 |
|---|---:|---|
| 明细测量值 | **365 天** | 一年足够做同比、季节性与年度大修复盘；再长的价值密度骤降 |
| 小时汇总 | **730 天** | 两年，覆盖完整质保周期 |
| 日汇总 | **3650 天** | 十年，设备全生命周期趋势 |

**为什么不能按工段分库**（17 个库）：

1. "面漆喷房送风 + 排风 + 烘房"的联合分析会变成 3 库 UNION，SQL 与代码复杂度翻倍；
2. 17 个库各自 `DURATION/KEEP/VGROUPS` 无法统一演进，运维成本线性上升；
3. 工段是**业务维度**，应该是 tag，不是物理边界。tag 能过滤，库不能过滤。

### 3.4 tag 设计五条红线

tag 会被写进**每张子表的表头**，并在内存里常驻。设计错的代价是永久性的。

| # | 红线 | 反例 | 正确做法 |
|---|---|---|---|
| 1 | **全表同值的不是 tag，是常量** | `workshop_code='JAC-PAINT'` 每行都一样 | 写进库名/文档，不进 tag |
| 2 | **会变的不能做 tag** | `班组`、`维保状态`、`当前告警等级` | 放进列（`run_state`）或 MySQL |
| 3 | **高基数文本不能做 tag** | `src_node`（OPC UA 节点串，最长 200 字符） | 放 MySQL 注册表，需要时 JOIN |
| 4 | **tag 值不可含分隔符歧义** | `area='1#工位/排风'` 里的 `/` | 规范化编码，`#` `/` 空格统一替换 |
| 5 | **tag 组合必须能唯一定位物理设备** | 只用 `device_code`（73 个码 vs 100 台设备） | 至少 `area_code + system_code + device_code` |

### 3.5 为什么不用 TDengine 存设备主数据

TDengine 没有外键、没有 UPDATE 语义（只有同时间戳覆盖）、不支持复杂事务。
设备台账、点检计划、备件、供应商、报警阈值**必须留在 MySQL** `jac_poc_mes`（本项目已有 19 张表）。

TDengine 里只保留 tag 的**快照**，并接受"两边可能短暂不一致"。
一致性靠 §12 的对账 SQL + 每日巡检任务保证，而不是靠数据库约束。

---

## 4. 库设计

### 4.1 三个库总览

| 库名 | 内容 | `KEEP` | `DURATION` | `VGROUPS` | `PRECISION` |
|---|---|---:|---:|---:|---|
| `paint_ts` | 明细：设备测点、环境测点、报警事件 | 365 | 10 | 8 | `ms` |
| `paint_ts_hourly` | 小时汇总（窄表） | 730 | 243 | 4 | `ms` |
| `paint_ts_daily` | 日汇总（窄表） | 3650 | 1216 | 2 | `ms` |

> `DURATION` 在汇总库取 243 / 1216 不是笔误：小时表**每表每天只有 24 行**，
> 按 10 天切分每个文件只有 240 行（远小于 `MAXROWS 4096`），必须放大窗口让文件里有足够的行。
>
> 具体取 `⌊KEEP / 3⌋`（730/3→243、3650/3→1216）。**TDengine 3.4.2.8 实测强制两条**：
> `KEEP ≥ 3 × DURATION`（否则 `code=9753: should be keep2 >= keep1 >= keep0 >= 3 * duration`）与
> `SS_KEEPLOCAL ≥ 3 × DURATION`（`SS_KEEPLOCAL` 默认 `525600m` = 365 天，所以**不显式给 `SS_KEEPLOCAL` 时 `DURATION` 最大只能到 121 天**）。
> 详见 §4.2 DDL 内注释与 §4.3 `SS_KEEPLOCAL` 行。

### 4.2 建库 DDL

```sql
-- 3.4.x 硬约束（实测 3.4.2.8 community）：
--   KEEP          >= 3 * DURATION
--   SS_KEEPLOCAL  >= 3 * DURATION      （SS_KEEPLOCAL 默认 525600m = 365 天）
-- 违反时报 code=9753。明细库 10/365 天然满足；汇总库窗口大，必须显式写 SS_KEEPLOCAL。

-- ============================================================
-- 1) 明细库
-- ============================================================
CREATE DATABASE IF NOT EXISTS paint_ts
    PRECISION   'ms'        -- 1 min 采样，毫秒足够；时间戳存储减半
    DURATION    10          -- 天。每文件 ≈14,400 行（1 min 采样）
    KEEP        365         -- 天。明细保留 1 年
    VGROUPS     8           -- 8 个 vnode，兼顾并发查询与内存
    BUFFER      128         -- MB/vnode。8×128 = 1 GB 写缓存
    CACHEMODEL  'last_row'  -- 缓存每表末行 → LAST_ROW 查询走内存
    CACHESIZE   2           -- MB/vnode。520 表 × ~100 B 远小于此
    COMP        2           -- 两阶段压缩（delta + zstd）
    WAL_LEVEL   1           -- 写 WAL 但不每次 fsync；采集数据可重采
    REPLICA     1           -- 单机
    MAXROWS     4096        -- 每数据块 4096 行
    MINROWS     100         -- 块内少于 100 行不单独落盘
    STT_TRIGGER 4;          -- 4 个文件触发一次 STT 合并

-- ============================================================
-- 2) 小时汇总库
-- ============================================================
CREATE DATABASE IF NOT EXISTS paint_ts_hourly
    PRECISION   'ms'
    DURATION    243         -- = ⌊730/3⌋。每表每天 24 行 → 每文件 ≈5,832 行（≈2 个块）
    KEEP        730
    VGROUPS     4
    BUFFER      64
    CACHEMODEL  'last_row'
    CACHESIZE   2
    COMP        2
    WAL_LEVEL   1
    REPLICA     1
    MAXROWS     4096
    MINROWS     100
    STT_TRIGGER 4
    SS_KEEPLOCAL 730d;      -- 必写：默认 365d < 3×243，漏写直接 code=9753

-- ============================================================
-- 3) 日汇总库
-- ============================================================
CREATE DATABASE IF NOT EXISTS paint_ts_daily
    PRECISION   'ms'
    DURATION    1216        -- = ⌊3650/3⌋。每表每天 1 行 → 每文件 ≈1,216 行（≥ MINROWS 100）
    KEEP        3650
    VGROUPS     2
    BUFFER      32
    CACHEMODEL  'last_row'
    CACHESIZE   1
    COMP        2
    WAL_LEVEL   1
    REPLICA     1
    MAXROWS     4096
    MINROWS     100
    STT_TRIGGER 4
    SS_KEEPLOCAL 3650d;     -- 必写：默认 365d 远小于 3×1216
```

### 4.3 参数逐条解释

| 参数 | 取值 | 为什么是这个值 | 什么情况下要改 |
|---|---|---|---|
| `PRECISION` | `'ms'` | 1 min 采样，毫秒精度富余 60,000 倍。`us` 会让时间戳从 8 B 涨到 8 B 但索引/比较更贵，且**一个库只能有一个精度** | 要存振动波形 → 单独建 `PRECISION 'us'` 的库（附录 B） |
| `DURATION` | 10 | 1 min 采样下 14,400 行/文件 = 3.5 个块，满足"≥2 块"规则 | 采样周期变了就按 §2.3 重算；**这是最容易被照抄错的参数** |
| `KEEP` | 365 | 一年明细足够做同比与大修复盘 | `ALTER DATABASE paint_ts KEEP 730;` 可在线调大，调小不回收历史。**注意 `KEEP ≥ 3 × DURATION` 是硬约束**，调小 DURATION 才能调小 KEEP |
| `SS_KEEPLOCAL` | 730d / 3650d（仅汇总库） | 引擎的"本地数据保留水位"，与 `KEEP` 独立。3.4.x 强制 `SS_KEEPLOCAL ≥ 3 × DURATION`，默认 `525600m`（=365 天）会把 `DURATION` 卡死在 121 天 —— 汇总库的 243/1216 天不写这一项必然 `code=9753` | 明细库（`DURATION` 10）不用写；任何 `DURATION > 121` 的库都必须显式给，取 `= KEEP` 最省心 |
| `VGROUPS` | 8 | 520 表 / 8 ≈ 65 表/vnode，元数据与文件句柄都轻松；多设备并发查询有 8 路并行 | 1 s 采样 → 16；单机 < 8 GB 内存 → 2~4 |
| `BUFFER` | 128 | 写缓存，越大批量落盘越连续。8×128 MB = 1 GB | `BUFFER × VGROUPS ≤ 内存/3`。16 GB 机器留 1 GB 给 TDengine 是合理的 |
| `CACHEMODEL` | `'last_row'` | 设备看板 90% 的查询是"当前值"，命中内存后 `LAST_ROW` 是微秒级 | 若还要"最新非 NULL 值"用 `'last_value'`（内存开销更大） |
| `CACHESIZE` | 2 | 520 表 × 9 tag + 6 列 ≈ 100 B/表 ≈ 52 KB，2 MB 绰绰有余 | 10 万表级 → 32 以上 |
| `COMP` | 2 | 两阶段压缩。工艺量平滑，zstd 收益明显 | CPU 打满且压缩收益 <15% → 降为 1 |
| `WAL_LEVEL` | 1 | 写 WAL 但不每笔 fsync。采集数据丢了能重采，不值得用 IOPS 换持久性 | 做**结算/计量**用途 → 2 |
| `REPLICA` | 1 | 单机 | 集群 → 3（附录 A） |
| `MAXROWS` | 4096 | 9 列 × 4096 行 ≈ 139 KB 原始块，压缩后 20~40 KB，是压缩率与内存的良好平衡 | 列数 > 40 → 降到 2048 |
| `MINROWS` | 100 | 防止写 3 行就落一个块，产生海量碎块 | 稀疏设备多（大量 <100 行/窗口）→ 降到 10 |
| `STT_TRIGGER` | 4 | 4 个文件触发一次后台合并，控制文件数 | 大批量回灌历史 → 临时调大（如 8~16）减少合并次数 |

---

## 5. 表设计

### 5.1 超级表总览

| 库 | 超级表 | 形态 | 子表数 | 每表行/天 | 用途 |
|---|---|---|---:|---:|---|
| `paint_ts` | `st_equip_metric` | 宽表（9 列 + 9 tag） | ≈520 | 1,440 | 设备六测点明细 |
| `paint_ts` | `st_env_metric` | 宽表（5 列 + 6 tag） | ≈40 | 1,440 | 温湿度/压差/洁净度 |
| `paint_ts` | `st_alarm_event` | 事件表（8 列 + 7 tag） | ≈520 | 0.1~5 | 报警发生/恢复 |
| `paint_ts_hourly` | `st_equip_hourly` | 窄表（9 列 + 8 tag） | ≈4,160 | 24 | 小时聚合 |
| `paint_ts_daily` | `st_equip_daily` | 窄表（11 列 + 8 tag） | ≈4,160 | 1 | 日聚合 |

### 5.2 `st_equip_metric` —— 设备测点明细（核心表）

```sql
USE paint_ts;

CREATE STABLE IF NOT EXISTS st_equip_metric (
    ts              TIMESTAMP,      -- 采集时刻（UTC epoch ms，毫秒精度）
    temp_c          FLOAT,          -- 温度 ℃            （源：温度）
    bearing_index   FLOAT,          -- 轴承状态量 无量纲  （源：轴承，语义待确认，见 §7.3）
    bearing_temp_c  FLOAT,          -- 轴承温度 ℃         （源：轴承/温度，默认隔离，见 §7.2 D1）
    speed_rpm       FLOAT,          -- 转速 rpm           （源：转速）
    vib_mm_s        FLOAT,          -- 振动速度有效值 mm/s（源：振动）
    unbalance_um    FLOAT,          -- 不平衡量 μm        （源：不平衡）
    current_a       FLOAT,          -- 电流 A             （源：电流）
    voltage_v       FLOAT,          -- 电压 V             （预留，未采集时恒 NULL）
    run_state       TINYINT,        -- 0 停机 1 运行 2 故障 3 检修
    quality         TINYINT         -- 0 正常 1 补值 2 可疑 3 人工录入
) TAGS (
    area_code       BINARY(24),     -- 工段编码，如 'SPMT01'
    area_name       NCHAR(32),      -- 工段中文名，如 '面漆喷房送风'
    system_code     BINARY(48),     -- 系统编码，如 'SPMT01-RCP01-VSE01'
    system_kind     BINARY(16),     -- SUPPLY/EXHAUST/OVEN/PRETREAT/TREAT/PAINT
    device_code     BINARY(48),     -- 设备编码，如 'ARU623FAN061_MA1' 或 '@SYSTEM'
    device_name     NCHAR(64),      -- 设备中文名（源清单没有，来自台账）
    device_type     BINARY(16),     -- FAN/PUMP/ROBOT/ENV
    device_class    BINARY(16),     -- ASU/EAU/ARU/EA/EW/OE/BWD/PE/M12/M16
    src_level       TINYINT         -- 2=正常4级 1=双系统 0=系统级(无设备) —— 血缘用
);
```

**字段设计说明**

- `ts` 必须是第一列且类型 `TIMESTAMP`，这是 TDengine 的主键与分区依据。
- 六个测点列**互不共用**：源里的 `不平衡/振动` 绝不能写进 `vib_mm_s`（会与 `振动` 撞同一 `(ts)` 覆盖），见 §7。这直接复刻了 `P-TMP` 双语义事故的教训。
- `run_state` / `quality` 让"值是 NULL"和"值是 0"可区分：`temp_c IS NULL AND quality=1` = 补值。
- `src_level` 是血缘标记：`1` 表示该设备来自双系统路径（D2），`0` 表示系统级测点（D3）。便于后续单独审计，且不污染主维度。
- **不加** `workshop_code`：全库唯一值，违反 §3.4 红线 1。
- **不加** `shift`：班次由 `ts` 推导，且班次日历会变（周日停产、临时加班），放进列会让历史数据无法按新日历重算。

### 5.3 `st_env_metric` —— 环境测点

喷房/烘房的温湿度、压差、洁净度决定漆膜质量，与设备测点**物理量纲不同、采样源不同**，独立成表。

```sql
USE paint_ts;

CREATE STABLE IF NOT EXISTS st_env_metric (
    ts              TIMESTAMP,
    temp_c          FLOAT,          -- 环境温度 ℃
    humidity_pct    FLOAT,          -- 相对湿度 %RH
    pressure_pa     FLOAT,          -- 压差 Pa（喷房正压/烘房负压）
    pm_pct          FLOAT,          -- 洁净度/漆雾浓度 %
    dew_point_c     FLOAT,          -- 露点 ℃（由温湿度派生，落库便于直接查询）
    quality         TINYINT
) TAGS (
    area_code       BINARY(24),
    area_name       NCHAR(32),
    system_code     BINARY(48),
    device_code     BINARY(48),     -- 环境传感器编码，如 'ENV-SPMT01-01'
    device_name     NCHAR(64),
    point_position  BINARY(24)      -- 挂点：SUPPLY/RETURN/OVEN_ZONE1/...
);
```

> `point_position` 是**合法 tag**：同一台环境传感器在不同位置是不同物理测点，且位置不变。

### 5.4 `st_alarm_event` —— 报警事件

**报警不能放进 `st_equip_metric`**：

1. 报警是稀疏事件（一天几到几十条），放宽表会让 99.9% 的行带 NULL；
2. 报警有"发生→恢复"两态和持续时间，是事件流不是等间隔采样；
3. 报警可能由多个测点共同触发，无法归属到单一列。

```sql
USE paint_ts;

CREATE STABLE IF NOT EXISTS st_alarm_event (
    ts              TIMESTAMP,      -- 事件时刻
    event_kind      TINYINT,        -- 1 发生 2 恢复 3 人工确认 4 抑制（**不能叫 event_type，是保留字**）
    alarm_code      BINARY(32),     -- 'A-TMP-H' / 'A-VIB-H' / 'A-SPK'
    alarm_level     TINYINT,        -- 1 提示 2 警告 3 严重
    metric_code     BINARY(24),     -- 触发测点，如 'vib_mm_s'
    metric_value    FLOAT,          -- 触发时的实测值
    threshold       FLOAT,          -- 触发阈值（当时生效值，事后可追溯）
    duration_ms     BIGINT,         -- 恢复事件的持续时长；发生事件填 0
    message         NCHAR(200)      -- 描述
) TAGS (
    area_code       BINARY(24),
    area_name       NCHAR(32),
    system_code     BINARY(48),
    device_code     BINARY(48),
    device_name     NCHAR(64),
    device_type     BINARY(16),
    alarm_rule_id   BINARY(24)      -- 关联 MySQL mes_alarm_rule 主键
);
```

**关键点**：`alarm_code` / `event_kind` **必须是列，不能是 tag**。
tag 的值一旦建表就固定，而同一台设备会先后产生不同报警码——做成 tag 会退化成"一台设备一张报警子表"，永远只有一个码。

> **建表时实测坑（3.4.2.8）**：`event_type` 是 TDengine 保留字，用它做列名直接 `code=9728: syntax error`；
> 同理 `threshold` 虽然当前可用，但属高风险词，生产建议写 `threshold_val`。本文保留 `threshold`（已测可用）。

`threshold` 落库是刻意设计：阈值会随工艺调整，若只存在 MySQL 里，回看三个月前的报警就无法解释"当时为什么报"。

**恢复事件必须填 `duration_ms`**，这样"本月谁的报警时长最长"是一条 `SUM(duration_ms)`，不需要自连接。

### 5.5 汇总表

```sql
-- ---------- 小时汇总（窄表） ----------
USE paint_ts_hourly;

CREATE STABLE IF NOT EXISTS st_equip_hourly (
    ts          TIMESTAMP,      -- 窗口起始时刻（整点）
    avg_val     DOUBLE,
    max_val     DOUBLE,
    min_val     DOUBLE,
    std_val     DOUBLE,         -- 样本标准差（n-1），与 jac_stats 同口径
    p95_val     DOUBLE,         -- APERCENTILE(...,95)
    cnt         INT,            -- 窗口内读数个数
    expect_cnt  INT,            -- 理论个数（1 min 采样 = 60），用于算完整率
    run_ratio   FLOAT           -- 运行时长占比 0~1
) TAGS (
    area_code   BINARY(24),
    area_name   NCHAR(32),
    system_code BINARY(48),
    device_code BINARY(48),
    device_name NCHAR(64),
    device_type BINARY(16),
    metric_code BINARY(24),     -- 'temp_c' / 'vib_mm_s' / ...
    unit        BINARY(16)      -- '℃' / 'mm/s' / 'A' / 'rpm'
);

-- ---------- 日汇总 ----------
USE paint_ts_daily;

CREATE STABLE IF NOT EXISTS st_equip_daily (
    ts          TIMESTAMP,
    avg_val     DOUBLE,
    max_val     DOUBLE,
    min_val     DOUBLE,
    std_val     DOUBLE,
    p95_val     DOUBLE,
    cnt         INT,
    expect_cnt  INT,
    run_hours   FLOAT,          -- 运行小时数
    first_val   DOUBLE,         -- 当日首值（趋势起点）
    last_val    DOUBLE          -- 当日末值（趋势终点）
) TAGS (
    area_code   BINARY(24),
    area_name   NCHAR(32),
    system_code BINARY(48),
    device_code BINARY(48),
    device_name NCHAR(64),
    device_type BINARY(16),
    metric_code BINARY(24),
    unit        BINARY(16)
);
```

**为什么汇总表用窄表**：

- 汇总查询的形态是 `GROUP BY metric_code` + `ORDER BY ts`，窄表一行一个测点，直接聚合；
- 宽表聚合要写 6 段 `avg(temp_c), avg(vib_mm_s), ...`，每加一个测点就要改 SQL 和表结构；
- 行数差异不大：宽表 24 行/天/设备 vs 窄表 144 行/天/设备，但汇总表总量仅 4,160 行/天，可以忽略。

`unit` 作为 tag 是合法的：单位对一个测点恒定不变，且展示层直接取用，省掉应用层映射表
（这正是服务层 `services/ts.py` 为测点硬编码单位映射的原因）。

### 5.6 列字典（测点 → 列 → 单位 → 量程 → 报警）

| 源测点 | 列名 | 类型 | 单位 | 典型量程 | 建议报警阈值 | 备注 |
|---|---|---|---|---:|---|---|
| 温度 | `temp_c` | FLOAT | ℃ | 20~90（电机）；120~180（烘房风机） | 按 `system_kind` 分别配置 | 烘房与普通风机量程差 5 倍，**禁止全局阈值** |
| 轴承 | `bearing_index` | FLOAT | 无量纲 | 0~10 | 7.0 | 源里单独出现，语义待数据方确认（见 §7.3） |
| 轴承/温度 | `bearing_temp_c` | FLOAT | ℃ | 20~100 | 80 | 7 级嵌套，默认隔离 |
| 转速 | `speed_rpm` | FLOAT | rpm | 0~1,500 | 额定 ±10% | |
| 振动 | `vib_mm_s` | FLOAT | mm/s(RMS) | 0~11.2 | 4.5（B/C 界）/ 7.1（C/D 界） | 参考 ISO 10816，**须按设备功率与支撑刚度修正** |
| 不平衡 | `unbalance_um` | FLOAT | μm | 0~100 | 依动平衡等级 G2.5/G6.3 | 若现场给的是 mm/s² 需换算，注册表记单位 |
| 电流 | `current_a` | FLOAT | A | 0~1.1×额定 | 1.1×额定 / 三相不平衡 >10% | |
| （预留） | `voltage_v` | FLOAT | V | 380±10% | — | 未采集时恒 NULL |
| （派生） | `run_state` | TINYINT | 编码 | 0~3 | 状态 2 触发 | 由电流/转速联合判定 |
| （元数据） | `quality` | TINYINT | 编码 | 0~3 | — | 见 §8.5 |

> **为什么列名带单位**：TDengine **不支持列注释**（`COMMENT` 只在表/库级）。
> 列名是唯一能随数据一起走的语义载体。`temp_c` 比 `temp` 多 2 个字符，换来的是
> 三年后没人会把"轴端温度"和"烘箱温度"当成同一个字段——这正是 `P-TMP` 踩过的坑。

**拆列判据**：同一物理量在不同工艺下量程**跨一个数量级**才拆列（烘箱 ≈150 ℃ vs 槽液 ≈38 ℃
只差 3.82 倍，未跨数量级，故 `temp_c` 保持单列 + `system_kind` 区分）。
列比 tag 更强——列在语法层面就不允许混算。注意 `device_class`（`ASU/EAU/...`）是设备类型，
**不能**用来区分温度语义：同一个 `ASU` 下既有烘房风机（145 ℃）又有送风风机（62 ℃）。

### 5.7 tag 字典与基数

| tag | 类型 | 基数（520 设备） | 可变？ | 用途 |
|---|---|---:|---|---|
| `area_code` | BINARY(24) | 17 | 极低频 | 工段过滤、按工段聚合 |
| `area_name` | NCHAR(32) | 17 | 极低频 | 展示（避免前端再查字典） |
| `system_code` | BINARY(48) | 37 | 低频 | 系统级过滤（送风/排风/烘房） |
| `system_kind` | BINARY(16) | 6 | 低频 | "所有送风系统"这类跨工段查询 |
| `device_code` | BINARY(48) | 100 | 低频 | 设备定位（**必须与上两者组合**） |
| `device_name` | NCHAR(64) | 95 | 低频 | 展示 |
| `device_type` | BINARY(16) | 5 | 不变 | FAN/PUMP/ROBOT/ENV |
| `device_class` | BINARY(16) | 10 | 不变 | 阈值分组、同类设备对比 |
| `src_level` | TINYINT | 3 | 不变 | 血缘/审计 |

tag 表头总量 ≈ 9 个 tag × ~40 B = **360 B/张子表**，520 张共 ≈ 187 KB。可忽略。

### 5.8 演进规则

```sql
-- 新增一个测点（在线，元数据操作，不重写历史数据）
ALTER STABLE paint_ts.st_equip_metric ADD COLUMN vibration_acc_g FLOAT;

-- 已有子表自动继承新列；历史行为 NULL
-- 查询时用 FILL 或 COALESCE 处理

-- 新增 tag（在线）
ALTER STABLE paint_ts.st_equip_metric ADD TAG maintain_group NCHAR(16);
-- ⚠️ 新增 tag 后旧子表该 tag 为 NULL，必须回填：
ALTER TABLE paint_ts.d_spmt01_aru623fan061_ma1 SET TAG maintain_group = 'A组';

-- 修改某台子表的 tag 值（设备改名/换工段）
ALTER TABLE paint_ts.d_spmt01_aru623fan061_ma1 SET TAG device_name = '面漆送风机1#';

-- 清理某设备某段时间的错误数据
DELETE FROM paint_ts.d_spmt01_aru623fan061_ma1 WHERE ts >= '2026-11-01 00:00:00' AND ts < '2026-11-02 00:00:00';
```

**硬性约束**：

1. **不要 `DROP COLUMN`**。TDengine 支持但历史数据不可恢复，且应用层可能仍在读。
   废弃列改为"停止写入 + 文档标记 deprecated"。
2. **不要改列类型**。`FLOAT → DOUBLE` 需要重建表。选型时预留精度（用 `FLOAT` 存 0~2000 的量程，
   有效数字约 7 位，足够；只有累计量/金额才需要 `DOUBLE`）。
3. **`ALTER TABLE ... SET TAG` 不因子表名变化**。子表名一旦创建**无法重命名**，见 §6.5。

---

## 6. 子表命名与设备注册表

### 6.1 致命坑：`device_code` 不是全局唯一的

对附件 540 条唯一路径做 `(工段, 系统, 设备)` 三元组统计：

| 口径 | 数量 |
|---|---:|
| 物理设备实例 `(area, system, device)` | **100** |
| 设备编码数（含哨兵 `@SYSTEM`） | **73** |
| 跨 2+ 个实例的编码（含 `@SYSTEM`） | **16** |
| 跨 2+ 个**工段**的编码（含 `@SYSTEM`） | **15** |
| 只对应单一实例的编码 | 57 |

即 **27 个实例是与别的设备共用编码的**（`100 - 73`）。实测重复实例如下（全量 16 个，按重复度排序）：

| `device_code` | 出现处数 | 工段 | 具体系统 |
|---|---:|---|---|
| `@SYSTEM`（哨兵，无设备级） | **5** | 2#工位排风 / 套色喷房排风 / 面漆喷房排风 | `SPGM04-RCP01-VSE01`、`SPTS02-RCP01-VSE02`、`SPTS02-RCP02-VSE01`、`SPMT02-RCP02-VSE01`、`SPMT02-RCP04-VSE02` |
| `EAU104FAN061_MA1` | **4** | 中涂喷房排风 / 套色喷房排风 / 面漆喷房排风 | `SPZT02-RCP01-VSE01-VSE02`、`SPTS02-RCP01-VSE01-VSE02`、`SPTS02-RCP01-VSE02`、`SPMT02-RCP01-VSE02` |
| `EAU101FAN061_MA1` | 3 | 2#工位排风 / 套色喷房排风 / 面漆喷房排风 | `SPGM04-MCP-VSE01`、`SPTS02-RCP01-VSE01`、`SPMT02-RCP01-VSE01` |
| `EAU103FAN061_MA1` | 3 | 中涂喷房排风 / 套色喷房排风 / 面漆喷房排风 | `SPZT02-RCP01-VSE01-VSE02`、`SPTS02-RCP01-VSE02`、`SPMT02-RCP01-VSE01` |
| `EAU106FAN061_MA1` | 3 | 中涂喷房排风 / 套色喷房排风 / 面漆喷房排风 | `SPZT02-RCP01-VSE01-VSE02`、`SPTS02-RCP01-VSE01`、`SPMT02-RCP01-VSE02` |
| `ARU107FAN001_MA1` | 3 | 中涂烘房 / 套色烘房 / 面漆烘房 | `HFZ01-RCP02-VSE01`、`HFT01-MCP-VSE01`、`HFM01-MCP-VSE01` |
| `EA101FAN001_MA1` | 3 | 中涂烘房 / 套色预烘干 / 面漆预烘干 | `HFZ01-RCP02-VSE01`、`HFTS01-MCP-VSE01`、`HFMQS01-MCP-VSE01` |
| `EW101FAN001_MA1` | 3 | 中涂烘房 / 套色烘房 / 面漆烘房 | `HFZ01-RCP02-VSE02`、`HFT01-RCP02-VSE02/HFT01-RCP02-VSE02`、`HFM01-MCP-VSE01/HFM01-RCP02-VSE01`（后两路为 D2 双系统写法，其中套色那路的**两级系统完全相同**，必须去重，见 §7.1 步骤 3b） |
| `ASU605FAN061_MA1` | 2 | **同一工段内** | `SPGM01-MCP-VSE01`、`SPGM01-RCP01-VSE01` |
| `EAU102FAN061_MA1` | 2 | 套色喷房排风 / 面漆喷房排风 | `SPTS02-RCP01-VSE02`、`SPMT02-RCP01-VSE01` |
| `EAU105FAN061_MA1` | 2 | 套色喷房排风 / 面漆喷房排风 | `SPTS02-RCP01-VSE01`、`SPMT02-RCP01-VSE02` |
| `EAU107FAN061_MA1` | 2 | 套色喷房排风 / 面漆喷房排风 | `SPTS02-RCP02-VSE01`、`SPMT02-RCP02-VSE01` |
| `EAU108FAN061_MA1` | 2 | 中涂喷房排风 / 面漆喷房排风 | `SPZT02-RCP02-VSE01`、`SPMT02-RCP02-VSE01` |
| `EAU109FAN061_MA1` | 2 | 中涂喷房排风 / 套色喷房排风 | `SPZT02-RCP02-VSE01`、`SPTS02-RCP02-VSE01` |
| `OE101FAN001_MA1` | 2 | 套色预烘干 / 面漆预烘干 | `HFTS01-MCP-VSE01`、`HFMQS01-MCP-VSE01` |
| `OE102FAN001_MA1` | 2 | 套色预烘干 / 面漆预烘干 | `HFTS01-MCP-VSE01`、`HFMQS01-MCP-VSE01` |

> 重复的来源是**设计 BOM 复用**：三条喷房排风线选型相同，设备位号按模板复制，
> 但三维位号加上了线体前缀（`SPZT` / `SPTS` / `SPMT`），而 OPC UA 位号没加。
> 这不是数据录入错误，是**设计口径与自控口径不一致**，会长期存在，必须在存储层兼容。

**如果子表名只用 `device_code`**：`EAU104FAN061_MA1` 的 4 台物理风机数据会写进同一张表。
查"面漆喷房排风 EAU104 的振动"会混入中涂、套色的数据，而且**不报任何错**——
时间戳相同时后写直接覆盖前写（§8.3）。这是最危险的一类 bug：数据看起来完整，结论全错。

> 特别注意 `ASU605FAN061_MA1`：它的两处重复**在同一个工段内**，只是系统不同。
> 这意味着只加 `area_code` 前缀也不够——必须把 `system_code` 也存成 tag（虽然不进子表名）。

### 6.2 命名规则

```
子表名 = 'd_' + area_code + '_' + device_code            （全小写，非法字符转 '_'）
```

示例（均取自附件真实路径）：

| 物理设备 `(工段 / 系统 / 设备)` | 子表名 |
|---|---|
| 面漆喷房送风 / `SPMT01-RCP01-VSE01` / `ARU623FAN061_MA1` | `d_spmt01_aru623fan061_ma1` |
| 面漆喷房排风 / `SPMT02-RCP01-VSE02` / `EAU104FAN061_MA1` | `d_spmt02_eau104fan061_ma1` |
| 中涂喷房排风 / `SPZT02-RCP01-VSE01-VSE02` / `EAU104FAN061_MA1` | `d_spzt02_eau104fan061_ma1` |
| 套色喷房排风 / `SPTS02-RCP01-VSE02` / `EAU104FAN061_MA1` | `d_spts02_eau104fan061_ma1` |
| 1#工位送风 / `SPGM01-MCP-VSE01` / `ASU605FAN061_MA1` | `d_spgm01_asu605fan061_ma1` |
| 1#工位送风 / `SPGM01-RCP01-VSE01` / `ASU605FAN061_MA1` | `d_spgm01_asu605fan061_ma1_2` ❗同名冲突 |
| 前处理电泳 / `ED01-RCP02-VSE01` / `超滤循环泵2` | `d_ed01_p8f3a1c02`（哈希） |
| 2#工位排风 / `SPGM04-RCP01-VSE01` / **（无设备级）** | `d_spgm04_system` |
| 中涂喷房排风 / `SPZT02-RCP01-VSE01-VSE02` / `EAU103FAN061_MA1`（D1 嵌套） | 不建表，进隔离池 |

> 第 6 行是 §6.1 提到的"同工段内重复"。`area_code + device_code` 不够，
> 必须由**规则 6** 兜底加 `_2` 后缀。名字不好看，但**唯一性和稳定性**优先于可读性——
> 子表一旦建表就无法重命名（§6.5）。
>
> 若希望名字更可读，可把规则改为 `d_<area>_<system序号>_<device>`（如 `d_spgm01_rcp01_asu605fan061_ma1`），
> 但会拉长表名并吃掉 `BINARY(48)` 的余量，**不推荐**。

**规则细则**（按顺序执行）：

1. 全部转小写；
2. 只保留 `[a-z0-9_]`，其余（`#` `/` 空格 `-` `.` 中文 `×`）→ `_`；
3. 连续 `_` 合并为一个，首尾 `_` 去掉；
4. 长度 > 60 → 截断到 60 + `_` + `crc32(原编码)` 的 8 位十六进制；
5. 纯中文设备名 → `p_` + `crc32(中文名)` 8 位十六进制（稳定、与编码无关）；
6. 若生成的名字已被**另一个** `(area, system, device)` 占用 → 追加 `_2`、`_3`；
7. 生成结果写入注册表并**永久固定**。

> 规则 6 是最后一道保险。正常情况下 `area_code + device_code` 已足够唯一；
> 但若现场新增设备复用了旧编码，注册表必须能检测到冲突而不是默默覆盖。

### 6.3 建表模板

**子表必须在写入前创建**，不要依赖 `INSERT ... USING` 的自动建表：

```sql
-- 方式一：注册表批量下发（推荐）
CREATE TABLE IF NOT EXISTS paint_ts.d_spmt01_aru623fan061_ma1
    USING paint_ts.st_equip_metric
    TAGS ('SPMT01', '面漆喷房送风', 'SPMT01-RCP01-VSE01', 'SUPPLY',
          'ARU623FAN061_MA1', '面漆喷房送风机1#', 'FAN', 'ARU', 2);

-- 方式二：写入时自动建表（仅用于首次冒烟测试，生产禁用）
INSERT INTO paint_ts.d_spmt01_aru623fan061_ma1
    USING paint_ts.st_equip_metric
    TAGS ('SPMT01', '面漆喷房送风', 'SPMT01-RCP01-VSE01', 'SUPPLY',
          'ARU623FAN061_MA1', '面漆喷房送风机1#', 'FAN', 'ARU', 2)
    VALUES (1793491200000, 62.3, 1.8, NULL, 985.0, 3.12, 12.5, 18.4, NULL, 1, 0);
```

**为什么生产禁用 `INSERT ... USING`**：

1. 每批写入都要解析并比对 9 个 tag，吞吐下降 20~40%；
2. tag 写错（拼错工段名）会**静默建出一张新子表**，数据从此分裂；
3. 子表存在时的行为依赖版本（部分版本报错、部分版本忽略 tag），不可依赖。

### 6.4 设备注册表（MySQL 为真源）

TDengine 不存主数据（§3.5）。注册表放 MySQL：

```sql
-- MySQL jac_poc_mes 侧新增（示意，实际以现有设备台账为准）
CREATE TABLE mes_ts_point (
  point_id      BIGINT PRIMARY KEY AUTO_INCREMENT,
  area_code     VARCHAR(24)  NOT NULL,
  area_name     VARCHAR(64)  NOT NULL,
  system_code   VARCHAR(48)  NOT NULL,
  system_kind   VARCHAR(16)  NOT NULL,
  device_code   VARCHAR(64)  NOT NULL,
  device_name   VARCHAR(128) DEFAULT NULL,
  device_type   VARCHAR(16)  NOT NULL,
  device_class  VARCHAR(16)  NOT NULL,
  src_level     TINYINT      NOT NULL DEFAULT 2,
  src_path      VARCHAR(512) NOT NULL,      -- 原始 OPC UA sourcePath，血缘
  subtable_name VARCHAR(96)  NOT NULL,      -- 生成的 TDengine 子表名
  include_flag  TINYINT      NOT NULL DEFAULT 1,  -- 0=隔离/停用
  unit_map      JSON         DEFAULT NULL,  -- 测点→单位，解决现场量纲不一致
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_phys (area_code, system_code, device_code),
  UNIQUE KEY uk_sub  (subtable_name),
  UNIQUE KEY uk_src  (src_path)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

`uk_phys` 是**整个方案的地基**：它把"物理设备"定义为 `(area, system, device)`，
从数据库层面禁止 §6.1 的歧义再次发生。`uk_sub` 禁止两个物理设备抢同一个子表名。

### 6.5 设备改名 / 迁移 / 退役

| 情形 | 做法 | 影响 |
|---|---|---|
| 改中文名 | `ALTER TABLE ... SET TAG device_name='新名'` | 子表名不变，历史数据无需动 |
| 改工段/系统 | 同上，改 `area_code/system_code` tag；**子表名不变** | 子表名里的 area 前缀会变为"历史名"，**可接受的退化**（名字只要求唯一+稳定，不要求永远可读） |
| 设备退役 | `include_flag=0`，停止写入；数据按 `KEEP` 自然过期；提前清理用 `DELETE` | |
| 设备替换（新硬件同位置） | **新建子表** `..._v2`，旧表停写 | 保持设备身份连续性，不要复用旧表 |
| 编码写错需纠正 | 新建正确子表，`taosdump` 导出旧数据 + 重灌，或直接 `DELETE` 后重采 | 不要用 `SET TAG` 掩盖：tag 纠错但子表名仍是错的 |

---

## 7. 源路径规范化

采集层（OPC UA → MQTT/Kafka → TDengine）必须先做路径解析。这一层不做好，后面所有查询都不可信。

### 7.1 解析算法

```
输入: sourcePath (eg "江淮涂装车间 / 面漆喷房送风 / SPMT01-RCP01-VSE01 / ARU623FAN061_MA1 / 振动 / objectresult")

1. 按 '/' 分割，逐段 trim（源数据里分隔符两侧有空格，必须 trim）
2. 去掉末段 'objectresult'
3. 按剩余段数分派：
   len=5 → 正常：   [车间, area, system, device, param]
   len=4 → 缺设备级：[车间, area, system, param]          → D3
   len=6 → 二选一：
             a) 第5段 ∈ {不平衡,振动,轴承,温度} → 7 级嵌套 → D1
             b) 否则 → 双系统： [车间, area, sys1, sys2, device, param] → D2
   len=2 → 截断：   [车间, param]                        → D4
3b. D2 双系统去重（实测坑）：若 sys1 == sys2（例：套色烘房
   `HFT01-RCP02-VSE02/HFT01-RCP02-VSE02/EW101FAN001_MA1/振动`）→ 折叠为单系统。
   否则同一台物理设备会因写法不同生成两张子表，行数减半、曲线断成两段。
   combined_system = sys1 if sys1 == sys2 else sys1 + '/' + sys2
4. 校验 area ∈ 工段白名单（17 个），否则 → D4 异常池
5. 校验 system 匹配 ^[A-Z]{2,6}\d{2}-(MCP|RCP)\d{2}-VSE\d{2}(-VSE\d{2})?$
   不匹配且不是合法设备名 → 记 warning，仍入库（现场会有新命名）
6. 设备名规范化：若匹配 ^[A-Z0-9]+_MA\d$ 或 ^[A-Z0-9]+$ → 直接用小写；
   否则若含中文 → 走哈希子表名（D5）
7. 查注册表 (area, system, device, param) → 得到 subtable_name + 列名
8. 未命中注册表 → 不写库，落 quarantine 表 + 告警（防止拼写错误静默建表）
```

### 7.2 六类异常的处理

| # | 异常 | 判定 | 动作 | 落库位置 |
|---|---|---|---|---|
| D1 | 7 级嵌套（`不平衡/振动`、`轴承/温度`） | len=6 且第 5 段是六测点之一 | **隔离**，不写明细 | `paint_ts.st_src_quarantine` 或 MySQL 隔离表 |
| D2 | 双系统级 | len=6 且第 5 段是设备名 | `system_code` = 两级用 `/` 连接；`src_level=1` | 正常明细 |
| D3 | 缺设备级 | len=4 | `device_code='@SYSTEM'`，独立子表；`src_level=0` | 正常明细（单独子表） |
| D4 | 路径截断/工段非法 | len≤2 或 area 不在白名单 | **拒收**，计数 + 告警 | 异常池 |
| D5 | 纯中文设备名 | 设备名含 CJK | 哈希子表名 + 注册表映射 | 正常明细 |
| D6 | 重复块 | `(area,system,device,param)` 已存在 | 去重（保留首次） | 不重复建表 |

**为什么 D1 必须隔离而不是"合并到 vib_mm_s"**：

实测 `ASU105FAN061_MA1` 同时存在
`…/不平衡/振动/objectresult` 与 `…/振动/objectresult` 两条路径。
若都映射到 `vib_mm_s`，同一 `(子表, ts)` 的两条记录会互相覆盖（TDengine 同时间戳=更新），
结果是**一半的振动数据凭空消失**，且监控上一切正常。

同理 `轴承/温度` 若映射到 `bearing_temp_c`，会与未来可能接入的"轴承温度"主测点撞车。

> 处理原则：**语义不确定的测点，宁可隔离不可猜**。
> 2 条/540 条（0.37%，按原始行计 6/792）的数据，隔离成本极低；猜错的代价是整张表不可信。

**异常池表**（放 MySQL 更合适，量小且要人工处理；若坚持放 TDengine 可用）：

```sql
USE paint_ts;

CREATE STABLE IF NOT EXISTS st_src_quarantine (
    ts          TIMESTAMP,
    raw_path    NCHAR(512),
    reason      BINARY(32),     -- 'D1_NESTED' / 'D4_TRUNCATED' / 'D5_UNMAPPED'
    raw_value   DOUBLE,
    raw_unit    BINARY(16)
) TAGS (
    area_code   BINARY(24),
    device_code BINARY(48)
);
```

### 7.3 测点 → 列 映射表

| 源 param | 列 | 单位 | 状态 | 备注 |
|---|---|---|---|---|
| `温度` | `temp_c` | ℃ | ✅ 启用 | |
| `转速` | `speed_rpm` | rpm | ✅ 启用 | |
| `振动` | `vib_mm_s` | mm/s | ✅ 启用 | 确认是 RMS 还是峰值，写入注册表 `unit_map` |
| `电流` | `current_a` | A | ✅ 启用 | |
| `不平衡` | `unbalance_um` | μm | ✅ 启用 | 单位需现场确认（也可能是 mm/s²） |
| `轴承` | `bearing_index` | 无量纲 | ⚠️ 启用但**语义待确认** | 可能是轴承加速度包络值/冲击脉冲值；先入库，标注 `quality=2` |
| `轴承/温度` | `bearing_temp_c` | ℃ | ⛔ 隔离 | D1 |
| `不平衡/振动` | — | — | ⛔ 隔离 | D1，会与 `振动` 撞列 |

**`轴承` 字段的处置建议**：先按 `bearing_index` 入库并置 `quality=2`（可疑），
同时把原始路径与样例值发给设备方确认。确认后：
- 若是轴承温度 → `UPDATE` 历史数据到 `bearing_temp_c`，`bearing_index` 停用；
- 若是振动加速度 → 改列名为 `bearing_acc_g`（新建列 + 回灌）。

### 7.4 解析自检（落地时先跑这段）

```python
# 采集层单元自检：6 类异常必须各自命中预期分支
CASES = [
    # (sourcePath, 期望 area, 期望 system, 期望 device, 期望 column, 期望动作)
    ("江淮涂装车间 / 1#工位排风 / SPGM02-MCP-VSE01 / ASU106FAN061_MA1 / 温度 / objectresult",
     "SPGM02", "SPGM02-MCP-VSE01", "ASU106FAN061_MA1", "temp_c", "OK"),
    ("江淮涂装车间 / 1#工位排风 / SPGM02-RCP01-VSE01 / ASU105FAN061_MA1 / 不平衡 / 振动 / objectresult",
     "SPGM02", "SPGM02-RCP01-VSE01", "ASU105FAN061_MA1", None, "QUARANTINE_D1"),
    ("江淮涂装车间 / 面漆烘房 / HFM01-MCP-VSE01 / HFM01-RCP02-VSE01 / EW101FAN001_MA1 / 电流 / objectresult",
     "HFM01", "HFM01-MCP-VSE01/HFM01-RCP02-VSE01", "EW101FAN001_MA1", "current_a", "OK_D2"),
    ("江淮涂装车间 / 2#工位排风 / SPGM04-RCP01-VSE01 / 电流 / objectresult",
     "SPGM04", "SPGM04-RCP01-VSE01", "@SYSTEM", "current_a", "OK_D3"),
    ("江淮涂装车间 / 温度 / objectresult",
     None, None, None, None, "REJECT_D4"),
    ("江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE01 / 超滤循环泵2 / 振动 / objectresult",
     "ED01", "ED01-RCP02-VSE01", "超滤循环泵2", "vib_mm_s", "OK_D5"),
]
```

### 7.5 口径复现脚本（§1.2 的数字从哪来）

把上面那份设备元信息 md 丢进去，**必须打印出 §1.2 表格里的每一个数字**。
统计口径的三条硬规则（写错任一条，结果就对不上）：

1. **先去重再统计**：`sourcePath` 792 行里有 252 行是重复块 → 唯一路径 540；
2. **先剥 `objectresult` 再数段数**：不剥的话所有路径段数都 +1，D1/D2 会全部误判
   （这是第一版踩过的坑）；
3. **`D2` 的系统用 `sys1 + '/' + sys2` 合成一个 key**（§7.1 步骤 3b 去重后）。

```python
import re, collections

PARAM = {'温度', '轴承', '转速', '振动', '不平衡', '电流'}
AREACODE = {  # 工段中文名 → area_code（由系统编码前缀反推，见 §1.4）
    '1#工位送风': 'SPGM01', '1#工位排风': 'SPGM02', '2#工位排风': 'SPGM04',
    '中涂喷房送风': 'SPZT01', '中涂喷房排风': 'SPZT02', '中涂烘房': 'HFZ01',
    '前处理电泳': 'ED01', '喷漆室废气处理': 'WQT01', '套色喷房送风': 'SPTS01',
    '套色喷房排风': 'SPTS02', '套色烘房': 'HFT01', '套色预烘干': 'HFTS01',
    '调漆间送风': 'SPTQ01', '面漆喷房送风': 'SPMT01', '面漆喷房排风': 'SPMT02',
    '面漆烘房': 'HFM01', '面漆预烘干': 'HFMQS01',
}

paths = set()
for line in open('设备元信息.md', encoding='utf-8'):
    m = re.search(r'(江淮涂装车间\s*/\s*[^`|]*?objectresult)', line)
    if m:
        paths.add(re.sub(r'\s*/\s*', '/', m.group(1)).strip())   # 规则 1

inst, dev2inst = set(), collections.defaultdict(set)
params, cls = collections.Counter(), collections.Counter()

for p in paths:
    s = [x.strip() for x in p.split('/')]
    if s[-1] == 'objectresult':        # 规则 2：先剥哨兵
        s = s[:-1]
    n = len(s)
    if n < 2 or s[1] not in AREACODE:
        cls['D4'] += 1
        continue
    if n == 4 and s[3] in PARAM:                       # 缺设备级
        cls['D3'] += 1
        inst.add((s[1], s[2], '@SYSTEM'))
        dev2inst['@SYSTEM'].add((s[1], s[2]))
        params[s[3]] += 1
    elif n == 5 and s[4] in PARAM:                     # 标准形态
        cls['OK'] += 1
        inst.add((s[1], s[2], s[3]))
        dev2inst[s[3]].add((s[1], s[2]))
        params[s[4]] += 1
    elif n == 6 and s[5] in PARAM and s[4] in PARAM:   # 7 级嵌套
        cls['D1'] += 1
    elif n == 6 and s[5] in PARAM:                     # 双系统，规则 3
        cls['D2'] += 1
        sysc = s[2] if s[2] == s[3] else s[2] + '/' + s[3]
        inst.add((s[1], sysc, s[4]))
        dev2inst[s[4]].add((s[1], sysc))
        params[s[5]] += 1
    else:
        cls['OTHER'] += 1

multi = {k: v for k, v in dev2inst.items() if len(v) > 1}
print('唯一路径          :', len(paths))                       # 540
print('分类              :', dict(cls))                        # OK477 D2:48 D3:12 D1:2 D4:1
print('物理实例          :', len(inst))                        # 100
print('设备编码总数      :', len(dev2inst))                    # 73（含 @SYSTEM）
print('测点对            :', sum(params.values()))              # 537
print('跨实例编码数      :', len(multi))                       # 16
print('  涉及实例数      :', sum(len(v) for v in multi.values()))   # 43
print('  冗余实例数(k-1) :', sum(len(v) - 1 for v in multi.values()))  # 27
print('测点分布          :', dict(params.most_common()))
```

> **上线前最后一道校验**：脚本的 `len(inst)` 必须等于注册表 `mes_ts_point` 里
> 启用的物理实例数（§6.4）。两者不等 → 注册表漏了设备，`INSERT` 会落到隔离池，
> 表现为"某些设备一条曲线都没有"。

---

## 8. 写入接入

### 8.1 写入链路

```mermaid
flowchart LR
    A["OPC UA 服务器<br/>objectresult 节点"] --> B["采集网关<br/>路径解析 + 注册表查表"]
    B --> C{"命中注册表?"}
    C -- 否 --> Q["隔离池<br/>人工确认"]
    C -- 是 --> D["本地缓冲<br/>按子表分组 + 按 ts 排序"]
    D --> E["批量 INSERT<br/>500~2000 行/批"]
    E --> F[("TDengine<br/>st_equip_metric")]
    F --> G["调度器<br/>每小时聚合"]
    G --> H[("paint_ts_hourly")]
    H --> I["调度器<br/>每日聚合"]
    I --> J[("paint_ts_daily")]
```

### 8.2 批量写入模板

**单子表多行**（批内必须按 `ts` 升序）：

```sql
INSERT INTO paint_ts.d_spmt01_aru623fan061_ma1
VALUES
    (1793491200000, 62.3, 1.82, NULL, 985.0, 3.12, 12.5, 18.4, NULL, 1, 0)
    (1793491260000, 62.5, 1.84, NULL, 987.0, 3.15, 12.6, 18.5, NULL, 1, 0)
    (1793491320000, 62.1, 1.80, NULL, 983.0, 3.10, 12.4, 18.3, NULL, 1, 0);
```

**多子表混合**（一次请求写多台设备，减少 RPC 次数）：

```sql
INSERT INTO paint_ts.d_spmt01_aru623fan061_ma1
VALUES (1793491200000, 62.3, 1.82, NULL, 985.0, 3.12, 12.5, 18.4, NULL, 1, 0)
INTO paint_ts.d_spmt01_aru624fan061_ma1
VALUES (1793491200000, 58.9, 1.65, NULL, 972.0, 2.88, 11.9, 17.7, NULL, 1, 0);
```

**只写变化的列**（设备只上报部分测点时）：

```sql
INSERT INTO paint_ts.d_spmt01_aru623fan061_ma1 (ts, temp_c, current_a)
VALUES (1793491380000, 62.4, 18.6);
-- 未列出的列写入 NULL，不会覆盖已有值？—— 会覆盖。见 §8.3
```

> ⚠️ **重要**：TDengine 的写入是**整行覆盖**，不是列级 merge。
> 用列清单插入时，未列出的列会被写成 NULL。所以"部分测点上报"必须先在应用层补齐该行已有值，
> 或者用**周期性全列快照**（推荐：采集网关缓存在内存里，每批都发全列）。

### 8.3 幂等与重复时间戳

TDengine 3.x 对同一子表、同一时间戳的重复写入是**覆盖**（等效 UPDATE），后写覆盖先写。

这带来两个相反的效果：

| 好处 | 风险 |
|---|---|
| 采集重试天然幂等，不需要去重逻辑 | 两台物理设备误用同一子表名 → 数据静默互相覆盖（§6.1） |
| 补采历史数据不会产生重复行 | 部分列写入会把未列出的列清成 NULL（§8.2） |

**结论**：
1. 写入**必须全列**（NULL 也要显式写），避免列级覆盖；
2. 子表命名的唯一性（§6.2 规则 6）是幂等性的前提，必须有自动化校验；
3. 不要用"插入后查询条数"来验证写入成功——覆盖写入不会让条数增加。

### 8.4 乱序数据

TDengine 支持乱序写入，但代价是额外的文件查找与块重排。

| 乱序幅度 | 影响 | 应对 |
|---|---|---|
| 批内乱序 | 轻微 | **发送前按 `(子表, ts)` 排序**，成本几乎为零 |
| 秒~分钟级乱序（网络重传） | 可接受 | 正常写入 |
| 跨 `DURATION` 窗口乱序（>10 天） | 需要打开历史文件，IO 放大 | 采集网关本地缓冲，超过 1 天的数据走**单独补采通道**（夜间低峰） |
| 晚于 `KEEP` 的数据 | 直接被丢弃（或报错） | 补采前先检查时间范围 |

**补采建议**：把补采数据按 `DURATION` 窗口分组，一组一个事务，
并在补采前 `ALTER DATABASE paint_ts DURATION ...` 不做调整——直接接受 IO 放大，但限制并发（1~2 个补采任务）。

### 8.5 缺测处理

**不要补行**。缺测本身就是信息（设备停机/通讯中断），补出来的值会污染 SPC 与健康度。

正确做法：

| 场景 | 做法 |
|---|---|
| 采集失败 1~2 个点 | 不写。查询用 `FILL(prev)` 或 `FILL(LINEAR)` |
| 整段缺失（通讯中断） | 不写。用 `cnt / expect_cnt` 算完整率，低于 90% 的数据窗口在报表上标灰 |
| 上位机补发的历史值 | 写，`quality=1`，便于区分"实时采集"与"事后补采" |
| 人工录入（点检） | 写，`quality=3` |
| 传感器故障期间 | 不写。不要写 0——0 是合法测量值，会让趋势和报警彻底失真 |

完整率查询见 §9.7。

### 8.6 五条反模式

| # | 反模式 | 后果 | 正确做法 |
|---|---|---|---|
| 1 | 每来一个点就发一条 `INSERT` | 8.7 次/s 的 RPC，连接池打满；1 s 采样直接崩 | 批量 500~2000 行/语句 |
| 2 | 用 `INSERT ... USING` 自动建表 | tag 写错静默建新表，数据分裂 | 预建子表（§6.3） |
| 3 | 把报警写进测点宽表 | 99.9% 行带 NULL，且无法表达"恢复" | 独立事件表（§5.4） |
| 4 | 缺测补 0 或补上一个值 | 均值偏低、报警漏报、SPC 假受控 | 不补行 + `FILL`（§8.5） |
| 5 | 时间戳用本地时间字符串 | 时区/夏令时错乱，跨时区查询错 8 小时 | **统一存 UTC epoch ms**，展示层转本地 |

### 8.7 写入吞吐与批大小

| 采样 | 总行/s | 建议批大小 | 语句/s | 建议并发连接 |
|---|---:|---:|---:|---:|
| 1 min | 8.7 | 500（≈1 分钟攒批） | 0.02 | 1 |
| 10 s | 52 | 500 | 0.1 | 1~2 |
| 1 s | 520 | 1,000 | 0.5 | 2~4 |

批大小的约束：单条 SQL 文本 < 1 MB（TDengine 默认 `maxSQLLength`），
9 列 × 约 60 B/行 → 约 15,000 行是上限。取 1,000~2,000 留足余量。

### 8.8 本演示套件的灌入脚本

`poc_demo_data/scripts/load_tdengine.py` 是配套的**纯标准库**灌入器（第 8.1 节链路里
"批量 INSERT"那一步的落地版），不依赖 `taos` / `taosd` 客户端：

```bash
python scripts/load_tdengine.py output/tdengine/0*.sql     # 建库建表 → 子表 → 4 批数据 → 验收
python scripts/load_tdengine.py --dry-run output/tdengine/00_create_ddl.sql
```

它做三件事：剔除 `--` 注释行（REST 不接受注释与多语句混排）→ 按 `;` 切分 →
**一条一请求** `POST /rest/sql`（Basic `user/password`，或 `--token` 走
`Authorization: Taosd`）。失败语句会打印 `code` 并给出 §12 的排查提示。

> 与 `taos` CLI 最大的差别就是**一次只能发一条语句**——CLI 里能整文件 `source`，
> REST 不行；所以灌入当前实测约 1,008,000 行会拆成更多请求，按每批 75 条估算约 2,100 次，不是 4 次。

---

## 9. 查询样例

> 时间字面量统一用**带时区的 ISO-8601**（如 `2026-11-01T00:00:00+08:00`）。
> 不要写裸 `'2026-11-01'`——它会按**服务端时区**解释，跨时区部署时静默错 8 小时。
> 客户端版本较旧时改用 epoch 毫秒整数。

### 9.1 单设备 24 h 曲线（多测点一次取回）

```sql
SELECT ts, temp_c, speed_rpm, vib_mm_s, current_a, run_state
FROM paint_ts.st_equip_metric
WHERE device_code = 'ARU623FAN061_MA1'
  AND area_code  = 'SPMT01'
  AND ts >= '2026-11-01T00:00:00+08:00'
  AND ts <  '2026-11-02T00:00:00+08:00'
ORDER BY ts;
```

> 注意 `WHERE` 里必须带 `area_code`。只给 `device_code` 会扫到 1~3 张同名设备的子表（§6.1）。

### 9.2 多设备 1 小时对齐（看板主力查询）

```sql
SELECT _wstart AS win_start,
       device_code,
       AVG(temp_c)    AS temp_avg,
       MAX(vib_mm_s)  AS vib_max,
       AVG(current_a) AS cur_avg,
       COUNT(*)       AS n
FROM paint_ts.st_equip_metric
WHERE area_code = 'SPMT01'
  AND ts >= '2026-11-01T00:00:00+08:00'
  AND ts <  '2026-11-02T00:00:00+08:00'
PARTITION BY device_code
INTERVAL(1h)
FILL(prev);
```

### 9.3 当前值（走 `last_row` 缓存，微秒级）

```sql
-- 整个工段所有设备的最新一行
SELECT LAST_ROW(*) AS (ts, temp_c, speed_rpm, vib_mm_s, current_a, run_state)
FROM paint_ts.st_equip_metric
WHERE area_code = 'SPMT01'
PARTITION BY tbname;
```

> `PARTITION BY tbname` 而不是 `PARTITION BY device_code`：
> `tbname` 是子表伪列，保证"一台物理设备一行"，即使设备编码重复也不会被合并（§6.1）。

### 9.4 报警时长统计（本月谁最吵）

```sql
SELECT device_code,
       COUNT(*)                AS alarm_cnt,
       SUM(duration_ms) / 60000.0 AS total_minutes,
       MAX(duration_ms) / 60000.0 AS longest_minutes
FROM paint_ts.st_alarm_event
WHERE ts >= '2026-11-01T00:00:00+08:00'
  AND ts <  '2026-12-01T00:00:00+08:00'
  AND event_kind = 2                     -- 只看恢复事件（已闭环）
GROUP BY device_code
ORDER BY total_minutes DESC
LIMIT 20;
```

### 9.5 数据完整率（按设备·按天）

```sql
SELECT _wstart AS day_start,
       device_code,
       COUNT(*)     AS actual,
       1440         AS expected,          -- 1 min 采样
       COUNT(*) * 100.0 / 1440 AS completeness_pct
FROM paint_ts.st_equip_metric
WHERE ts >= '2026-11-01T00:00:00+08:00'
  AND ts <  '2026-11-08T00:00:00+08:00'
PARTITION BY device_code
INTERVAL(1d)
HAVING completeness_pct < 90;
```

> `HAVING` 在 TDengine 3.x 的窗口聚合里可用；若版本不支持，
> 用子查询包一层：`SELECT * FROM ( ... ) WHERE completeness_pct < 90;`

### 9.6 工况分区：按运行状态分别统计振动

```sql
SELECT _wstart AS win_start,
       device_code,
       AVG(vib_mm_s) FILTER (WHERE run_state = 1) AS vib_running,
       AVG(vib_mm_s) FILTER (WHERE run_state = 0) AS vib_idle
FROM paint_ts.st_equip_metric
WHERE ts >= '2026-11-01T00:00:00+08:00'
  AND ts <  '2026-11-02T00:00:00+08:00'
PARTITION BY device_code
INTERVAL(1h);
```

> `FILTER (WHERE ...)` 是标准 SQL 聚合过滤，可读性最好。**TDengine 3.3 是否支持需实测确认**；
> 若不支持或不放心，直接用等价的 `AVG(CASE WHEN run_state=1 THEN vib_mm_s END)`，
> 后者在 3.0 起就稳定可用，**建议生产代码统一用 CASE WHEN**。

### 9.7 数据缺口检测（找出通讯中断）

```sql
SELECT ts, gap_ms
FROM (
    SELECT ts, DIFF(ts) AS gap_ms
    FROM paint_ts.st_equip_metric
    WHERE device_code = 'ARU623FAN061_MA1'
      AND area_code  = 'SPMT01'
      AND ts >= '2026-11-01T00:00:00+08:00'
      AND ts <  '2026-11-02T00:00:00+08:00'
)
WHERE gap_ms > 300000;      -- 间隔 > 5 分钟（正常 1 分钟）
```

### 9.8 通道级统计（一次出所有设备的所有测点）

```sql
SELECT device_code,
       COUNT(*)          AS n,
       AVG(temp_c)       AS temp_avg,
       STDDEV(temp_c)    AS temp_std,      -- 样本标准差 n-1
       APERCENTILE(temp_c, 95) AS temp_p95,
       SPREAD(temp_c)    AS temp_spread,   -- max - min
       MIN(ts)           AS first_ts,
       MAX(ts)           AS last_ts
FROM paint_ts.st_equip_metric
WHERE area_code = 'SPMT01'
  AND ts >= '2026-11-01T00:00:00+08:00'
  AND ts <  '2026-11-08T00:00:00+08:00'
GROUP BY device_code;
```

### 9.9 退化趋势（预测维护用）

```sql
-- 对“日均值”序列做线性回归，斜率 = 每天变化量
SELECT LEASTSQUARES(avg_val, 1, 1, 1) AS (slope, intercept)
FROM paint_ts_daily.st_equip_daily          -- 用日汇总回归，比 1440 行/天的明细快且抗噪
WHERE device_code = 'EAU104FAN061_MA1'
  AND area_code   = 'SPZT02'
  AND metric_code = 'vib_mm_s'
  AND ts >= '2026-09-01T00:00:00+08:00'
  AND ts <  '2026-12-01T00:00:00+08:00';
```

> `LEASTSQUARES(expr [, start_val [, step_val [, no_of_sec]]])` 返回 `(slope, intercept)` 两列，
> 时间轴是**隐式**的（不需要把 `ts` 当参数传）——传 `ts` 会报类型/签名错误。
> 上面的 `slope` 即“每个采样步长的变化量”，日汇总下单位是 `mm/s per day`。
>
> 具体参数语义（`start_val`/`step_val` 的单位）**各版本略有差异，需实测确认**。
> 若版本不支持或行为不符预期，降级为应用层 `numpy.polyfit`（日数据量级 365 行/设备，成本可忽略）。
> 趋势斜率判据建议：连续 14 天 `slope > 0.02 mm/s·day⁻¹` → 预警。

### 9.10 跨工段对比（tag 聚合）

```sql
SELECT area_name,
       AVG(temp_c)  AS temp_avg,
       MAX(vib_mm_s) AS vib_max,
       COUNT(*)     AS n
FROM paint_ts.st_equip_metric
WHERE ts >= '2026-11-01T00:00:00+08:00'
  AND ts <  '2026-11-02T00:00:00+08:00'
GROUP BY area_name
ORDER BY vib_max DESC;
```

> 按 tag 聚合无需 `PARTITION BY`，直接 `GROUP BY`；
> 这是宽表 + 一个超级表设计最直接的收益——17 个工段一条 SQL。

---

## 10. 降采样与生命周期

### 10.1 三层数据流

```
明细 paint_ts.st_equip_metric        KEEP 365d
    │  每小时 :00 聚合（调度器）
    ▼
小时 paint_ts_hourly.st_equip_hourly KEEP 730d
    │  每日 00:10 聚合
    ▼
日   paint_ts_daily.st_equip_daily   KEEP 3650d
```

### 10.2 用调度器还是 `CREATE STREAM`

| 方案 | 优点 | 缺点 | 本方案 |
|---|---|---|---|
| 应用调度器（`core/scheduler.py` + APScheduler） | 逻辑可读、可重跑、可补算、可单测；不受版本限制 | 需要自己处理幂等与断点 | ✅ **采用** |
| `CREATE STREAM`（TDengine 流计算） | 库内执行、延迟低 | 触发时机与乱序语义复杂，社区版行为随版本变化；重算历史要重建流 | POC 后评估 |

**为什么先不用 STREAM**：

1. 汇总必须能**重算**（改了口径、发现漏数）。流计算的重算是"删表重建流"，运维复杂度高；
2. 乱序数据到达时，流窗口的触发时机难以预测，容易出现"小时表已封口但明细还在补"；
3. 本项目已有成熟的调度器与任务台账（`jac_inspect_task`），复用它比重学一套流语义划算。

**幂等要求**：汇总任务必须是"先删该窗口再插入"，或"按 `(子表, ts)` 覆盖写"（后者天然幂等，推荐）。

### 10.3 保留期到期行为

- `KEEP` 到期后，TDengine **按数据文件整块删除**。所以过期粒度 = `DURATION`。
  `DURATION 10` + `KEEP 365` → 实际保留 365~375 天，不会精确到天。
- 想更细的过期粒度只能减小 `DURATION`（代价是文件数增加）。
- `KEEP` 调小**不会立即删除**历史数据，但新数据不会被拒绝；已过期数据在下次文件滚动时清理。
- 需要立即清理用 `DELETE FROM ... WHERE ts < ...` 或 `TRIM DATABASE paint_ts;`（后者清空整库）。

### 10.4 是否需要 `st_equip_metric` 的 10 分钟降采样层

**不需要**。理由：

- 1 min → 1 h 的聚合已覆盖看板需求；
- 10 min 层只省 6 倍行数（6 MB/天 → 1 MB/天），但多一层要维护、要对齐、要重算；
- 明细保留 365 天，一年内的任意粒度查询都能直接下推。

只有当明细采样到 **1 s**（131 GB/年）时，才建议加 1 min 降采样层。届时按 §2.3 重算 `DURATION`。

---

## 11. 运维

### 11.1 权限（对齐本项目"技能层只读"约定）

```sql
CREATE USER jac_reader PASS '***';
GRANT READ ON paint_ts.*        TO jac_reader;
GRANT READ ON paint_ts_hourly.* TO jac_reader;
GRANT READ ON paint_ts_daily.*  TO jac_reader;

CREATE USER jac_writer PASS '***';
GRANT WRITE ON paint_ts.* TO jac_writer;
```

> 3.3.x 的 `GRANT ... ON db.*` 语法；若报错，降级为 `GRANT READ ON paint_ts TO jac_reader`。
> 采集账号**只给 `paint_ts` 的 WRITE**，不给 `DROP`/`ALTER`——防止采集程序 bug 删库。

### 11.2 必备监控项

| 指标 | 查询/命令 | 告警阈值 |
|---|---|---|
| vgroup 状态 | `SHOW VGROUPS;` | 出现 `offline` |
| 子表分布 | `SHOW TABLE DISTRIBUTED st_equip_metric;` | 单 vgroup 表数 > 其他 3 倍（倾斜） |
| 库参数 | `SHOW CREATE DATABASE paint_ts;` | 与 §4.2 不一致 |
| 磁盘占用 | `du -sh /var/lib/taos/vnode/vnode*/` | > 磁盘 70% |
| 写入延迟 | 采集端 P99 写耗时 | > 1 s |
| 数据延迟 | `SELECT MAX(ts) FROM st_equip_metric;` 对比 `NOW` | > 5 min |
| 子表数异常增长 | `SELECT COUNT(*) FROM information_schema.ins_tables WHERE db_name='paint_ts';` | 一天内新增 > 5 |
| 隔离池增长 | `SELECT COUNT(*) FROM st_src_quarantine WHERE ts >= NOW - 1d;` | > 100/天 |

**"子表数异常增长"是最重要的一条**：正常情况下子表数应该恒等于注册表的 `include_flag=1` 行数。
一旦增长，说明有人在用 `INSERT ... USING` 拼错 tag 建了新表（§8.6 反模式 2）。

### 11.3 备份

```bash
# 逻辑备份（可跨版本、可选择性恢复）
taosdump -h 127.0.0.1 -D paint_ts        -o /data/backup/paint_ts_$(date +%F)
taosdump -h 127.0.0.1 -D paint_ts_daily  -o /data/backup/daily_$(date +%F)

# 恢复
taosdump -i /data/backup/paint_ts_2026-12-03
```

**备份策略**：

| 数据 | 频率 | 保留 | 方式 |
|---|---|---|---|
| `paint_ts_daily` | 每周 | 12 份 | `taosdump`（数据量小，秒级） |
| `paint_ts_hourly` | 每月 | 6 份 | `taosdump` |
| `paint_ts` 明细 | 每月 | 3 份 | 文件级快照（`FLUSH DATABASE` 后 `rsync` vnode 目录）或 `taosdump` |

> `taosdump` 对千万级以上数据很慢（单线程逐行导出）。明细库优先用**文件级快照**：
> `FLUSH DATABASE paint_ts;` 让内存数据落盘，然后 `rsync -a /var/lib/taos/vnode/ /backup/`。
> 恢复时必须停库并保持 vnode 目录结构一致。

### 11.4 扩容路径

| 瓶颈 | 手段 | 影响 |
|---|---|---|
| 磁盘 | `ALTER DATABASE paint_ts KEEP 180;` 缩短保留期 | 只影响后续，历史按文件滚动删除 |
| 写入吞吐 | 加 vgroup：`ALTER DATABASE paint_ts VGROUPS 16;` | 在线操作，会触发数据重分布，建议低峰执行 |
| 查询并发 | 同上（更多 vgroup = 更多并行度）+ 前端加缓存 | |
| 单机极限 | 迁三节点集群（附录 A） | 需 `taosdump` 导出 + 重新建库 + 导入 |

---

## 12. 落地核对清单

按顺序执行，每步都应有预期结果。

### 12.1 建库后

```sql
-- 1. 三个库都在，参数正确
SHOW DATABASES;
SHOW CREATE DATABASE paint_ts;
-- 预期：PRECISION ms / DURATION 10 / KEEP 365 / VGROUPS 8 / COMP 2
SHOW CREATE DATABASE paint_ts_hourly;
-- 预期：DURATION 243d / KEEP 730d / SS_KEEPLOCAL 1051200m（=730d）
SHOW CREATE DATABASE paint_ts_daily;
-- 预期：DURATION 1216d / KEEP 3650d / SS_KEEPLOCAL 5256000m（=3650d）
-- 报 code=9753 说明 SS_KEEPLOCAL 没起作用，回看 §4.2 注释

-- 2. 超级表结构正确
USE paint_ts;
SHOW STABLES;
SHOW CREATE STABLE st_equip_metric;

-- 3. vgroup 健康
SHOW VGROUPS;
-- 预期：8 行，status=ready，无 offline
```

### 12.2 建子表后

```sql
-- 4. 子表数与注册表一致
SELECT COUNT(*) FROM information_schema.ins_tables
WHERE db_name = 'paint_ts' AND stable_name = 'st_equip_metric';
-- 预期：= MySQL 里 SELECT COUNT(*) FROM mes_ts_point WHERE include_flag=1

-- 5. 没有"野生"子表（tag 拼错建出来的）
--    白名单必须与 §1.4 的 17 个 area_code 完全一致，且注意 SPGM03 不存在
SELECT table_name, tag_value
FROM information_schema.ins_tags
WHERE db_name = 'paint_ts'
  AND stable_name = 'st_equip_metric'
  AND tag_name = 'area_code'
  AND tag_value NOT IN ('SPGM01','SPGM02','SPGM04','SPZT01','SPZT02',
                        'SPTS01','SPTS02','SPMT01','SPMT02',
                        'HFZ01','HFT01','HFTS01','HFM01','HFMQS01',
                        'WQT01','SPTQ01','ED01');
-- 预期：0 行。非 0 → 有拼错的工段编码，立即停写排查

-- 5b. 子表名唯一性（防两个物理设备抢同一张表）
SELECT table_name, COUNT(*) AS dup_tag_rows
FROM information_schema.ins_tags
WHERE db_name = 'paint_ts' AND stable_name = 'st_equip_metric'
GROUP BY table_name
HAVING dup_tag_rows <> 9;          -- 应有 9 个 tag
-- 预期：0 行
```

### 12.3 灌数后

```sql
-- 6. 行数与理论值对齐（1 min × 1 天 × 单设备）
SELECT COUNT(*) FROM paint_ts.st_equip_metric
WHERE ts >= '2026-11-01T00:00:00+08:00' AND ts < '2026-11-02T00:00:00+08:00';
-- 预期：设备数 × 1440 × 完整率

-- 7. 单子表行数分布（发现"某设备写了 N 倍数据"）
--    ⚠️ 必须按 tbname 分组，不能按 device_code：
--    device_code 不唯一（73 vs 100），按它分组会把 4 台 EAU104 合并成 1 行
SELECT tbname, device_code, COUNT(*) AS n
FROM paint_ts.st_equip_metric
WHERE ts >= '2026-11-01T00:00:00+08:00' AND ts < '2026-11-02T00:00:00+08:00'
GROUP BY tbname, device_code
ORDER BY n DESC
LIMIT 10;
-- 预期：都在 1440 附近。出现 2880/4320/5760 → 多台物理设备共用了子表（§6.1）

-- 7b. 同一 device_code 是否对应多张子表（这是正常的，但项目要心里有数）
SELECT device_code, COUNT(DISTINCT tbname) AS subtable_cnt
FROM paint_ts.st_equip_metric
WHERE ts >= '2026-11-01T00:00:00+08:00' AND ts < '2026-11-02T00:00:00+08:00'
GROUP BY device_code
HAVING subtable_cnt > 1
ORDER BY subtable_cnt DESC;
-- 预期：EAU104FAN061_MA1=4；EAU101/EAU103/EAU106/ARU107/EA101/EW101 各=3；
--       ASU605/EAU102/EAU105/EAU107/EAU108/EAU109/OE101/OE102 各=2；
--       `@SYSTEM`=5（哨兵，每个无设备级的系统一张表）→ 共 16 个编码
-- 与 §6.1 表逐行对比：少了 → 有设备没建表；多了 → 子表名生成规则有 bug

-- 8. 物理存储实际占用（与 §2.2 规划值对比，偏差应 <50%）
SHOW TABLE DISTRIBUTED st_equip_metric;
```

```bash
# 9. 操作系统层面看单 vnode 占用
du -sh /var/lib/taos/vnode/vnode*/
```

### 12.4 性能验收（用 taosBenchmark 造 30 天数据）

```bash
# 造数：520 子表 × 6 列 × 43200 行（30 天 × 1440）
taosBenchmark -I stmt -n 43200 -t 520 -y
```

| 查询 | 目标 | 说明 |
|---|---|---|
| §9.1 单设备 24h | < 50 ms | 单子表扫描 1440 行 |
| §9.2 工段 24h × 1h 窗口 | < 300 ms | 约 30 台设备 × 1440 行 |
| §9.3 `LAST_ROW` 全工段 | < 20 ms | 走 `last_row` 缓存 |
| §9.10 全库 1 天按工段聚合 | < 800 ms | 520 表 × 1440 行 ≈ 75 万行 |
| 写入 1,000 行/批 | < 100 ms | |

未达标时的排查顺序：① `SHOW CREATE DATABASE` 确认 `DURATION`/`COMP` 生效；
② `SHOW TABLE DISTRIBUTED` 看 vgroup 是否倾斜；③ `EXPLAIN` 看是否走了全表扫描；
④ 确认 `WHERE` 是否带上了 tag 条件（不带 tag 会扫所有子表）。

---

## 13. 历史口径说明

本项目早期曾并行验证过一套窄表时序口径（一测点一行、`param_code` 当 tag、5 分钟采样）。
该口径已**整体下线**——代码、脚本、字典里均不再存在，此处只留两条用沉没成本换来的结论：

1. 测点码的双语义（`P-TMP` 同时指轴端温度与烘箱温度）必须结构性消除：
   列名自带单位 + `system_kind` 分组（§5.6），而不是靠查询时"记得过滤"；
2. 涂装参数结果属于**事件**而非设备测点，留在 MySQL（§5.5），不进时序库。

---

## 14. 附录

### 附录 A · 三节点集群参数

单机跑满后的升级路径。三节点要求：3 台同配置机器、时间同步（chrony）、万兆内网。

```sql
CREATE DATABASE IF NOT EXISTS paint_ts
    PRECISION   'ms'
    DURATION    10
    KEEP        365
    VGROUPS     8
    BUFFER      128
    CACHEMODEL  'last_row'
    CACHESIZE   2
    COMP        2
    WAL_LEVEL   1
    REPLICA     3            -- ← 唯一必须改的参数
    MAXROWS     4096
    MINROWS     100
    STT_TRIGGER 4;
```

| 项 | 单机 | 三节点 |
|---|---|---|
| `REPLICA` | 1 | **3** |
| `VGROUPS` | 8 | 8（每 vgroup 3 副本，共 24 个 vnode 进程） |
| 写放大 | 1× | 3×（WAL + 数据） |
| 磁盘需求 | 1× | 3×（每节点都存全量副本） |
| 故障切换 | 无 | 任一节点宕机，vgroup leader 自动选举 |
| 最低节点数 | 1 | 3（`REPLICA 3` 需要 ≥3 个 dnode） |

**多级存储**（冷热分层，3.3 企业版特性，社区版需确认）：

```sql
-- 若版本支持：最近 30 天在 SSD，更早在 HDD
CREATE DATABASE paint_ts
    ...
    SS_KEEP_DURATION 30      -- SSD 保留 30 天
    SS_CHUNKSIZE 8;          -- 每 8 个文件迁移一级
```

> 社区版是否支持 `SS_*` 参数**以实际版本为准**，不要照抄。

### 附录 B · 振动波形 / 频谱（本期不做）

本方案存的是**特征值**（`vib_mm_s` RMS、`unbalance_um`），不是原始波形。
若后续要做频谱分析/包络解调：

| 项 | 波形数据 | 本方案（特征值） |
|---|---|---|
| 采样率 | 10~50 kHz/通道 | 1 次/分钟 |
| 单点大小 | 1~10 秒 × 50 kHz × 4 B ≈ **0.2~2 MB** | 4 B |
| 日增量（20 个关键设备） | **4~40 GB/天** | 6 MB/天 |
| 存储选型 | 对象存储（Parquet）+ 元数据入 TDengine，或 `PRECISION 'us'` 独立库 | TDengine |

**建议**：TDengine 只存"波形文件的元数据"（文件 URI、采集时刻、特征值、诊断结论），
原始波形放对象存储。不要把 MB 级 BLOB 写进时序库——会摧毁压缩率与查询性能。

### 附录 C · 待确认问题（需业务/设备方回答）

| # | 问题 | 影响 | 默认处置 |
|---|---|---|---|
| 1 | `轴承` 字段到底是温度、加速度还是无量纲冲击值？ | 决定列名与阈值 | 先入 `bearing_index` + `quality=2` |
| 2 | `不平衡` 的单位是 μm 还是 mm/s²？ | 决定阈值量级 | 注册表 `unit_map` 记录，先按 μm |
| 3 | `振动` 是 RMS 还是峰值？ | 差 1.414 倍 | 按 RMS（ISO 10816 口径） |
| 4 | 采样周期最终是 1 min 还是 5 min？ | 决定 `DURATION`（10 vs 30） | 按 1 min 设计，5 min 时改 `DURATION 30` |
| 5 | 是否 24 h 连续采集？ | 行数 ×0.69 或 ×1 | 按 24 h 保守估算 |
| 6 | 17 个工段之外是否还有新增？ | tag 基数与白名单 | 白名单可扩，但要同步核对接线 |
| 7 | 是否需要保留原始 OPC UA 节点串？ | 注册表 `src_path` 长度 | 保留（`VARCHAR(512)`） |
| 8 | 报警阈值由谁维护？ | 放 MySQL 还是配置文件 | 建议 MySQL `mes_alarm_rule`，TDengine 只存快照 |

### 附录 D · 术语

| 术语 | 含义 |
|---|---|
| 超级表 / STable | 一类数据的模板，定义列与 tag；本身不存数据 |
| 子表 | 超级表的一个实例，对应一台物理设备；tag 值在子表上唯一确定 |
| tag | 子表的静态属性，存于表头，不占行空间；用于过滤与分组 |
| 列 / column | 随时间变化的测量值 |
| vnode / vgroup | 虚拟节点 / 虚拟节点组，是复制与负载均衡的单位 |
| `DURATION` | 一个数据文件覆盖的时间跨度 |
| `KEEP` | 数据保留天数 |
| `MAXROWS` | 一个数据块的最大行数 |
| STT | 后台数据文件合并（类似 LSM 的 compaction） |
| `tbname` | 子表名伪列，可在 `PARTITION BY` / `GROUP BY` 中使用 |

### 附录 E · 一页速查

```
库：paint_ts(365d) / paint_ts_hourly(730d) / paint_ts_daily(3650d)
表：st_equip_metric(宽) / st_env_metric(宽) / st_alarm_event(事件) / st_equip_hourly(窄) / st_equip_daily(窄)
子表名：d_<area>_<device>
关键参数：PRECISION 'ms' · DURATION 10 · KEEP 365 · VGROUPS 8 · BUFFER 128
          CACHEMODEL 'last_row' · COMP 2 · WAL_LEVEL 1 · REPLICA 1 · MAXROWS 4096
时间：一律 UTC epoch ms；查询用带时区 ISO-8601
禁止：按工段分库 · 用 device_code 单独做子表名 · 报警混进测点表 · 缺测补 0 · 部分列写入
```
