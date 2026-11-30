---
name: cc-multivariate
description: 为长城压铸车间的多参数设备（SP-YZ-JQ0443 压铸机 13 个可统计点位、SP-YZ-JQ0648 加工中心 8 个）做联合失控分析：用 Hotelling T² 把一组参数当成一个向量监控，找出单变量 SPC 看不到的「每个参数都正常、组合却不可能」的失控点，并用 MYT 分解给出贡献占比。当问题涉及「多个参数一起漂移 / 单变量都没报警但产品出问题 / 组合越界 / 参数之间强相关 / 到底是哪个参数带的头」时使用。**不判定哪个参数坏了**：贡献占比是相关性分摊，不是因果，且全部结果置信度为 low。
license: MIT
compatibility: 需要只读访问 InfluxDB 2.x（CC_INFLUXDB_TOKEN 或 conf/ts_sink.json）。Python 3.9+，协方差求逆与卡方分位数均为标准库实现，不依赖 numpy。仅 2026-08-01 单日数据，无同比/环比。
allowed-tools: Read Bash
metadata:
  domain: changcheng-diecast
  language: zh-CN
  scripts: mv_profile, mv_contrib, mv_correlate
  depends: cc-rca, cc-spc, cc-data-quality
---

# cc-multivariate — 多参数联合失控

## 这个技能解决什么问题

单变量 SPC 对每个点位各画一张控制图，判据是"这一个点超出它自己的 ±3σ"。
它看不到这件事：**两个参数强相关，各自取值都在控制限内，但两者的组合不可能出现。**

实测在这块产线上，`PW_P_IMMAX` 与 `PW_P_IMR0` 的相关系数是 **+0.9989**，
`PW_S_PRE` 与它们也都在 +0.97 以上。6 对强相关里有 6 对 ≥ 0.92——
这些参数其实是同一个物理量的不同侧面，分开看等于把同一个信息看了 6 遍还互相矛盾。

本技能把它们合成一个 $p$ 维向量，用 Hotelling $T^2$ 监控：

$$
T^2 = (\mathbf{x} - \bar{\mathbf{x}})^{\mathsf{T}} \boldsymbol{\Sigma}^{-1} (\mathbf{x} - \bar{\mathbf{x}})
$$

一个点只要 $T^2 > \mathrm{UCL}$ 就是**联合失控**，然后用 MYT 分解把 $T^2$ 摊到每个参数上。

数据面：`equipment_ts` 共 208,527 行、75 条序列，但 `cc_dict.guard()`
只认 **22 个可统计点位**（78 个里 56 个必须跳过）。其中能组成变量组的只有两组：

| 变量组 | deviceId | 名称 | 参数数 |
|---|---|---|---|
| `process` | `SP-YZ-JQ0443` | 11#布勒压铸机 | 13 |
| `cnc_axis` | `SP-YZ-JQ0648` | 加工中心 | 8 |

## 目录结构

```
cc-multivariate/
├── SKILL.md
├── references/
│   └── multivariate.md        # T²、收缩、对齐、共线剔除、MYT、实测数字
└── scripts/
    ├── _mv.py                 # 内核：变量组、对齐、协方差/求逆、T²、卡方、MYT
    ├── mv_profile.py          # 联合失控画像（含 --list / --selftest）
    ├── mv_contrib.py          # 失控点的参数贡献分解
    └── mv_correlate.py        # 组内两两相关
```
## 参考文档（证据层）

`references/_index.md` 列出本技能的 6 份文档（`02-PFMEA`、`04-1`、`04-3`、`04-5`、
`10-品质检查标准`、`G78 8D`）；`references/multivariate.md` 是原有方法学文档。

本技能最大的风险是"用没有工艺含义的点位硬凑相关"。文档是唯一能避免它的依据：

| 要做什么 | 看哪份 |
| --- | --- |
| 确认两个参数在同一工步里才允许配对 | `04-1-压铸工艺卡`（压射各段）、`04-3`（冷却水回路） |
| 确认温度点位的物理位置 | `04-5-模具温度场`（18 个定点，±20 ℃） |
| 给相关系数一个机理解释 | `02-PFMEA`（38 条失效模式，RPN 72/56/48/42/27/24/18） |
| 相关背后有真实失效案例 | `G78支架缩松问题质量报告（8D）`（壁厚>15 mm + 冷却距离>10 mm → 缩松） |

四条硬约束：

1. **`sources/` 不许改**（手改会被 `--check` 判 `LOCAL_EDIT`）。
2. **分区位变量组只能来自工艺卡**："它们属于同一工步" 不能靠前缀猜，必须有文档或字典依据。
3. **文档只给机理，不给权重**：PFMEA 的 RPN 不是相关强度，不许拿 RPN 当系数。
4. **不许回填**：文档晚于 2026-08-01 数据，只能解释、不能改写当天结论。
## 工作流

### 步骤 0：先确认对齐没崩

```bash
cd skills/cc-multivariate
python3 scripts/mv_profile.py --list                    # 有哪几个变量组
python3 scripts/mv_profile.py --selftest                # 与 cc-rca 的对齐规则逐值一致
```

`--selftest` 拿两组 2 万多行的真实序列逐点比对，输出必须是 `逐值比对  一致`。
内核自测跑不过，后面所有数字都不用看。

### 步骤 1：联合失控画像

```bash
python3 scripts/mv_profile.py --group SP-YZ-JQ0443 --fmt table
```

关键看四行：`对齐 A → B 行`（保留率必须 ≥ 90 %）、`训练/监控`、`UCL`、`失控点`。
被剔除的参数会连原因一起列在表下方，**不许静默忽略**。

### 步骤 2：失控点上是谁在动

```bash
python3 scripts/mv_contrib.py --group SP-YZ-JQ0443 --top 5 --fmt table
```

输出「平均贡献占比 / 出控次数 / 平均标准化偏差 / 主要方向」。
占比超过 100 % 或为负都是正常现象；方向以平均偏差的符号为准，
少数派占比 ≥ 20 % 才额外标注「方向不固定」。

### 步骤 3：解释为什么值得做多变量

```bash
python3 scripts/mv_correlate.py --group SP-YZ-JQ0443 --min-abs 0.6 --fmt table
```

### 步骤 4：落盘

三个脚本都支持 `--fmt md|csv|json|table` 与 `--out 路径`，
默认写到 `tmp/skills_report/`。

## 必须先绕开的坑

### 1. 容差必须和采样周期同量级

`align_tol_sec` 从 5 s 改成 30 s，结论**定性改变**：

| 容差 | 对齐保留 | 失控率 | $T^2$ 峰值 |
|---|---|---|---|
| 5 s | 103 / 890（11.6 %） | 39.8 % | 1,802,812 |
| 30 s | 888 / 890（99.8 %） | 4.2 % | 3,633.97 |

5 s 时只剩 11 % 的点能同时命中，13 维协方差在 51 行上拟合，
于是"几乎全失控、$T^2$ 到百万级"。看起来像数据烂，实际是配置错。
**先看保留率再看结论。**

### 2. 共线列与恒定列会让协方差阵奇异

两种都真实踩到过：

- `SP-YZ-JQ0648` 的 `FEED_OVERRIDE` 与 `SPINDLE_OVERRIDE` **逐点相等**（r = +1.0000）；
- 同一个 `FEED_OVERRIDE` 在**训练段内**恒定为 100 %，全量看标准差却是 2.637。

协方差阵只用训练段估，所以**必须用训练段判方差**，不能拿全量数据判。
否则 Gauss–Jordan 第一个主元就崩：

```
ValueError: 矩阵奇异（第 0 列主元≈ 0）：该列方差为 0 或与已保留列完全共线。
```

收缩系数 $\lambda$ 救不了这个：对角收缩 $\boldsymbol{\Sigma}(\lambda)=(1-\lambda)\boldsymbol{\Sigma}+\lambda\,\mathrm{diag}(\boldsymbol{\Sigma})$
**对角不变**，只压缩非对角项，完全共线的两列仍然奇异。
唯一的解法就是拟合前剔除，并如实报告被剔除的是谁。

### 3. 贡献占比不是因果

MYT 分解满足 $\sum_i c_i = 1$，但：

- 占比可以 **超过 100 %**（其余参数合计为负，相互抵消）；
- 占比可以 **为负**（它把 $T^2$ 往回拉了一点）；
- 两个 $r=0.9989$ 的参数会**互相分摊**，占比大小不能断定是谁坏了。

### 4. 方向由平均标准化偏差决定

用逐点方向做众数会得到自相矛盾的结论（实测出现过 +6.49 σ 却标「偏低」）。
现在一律取 `sign(meanZ)`。

## 当前客观事实（2026-08-01）

```
SP-YZ-JQ0443  890 → 888 行  剔除 PW_P_IMR0（r = +0.9997）  p=12  UCL 26.246
              失控 37/888（4.2 %）  T² 峰值 3633.97 @ 08-01 21:37:33
              峰值贡献 PW_T_CYC 103.7 %（+55.81σ）
              平均贡献：PW_S_PRE 34.7 % / PW_T_CYC 25.2 % / PW_P_IMMAX 16.0 %

SP-YZ-JQ0648  1438 → 1438 行  剔除 FEED_OVERRIDE、SPINDLE_OVERRIDE  p=6  UCL 16.843
              失控 174/1438（12.1 %）  T² 峰值 120.77 @ 08-01 22:07:06
              峰值贡献 Y_AXIS_LOAD 97.6 %（+10.09σ）
```

卡方分位数用 Wilson–Hilferty 近似，$p=1$ 时误差 −2.4 %（3.7468 vs 3.841），
$p$ 越大越准。$p=1$ 的误差写在这里，是为了让人知道这个近似不是精确值。

## 红线

- **不判定哪个参数坏了**，只说"哪一组一起动了"。$T^2>UCL$ 叫**联合失控点**，不叫故障。
- **置信度永远是 `low`**：可统计点位自相关 0.611~0.979，$T^2$ 的独立同分布假设不成立，
  UCL 只能当参考线。再叠加 `PW_T_CYC` 双峰、9.68 h 冻结前缀、−1.0024 s/h 漂移。
- 只有 2026-08-01 一天数据，**不做**同比/环比/周月趋势。
- 56 个不可统计点位**一律不进矩阵**，输出要报出跳过数。
- 协方差求逆、卡方分位数、正态分位数全部**纯标准库**，禁止 import numpy/pandas。
- 所有阈值只从 `conf/cc_thresholds.json` 的 `multivariate` 段读，不写魔法数字。

## 与其它技能的关系

| 技能 | 关系 |
|---|---|
| `cc-spc` | 单变量。本技能解释它为什么会漏报，两者结论要一起看 |
| `cc-rca` | 复用其 `align_nn()` 对齐规则，并用 `--selftest` 证明逐值一致 |
| `cc-data-quality` | 上游闸门。`preflight()` 不过就不该跑多变量 |
| `cc-cycle-time` | `PW_T_CYC` 既是周期时间也是本技能里贡献最大的参数之一，口径必须对齐 |

## 环境变量

| 变量 | 作用 |
|---|---|
| `CC_INFLUXDB_TOKEN` | InfluxDB 只读令牌；不设则读 `conf/ts_sink.json` |
| `CC_PROJECT_ROOT` | 覆盖项目根（默认自动推断） |
| `CC_INFLUXDB_URL` / `CC_INFLUXDB_ORG` / `CC_INFLUXDB_BUCKET` | 覆盖连接参数 |
