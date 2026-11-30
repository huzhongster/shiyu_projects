# 数据质量检查项总表（C01–C13）

> 阈值一律来自 `conf/cc_thresholds.json` → `data_quality`，脚本里**不写死**任何
> 判定线。改阈值前先在本文件里补上依据，否则下一个维护者会在「为什么 2% 算告警
> 而 5% 才算失败」上卡住。

## 判定级别

| 级别 | 含义 | 下游动作 |
|---|---|---|
| `PASS` | 符合预期 | 正常分析 |
| `WARN` | 偏离但可继续 | 可以出结论，**每条结论必须带告警说明** |
| `FAIL` | 结构性错误 | **禁止出结论**，只回报问题与定位 |
| `INFO` | 口径缺口（业务侧） | 不参与判定，但影响能说什么话 |
| `SKIP` | 缺数据无法判定 | 明说「无法判定」，不许当成 PASS |

总判定取最差级别（`FAIL > WARN > PASS`），`INFO`/`SKIP` 不参与。

## 逐项判据

### C01 连通性与数据可读

能对主表 `changcheng_line_ts/equipment_ts` 取到时间边界即通过。

失败最常见原因是凭证：`CC_INFLUXDB_TOKEN` 没导出、`.env` 里的
`INFLUXDB_URL=http://host.docker.internal:8086` 在宿主机上解析不了。

### C02 存储模型（tag / field 集合）

| | 期望值 |
|---|---|
| tags | `dataType`, `deviceId`, `paramCode`（**只有这 3 个**） |
| fields | `arriveLagMs`, `batchId`, `paramValue`, `shift` |

期望值来自 `data_quality.invariants.expected_tags / expected_fields`。

为什么不许多也不许少：

* **多 tag** → 序列基数翻倍，`group()` 语义改变，历史查询结果对不上；
* **多 field** → 下游 `mean()`/`count()` 会把非测量字段算进去（`arriveLagMs`
  是延迟不是取值），行数也会凭空翻倍；
* **少 field** → 下游读到 `null`，静默出错。

探测方式不能信 `schema.measurementTagKeys` / `schema.measurementFieldKeys`
（InfluxDB 2.1.1 OSS 实测前者只返回 `_start/_stop`，后者返回 0 行），
实际用 `keys()` + `distinct(column:"_field")`。

### C03 预留 measurement 为空

`equipment_status` / `equipment_alarm` 必须 0 行。期望值来自
`invariants.reserved_measurements_empty`。

这两张表的 schema 已经在 `tsdb_schema.py` 里定义好了（tag 分别是
`deviceId,stateCode` 与 `deviceId,alarmCode`），但上游 MES **还没开始推**。
一旦它们有数据而 schema 没同步，可用率分母、报警 Top-N 全都会算错。

### C04 行数对账

```
主表 208,527 + 拒收表 4,320 == CSV 212,847
```

期望值取自 `dict/point_dictionary.json` 的 `rowCount`（CSV 快照口径）。

容差：差值 `> max(10, 0.1%)` 判 FAIL，否则 WARN。FAIL 基本等于「导入中断」。
注意主表行数要按单一 field 过滤统计，否则 `arriveLagMs` 等字段会让数字翻几倍。

### C05 series 覆盖（应有 vs 实有）

期望集合 = 字典里全部点位 **减去** `valueMode == "all_invalid"` 的点位（3 个）。
实有集合 = 库里实际出现过的 `(deviceId, paramCode)`。

* 全无效点位竟然有数据 → FAIL（说明拒收过滤没生效，均值会被 `-1e7` 污染）；
* 缺 series / 多 series → FAIL。

当前：`75 = 78 − 3`。

### C06 时间范围与跨度

必须落在 `2026-08-01`，跨度约 24h。实测 `00:00:01 → 23:59:58`。

时间口径陷阱：`collectTime` 是 epoch 毫秒且**没有时区偏移**，落库按 UTC 处理，
展示统一 UTC+8。若某次导入把 `collectTime` 当本地时间，跨度会刚好错 8 小时。

### C07 逐小时覆盖

24 个小时桶都必须非空。做法：

```flux
|> aggregateWindow(every: 1h, fn: count, createEmpty: false, timeSrc: "_start")
|> keep(columns: ["_time"]) |> group() |> distinct(column: "_time")
```

行数在 Python 里数。**不能**对 `distinct(_time)` 的结果做 `count()`——
`distinct` 出来的 `_value` 是 time 类型，`count()` 会报
`unsupported aggregate column type time`。

### C08 逐 series 行数对账（最硬的一项）

对每条 series：实到行数 vs 字典 `count − invalidRows`。任一条低于
`min_ratio`(0.90) 判 FAIL。合计相等但分布不同判 WARN。

**为什么不用「采样间隔推算理论样本数」**（早期版本的做法，已废弃）：

现场点位是**非均匀采样**（值变化才上报），间隔中位数完全代表不了样本总量。
实测反例（数据来自当前 `dict/point_dictionary.json`）：

| series | intervalP50 | 24h 实到样本 | 按间隔算的理论值 | 比值 |
|---|---|---|---|---|
| `RE_S_I_A` | 3,000ms | 6,019 | 28,800 | **20.9%** |
| `Y_AXIS_LOAD` | 3,001ms | 6,311 | 28,790 | 21.9% |
| `X_AXIS_LOAD` | 3,001ms | 6,808 | 28,790 | 23.6% |
| `Z_AXIS_LOAD` | 3,000ms | 10,312 | 28,800 | 35.8% |
| `S_AXIS_LOAD` | 3,000ms | 10,502 | 28,800 | 36.5% |
| `FEED_RATE` | 3,000ms | 11,493 | 28,800 | 39.9% |
| `A_AXIS_LOAD` | 8,999ms | 5,014 | 9,601 | 52.2% |
| `AT_P_NMUL_A` | 3,000ms | 28,697 | 28,800 | 99.6% |
| `B_AXIS_LOAD` | 60,000ms | 1,437 | 1,440 | 99.8% |

同一批数据里比值能从 **20.9% 跨到 99.8%**——用 90% 当线会把 7 条完全正常的
series 全判成数据丢失（旧实现就是这样误报的）。而在逐条对账口径下，
75 条 series 合计 208,527 行与字典**逐条一致**，一条都不缺。

结论：间隔理论只能用来**判断「该不该进降采样白名单」**，
不能用来判断「数据有没有丢」。

### C09 采集延迟 `arriveLagMs`

`p95 ≤ 5,000ms`、`max ≤ 60,000ms`（`data_quality.arrive_lag`）。实测
`p95 = 6ms`、`max = 65ms`，链路非常好。

`arriveLagMs` 是**整数** field，直接 `quantile()`/`mean()` 会报
`unsupported aggregate column type int`，必须先 `|> toFloat()`。

### C10 拒收率（扣除已知点位）

`data_quality.reject_ratio`：`warn = 0.02`、`fail = 0.05`。

当前 4,320 / 212,847 = **2.03%**（总），但 `known_rejects.points` 里的
3 个点位（`VACU2_V_VAC_I` / `VI2_P_VAC_MIN` / `VI_V_EVAC`）贡献了**全部**
4,320 行，扣除后**净拒收率 0.00%**。

结论必须写净值 + 一句「3 个点位为上游未接信号（全天 `-1.0E7` 哨兵）」。
把总拒收率当质量问题报出去，会让现场去查一个不存在的解析 bug。

### C11 1 分钟降采样一致性

判据来自 `tmp/downsample_plan.json`（`create_downsample_tasks.py` 生成）的
`tasks[*].points`：

* 表内 series 集合 **⊃** 计划集合（多出计划外的）→ FAIL；
* 缺计划内的 → WARN；
* 完全一致 → PASS。

当前：`12,942 行 / 9 series / 23.98h`，等于原始表的 6.2%。

⚠️ 早期实现写成 `if rows < raw * 0.5: WARN`。降采样表天生只有原始表的约 11%，
这条规则**必然永远 WARN**，等于没有判据。真正会出事的是「旧白名单残留」
——2026-11-03 白名单从 8 条改到 9 条后，表里残留过 960 行 `PW_V_MA_I`。

### C12 口径缺口（INFO）

| 项 | 当前 | 影响 |
|---|---|---|
| 单位已确认 | 0 / 78 | 输出里不许出现单位符号 |
| 规范限（LSL/USL） | 0 / 78 | 不许判超标、不许算 Cpk |
| 含义已确认 | 0 / 78 | 只能给「按属性名推测」的说法 |

这不是链路问题，是**业务侧还没提供**。它不参与判定，但决定了结论的**措辞边界**。

### C13 冻结前缀（寄存器不刷新）

判据：对每个可分析点位，从第一条记录开始找**开头连续恒定的段**
（`cc_stats.trim_leading_frozen`，默认要求 ≥30 个样本且 ≥1800 s）。
只要有任意一条存在冻结前缀 → **WARN**；无 → PASS。

注意「恒定 ≠ 冻结」：判定还要求**解冻后确实又开始变化**（至少
`min_distinct_after` 个不同取值，默认 3）。设定值序列（`SPINDLE_OVERRIDE` /
`FEED_OVERRIDE` 恒 100.0、`RE_S_TRVP_I` 全天只有 820.5 / 820.25、`D0000092`
恒 -2499）不参与，否则一条设定值能把裁剪点拖到当天末尾。

实测（2026-08-01，`SP-YZ-JQ0443`）：13 个工艺点里 **11 个从 00:00:01 起长时间不动**
，其中 **10 个在 09:39–09:56 之间几乎同时恢复刷新**（典型 582 个样本 / 9.68 h）；
只有 3 s 采样的两个蓄能器压力（`AT_P_NACC_A1` / `AT_P_NMUL_A`）全程在变。
C13 汇总为 **10/78 条 series 存在冻结前缀**，最大同批 9 条在
`09:39:28–09:42:01` 解冻，单条最长 `PW_T_SUM` 9.93 h（597 个样本恒为 0.081799984）。
全天最长的恒定前缀 `SPINDLE_OVERRIDE` 16.50 h 属设定值，已被上面那条规则排除——
它正是把裁剪点拖到 16:39、白丢 14 万样本的那一条。

为什么这是必须上报的问题，而不是"设备在待机"：

* 10 个点位**同时**在 09:41 前后恢复，待机不会是这种形态；
* 恢复前的那一刻，值在下一个采样点直接跳到新値（阶跃），
  这会凭空造出"所有参数同时异常"的假事件簇；
* 全天统计量被重复常量污染（冻结段占全天的 10%~37%，`n` 虚增 10%~61%）：
  `PW_T_CYC` 中位数、相关系数、
  n 全部失真（`RE_S_I_A→PW_S_PRE` 从 -0.100 被抬到 +0.300）。

处理：不要删数据，**裁掉**。`cc_prep.trim()` 按**设备**分别取「最晚解冻时刻 +
`warmup_sec`（默认 300 s）」作为起点——冻结是单台 PLC/网关切的问题，不能让
一台设备的冻结把另一台健康设备的数据一起砍掉（全设备扫描时曾因此白丢加工中心
10 h 数据，`S_AXIS_LOAD` 从 10 502 条被砍到 5 940 条）。
`anomaly_scan` / `rca_diagnose` / `rca_cascade` 默认已裁，并在报告里打一行
「数据准备：已裁掉冻结前缀…」。对应的阈值在
`conf/cc_thresholds.json` 的 `data_quality.freeze`。

## 已知上游未接信号（写进报告时要照抄的部分）

> 1. `VACU2_V_VAC_I` / `VI2_P_VAC_MIN` / `VI_V_EVAC` 三个真空相关点位全天取值
>    为无效哨兵 `-1.0E7`，已全部拒收，属**上游未接信号**；
> 2. `PW_TMP_M`（熔炉金属温度）全天 `0`，`D0004144`（数量）全天 `0`；
> 3. `equipment_status`（设备状态）/ `equipment_alarm`（报警）两表**零行**，
>    因此 OEE 的可用率、报警 Top-N / MTBF 一律不可计算；
> 4. 无 NG 数、无合格判定，OEE 的质量项完全不可计算。

## 与下行技能的关系

* `cc-anomaly-detection`：C08 FAIL 时禁止「未检出异常」这类结论；
  **C13 WARN 时任何统计结论都必须先裁掉冻结前缀**；
* `cc-rca`：裁剪会改变相关方向，未裁剪的结论不许写进报告；
* `cc-spc`：C12 的 `规范限 = 0/78` 直接决定只能给「建议控制限」；
* `cc-cycle-time`：C03 的空表决定 OEE 可用率只能标 `blocked`；
* 所有技能：可以 `from invariant_check import ensure_invariants` 内嵌守卫。
