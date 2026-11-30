# 复盘：间隔分位数排序 bug（2026-11-03）

> 一次「覆盖率检查算不通」引出的上游缺陷。记录在这里，是因为它说明了本技能
> 存在的意义——**数据质量的坑往往不在数据里，而在生成口径的代码里**。

## 1. 现象

写 `coverage_check.py` 时想看高频点位的最大断档，先按字典的
`intervalP95Ms` 排了个序，结果出现不可能的数值：

```
RE_S_TRVP_I   intervalP50Ms = 59500   intervalP95Ms = 51199     ← p95 < p50
```

p95 不可能小于 p50。顺着查，还有一批「重样」的假间隔标签：

| 假标签 | 出现次数 | 真实值 |
|---|---|---|
| `periodic_49.5s` | 3 | 60s |
| `periodic_40.5s` | 1 | 60s |
| `periodic_51s` | 1 | 60s |
| `periodic_59.5s` | 1 | 60s |
| `periodic_9s` | 1 | 3s（`A_AXIS_LOAD` 实为 `event_driven`） |

## 2. 根因

`mqtt_project/ts_common.py` 里：

```python
def percentile(sorted_values: Sequence[float], pct: float) -> float:
    """入参必须已排序。"""
```

docstring 写得很清楚：**入参必须已排序**。而
`mqtt_project/build_dictionary.py` 是这么用的：

```python
acc.timestamps.sort()                                  # 时间戳排了序
gaps = [b - a for a, b in zip(acc.timestamps, acc.timestamps[1:]) if b > a]
p50, p95 = percentile(gaps, 50), percentile(gaps, 95)   # ← gaps 没排序！
```

关键点：**对已排序序列做相邻差分，得到的差分序列并不是升序的**。

```
[0, 10, 13]  →  [10, 3]
```

`percentile()` 内部按位置取值（`idx = pct/100 * (n-1)`），它不会替你排序。
于是 p50/p95 变成了「某个位置上的随机间隔」，谁大谁小完全看运气。

## 3. 修正

```python
acc.timestamps.sort()
# 注意：对已排序序列做相邻差分，得到的 gaps **不是**升序的
# （[0,10,13] → [10,3]）。percentile() 要求入参已排序，漏了这一步会让
# p50/p95 变成无意义的值（表现为 p95 < p50、出现 40.5s/49.5s 这类假间隔）。
gaps = sorted(b - a for a, b in zip(acc.timestamps, acc.timestamps[1:]) if b > a)
```

## 4. 真实值核对（从 CSV 独立算一遍）

| 点位 | 真 p50 | 真 p95 | 真 max | 旧字典 p50 | 旧字典 p95 |
|---|---|---|---|---|---|
| `A_AXIS_LOAD` | 8,999 | 60,000 | 237,999 | 8,999 | 7,799.6 |
| `PW_P_IMR0` | 59,999 | 60,001 | 61,000 | 40,500 | 40,798.8 |
| `PW_T_CYC` | 59,999 | 60,001 | 61,000 | 49,499.5 | 52,000.8 |
| `PW_V_MA_I` | 59,000 | 60,001 | 61,000 | 21,500 | 38,700.3 |
| `RE_S_TRVP_I` | 60,000 | 60,001 | 61,000 | 59,500 | 51,199.8 |

## 5. 影响面

修正后重跑 `build_dictionary.py --emit-doc --emit-pending`：

* **69 / 78 个点位行发生变化**；
* `valueMode` 分布：`event_driven 8 / periodic_3s 1 / constant_measurement 53 /
  periodic_60s 11 / periodic_59s 2 / all_invalid 3`；
* 重要重标：`PW_T_CYC`/`PW_T_SUM`/`PW_V_CF` `49.5s → 60s`、
  `PW_P_IMR0` `40.5s → 60s`、`PW_F_LCTR` `51s → 60s`、
  `RE_S_TRVP_I` `59.5s → 60s`、`A_AXIS_LOAD` `9s → event_driven`；
* **可用 / 跳过 数量不变（22 / 56）** —— 因为 `derive_value_mode` 的
  `spread <= 1.25` 判定线本来就把这些点归到了同一类。

旧字典备份在 `tmp/dict_backup_before_gapfix/`（本项目不是 git 仓库）。

### 一个刻意没改的地方

`AT_P_NACC_A1` 是 **3 秒定时采样**，但修正后的 p95=6,000ms 让
`spread = 6000/3000 = 2.0 > 1.25`，于是被标成 `event_driven`
（同批的 `AT_P_NMUL_A` 仍为 `periodic_3s`）。

这是个**纯标签瑕疵**：没有任何下游判定依赖 `valueMode` 的这两个取值
（降采样白名单看的是 `intervalP50Ms <= 30000`）。为了不在字典里塞特例，
选择保留这个标签，只在此处记录。

## 6. 连锁反应：降采样白名单漂移

`create_downsample_tasks.py` 用 `intervalP50Ms <= 30000` 选白名单。
间隔一修正，白名单从 **8 条** 变成 **9 条**：

| | 旧（错误间隔） | 新（正确间隔） |
|---|---|---|
| 白名单 | 8 条 | 9 条 |
| 变化 | `PW_V_MA_I` 在 | `PW_V_MA_I` **出**（真 p50 = 59,000ms） |
| | `S_AXIS_LOAD`/`X_AXIS_LOAD` 不在 | 两条 **进**（真 p50 = 3,000ms） |

已部署的 Task 还是按旧白名单建的，于是必须：

1. `create_downsample_tasks.py --delete` 删掉旧任务；
2. `--apply --backfill-from "2026-08-01T00:00:00+08:00" --backfill-to "2026-08-02T00:00:00+08:00"`
   重建 + 回补；
3. **清理旧白名单的残留行** —— 旧回补写进 `changcheng_line_ts_1m` 的
   960 行 `PW_V_MA_I` 不会自己消失，必须显式删。

第 3 步最容易漏，因为它不报错、不影响 C08（C08 只查主表），只会在做
「高频点位分析」时把一条 60s 慢采样点位当成高频点位混进去。
现在由 C11 与 `invariant_check.py` 的 `rollup_plan` 项机检兜住。

## 7. 顺手修掉的三个附带 bug

在同一轮重建里暴露出来的、都属于「不报错但数字是错的」类型：

### 7.1 回补行数虚高一倍

Task 的 Flux 会为 `paramMean` 和 `sampleCount` **各吐一条 FluxRecord**，
`_time` 与 tag 完全相同。旧代码把每条记录都 append 成一次写操作，
于是日志报「写入 25,884 行」，而表里实际只有 **12,942 行**（服务端在 TSM 层
把同一 point 的两个 field 合并成一个点）。审计数字虚高整整一倍。

修法：`_merge_point()` 按 `(measurement, tags, time)` 聚合后再写。

### 7.2 删除预演骗人

`delete_data.py` 的计数写死了 `_field == "paramValue"`。对降采样表
（字段是 `paramMean`/`sampleCount`）它永远报「命中 0 行」——
预演看着安全，真按 `--yes` 执行却会把整段删掉。

修法：按 measurement 自动探测主字段，预演里明确写出用的是哪个：
`命中(paramMean) 960 行`。看到 `命中(?)` 就说明没探测到，**不要**加 `--yes`。

### 7.3 Delete predicate 语法混用

`delete_api().delete(predicate=…)` 要的是 **Delete predicate**：

```
_measurement="equipment_ts_1m" AND deviceId="SP-YZ-JQ0443" AND paramCode="PW_V_MA_I"
```

不是 Flux。传 Flux（`r.deviceId == "..."`）服务端直接报：

```
invalid request; error parsing request json: invalid operator "." at position: 1
```

现在两个串分开生成：`predicate`（删用）与 `flux_filter`（数行用）。

## 8. 教训

1. **helper 的前置条件要当 API 契约看**。`percentile()` 要求排序，那就在调用处
   `sorted()`，而不是指望「上游大概排过了」。
2. **算不通的数先怀疑自己，再怀疑代码，最后才怀疑数据**。p95 < p50 这种不可能
   关系是最便宜的报警器。
3. **字典是生成物，改生成器才有意义**。手改 `dict/*.json` 会在下次重建时被覆盖。
4. **白名单类配置改动必须配「清残留」步骤**，否则旧数据会永久污染新口径。
5. **审计数字必须可复现**。日志说写了 25,884 行，表里只有 12,942 行——
   这种不一致比错误本身更伤信任。
