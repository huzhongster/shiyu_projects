# 离群 / 突变 / 漂移方法说明（含本项目的实测标定）

> 本文记录「为什么默认这样判」，以及每个方法在本项目数据上的真实表现。
> 所有数字都是 2026-08-01 当天数据实测，可复现（命令见每节末）。

## 0. 一句话结论

**单方法离群检测在压铸数据上不可用**，必须「多方法投票 + 分布形状守卫 +
标记率上限」三件套同时生效。否则会得到两种相反的错：
一种是把长尾当异常（22 条 series 全部 ANOMALY），一种是把跳过当正常（"0 异常"）。

## 1. 四种方法假设不同，看不出同一件事

| 方法 | 假设 | 会在什么地方失灵 |
|---|---|---|
| `mad` 稳健 Z | 分布单峰近似对称；中位数/MAD 能代表中心与尺度 | MAD 退化（半数样本等于中位数时 MAD=0）；偏态/多峰时标记率暴涨 |
| `iqr` Tukey 栅栏 | 单峰；用四分位距代表离散度 | 重尾/偏态时按比例切掉长尾（实测最高 20%+） |
| `zscore` 普通 Z | 正态；均值/标准差 | **掩蔽效应**：只有 1 个极端值时它把 std 抬高，自己反而检不出 |
| `rolling` 滚动中位数残差 | 信号有缓慢趋势，局部中位数≈基线 | 循环周期短于窗口时，把"工序段切换"当残差 |

结构类方法（**不参与离群投票**，单独汇报）：

| 方法 | 语义 | 失灵点 |
|---|---|---|
| `change_point` | 前后半段均值是否有阶跃 | 几千样本下 Welch 统计量几乎必然"显著"，必须加实质门限 |
| `cusum` | 累积偏移是否超限 | 周期信号里会反复触发（实测 `AT_P_NACC_A1` 触发 2,248 次），"次数多"不等于"漂移大" |

## 2. 三道闸门（缺一不可）

### 闸门一：分布形状守卫（`anomaly.shape`）

实测（当天 22 条可分析 series）：

| 形状 | 判据 | 命中点位 |
|---|---|---|
| `binary` | 取值数 ≤ 2 | `RE_S_TRVP_I`、`FEED_OVERRIDE`、`SPINDLE_OVERRIDE`、`D0000092`（均 2 个取值） |
| `discrete` | 取值数 ≤ 50 且前 3 档覆盖 ≥ 80% | `A_AXIS_LOAD`(8 档/90%)、`X_AXIS_LOAD`(25 档/85%)、`Y_AXIS_LOAD`(26 档/90%)、`Z_AXIS_LOAD`(18 档/81%)、`PW_S_PRE`(12 档/98%) |

两类都判 `SKIP`。**理由**：二值信号的"离群点"只是另一个合法状态；
整数档位信号（CNC 轴负载百分比 0/1/2…）的 Tukey 栅栏切掉的只是分布长尾。
正确的分析是「状态占比 / 工况分段」，不是离群检测。

### 闸门二：标记率上限（`anomaly.aggregate.max_flag_ratio = 0.10`）

单个方法标记率 > 10% 时，它描述的是**分布形状**而不是"个别样本离群"，
该方法的命中不参与投票。当天实测被弃用的全部 9 条（`series / 方法 / 标记率`）：

| series | 方法 | 标记率 |
|---|---|---|
| `FEED_RATE` | mad | 37.1% |
| `PW_V_MA_I` | mad | 31.9% |
| `RE_S_I_A` | mad | 26.7% |
| `S_AXIS_LOAD` | mad | 24.7% |
| `AT_P_NACC_A1` | mad | 21.8% |
| `S_AXIS_LOAD` | iqr | 18.8% |
| `PW_P_IMMAX` | mad / iqr | 14.9% / 14.9% |
| `AT_P_NMUL_A` | mad | 11.4% |

被弃用的共性是**分布偏态/多峰**：低档位信号（`PW_P_IMMAX` 25 个取值、
`S_AXIS_LOAD` 66 个取值）与含大量 0 值的信号（`FEED_RATE` 34.6% 为 0、
`S_AXIS_LOAD` 41.2% 为 0、`RE_S_I_A` 20.1% 为 0）——0 值把 MAD/IQR 尺度压扁，
于是"正常档位"被判成离群。

注意：**同一 series 可能两个方法都被弃用**（`S_AXIS_LOAD`、`PW_P_IMMAX`），
此时它只剩 rolling / zscore 可用，
命中 1 种方法只能判 `WARN`，这正是「弱信号」档位存在的意义。

### 闸门三：阶跃实质门限（`anomaly.change_point.materiality_sigma = 0.5`）

统计显著之外，均值变化量还必须 ≥ 0.5σ。**没有这道门限时
`change_point` 在全部 22 条 series 上都触发**——于是把
`min_methods_hit` 设成 1 时每个点位都判 ANOMALY，闸门形同虚设。
这个坑是实测踩出来的，不是理论推演。

## 3. 判定规则

```
投票方法 = {mad, iqr, zscore, rolling, ewma} − 已弃用(标记率超限)
代价：结构方法 change_point / cusum 只汇报，不投票

ANOMALY : 投票命中数 ≥ min_methods_hit（默认 2）
WARN    : 投票命中数 = 1（弱信号）
       或 检测到实质阶跃但无逐点离群（structural_shift，更像工况漂移）
OK      : 无任何投票
SKIP    : 不满足统计前提（constant / binary / discrete / insufficient /
          all_invalid / not_ingested），**不等于正常**
```

## 4. 当天的实测结果（2026-08-01）

```
series 78 条 / 已分析 13 / ANOMALY 8 / WARN 5 / OK 0 / SKIP 65
跳过原因：constant 53，discrete 5，binary 4，not_ingested 3
数据准备：已裁掉采集冻结前缀（10 条 series 裁到 08-01 10:01:07，丢弃 54 920 个样本）
```

* ANOMALY（多方法一致，偏离样本占 1.0%~4.4%）：
  `PW_F_LCTR`、`PW_P_IMMAX`、`PW_P_IMR0`、`PW_T_CYC`、`PW_T_SUM`、
  `PW_V_CF`（压铸机 6 条）+ `FEED_RATE`、`S_AXIS_LOAD`（加工中心 2 条）
* WARN：`AT_P_NACC_A1`（仅 rolling 命中）、`PW_L_B`（1.9%）、
  `AT_P_NMUL_A` / `PW_V_MA_I` / `RE_S_I_A`（有实质阶跃、无逐点离群）
* **时间结构**（裁掉冻结前缀后）：6 条压铸机异常聚成 4 个簇——
  `10:02:40`（`PW_T_CYC`）、`11:04:43`（`PW_V_CF` + `PW_P_IMMAX` +
  `PW_P_IMR0` 同秒）、`11:14:01`（`PW_F_LCTR`）、`14:19:10`（`PW_T_SUM`）。
  裁前缀之前那批「5 条都是 `09:42:01`」是解冻阶跃造成的假事件簇，
  已经随 `cc_prep.trim()` 一起消失。同一个簇内的多点位偏离属于同一次事件，
  应交给 `cc-rca` 沿 L1→L5 工艺链做根因推断，而不是当成多个独立问题。

## 5. 领域陷阱：时长类点位的超大值是停机

`PW_T_CYC`（循环时间）当天：中位数 **97.97**（含冻结段；裁掉前缀后 **94.32**）、
P95 **100.48**，但最大值 **6610.23**
（≈110 分钟），另有 2152、1738 等。这不是"慢循环"——时长类寄存器在停机/待机时
**继续累加**，读数就是停机时长。

所以：

* 循环时间类分析必须先按 takt 上限截断（`conf/cc_thresholds.json` 的
  `cycle_time.takt_time_s`，当前为 `null`，未提供时只能用分位数做参考）；
* 技能在检测到 `physicalQuantity == duration` 且 `max > 5 × median` 时会
  打一条 `domainHint` 提醒，不允许直接把超大值当"异常循环"报出去。

## 6. 复现命令

```bash
cd /root/projects/changcheng_project
set -a && . /root/projects/jac_project/.env && set +a
export CC_INFLUXDB_TOKEN="$INFLUXDB_TOKEN"

# 全量扫描（默认窗口=数据真实首末时间）
python3 skills/cc-anomaly-detection/scripts/anomaly_scan.py --fmt table

# 只看有问题的 + 完整结构
python3 skills/cc-anomaly-detection/scripts/anomaly_scan.py --only-anomaly --full-json

# 单点位明细
python3 skills/cc-anomaly-detection/scripts/anomaly_detail.py \
    --device SP-YZ-JQ0443 --param PW_T_CYC --top 8
```

## 7. 红线

1. 不允许把 `SKIP` 汇总成「无异常」。跳过必须单独计数并给出原因分布。
2. 不允许用单一方法（尤其 `change_point`）单独定异常。
3. 不允许在没有规格限（`lsl`/`usl` 全为 `null`）时给出"超标/不良"结论——
   本技能只做**统计偏离**，不做合格判定。
4. 不允许把 `unit-unconfirmed` 的候选单位写进结论（如"6610 s"），
   只能报原始数值。
