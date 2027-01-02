---
name: jac-tightening-tool
description: 拧紧机（枪）与拧紧程序的横向体检：多枪对比、Program 规格限覆盖率与合理性、Cpk 短板排名、Tool.MaxTorque 量程余量。当问题涉及哪把枪最差/哪两把枪差别在哪、为什么这把枪总是 NOK、程序限值是不是没配或配错（角度限宽 7.96~592 这类）、枪快跑到额定扭矩了没、该先修哪把枪时使用。数据源为 ToolsNet（Atlas Copco，SQL Server schema ACDC），合格判定只认 ResultStatusType.LanguageConstant。
license: internal-poc
compatibility: 只读。需要 ToolsNet（Atlas Copco SQL Server，schema ACDC）+ conf/tightening_limits.json。不做根因穿透（无供应商/来料数据）。
allowed-tools: toolsnet_sql run_skill
metadata:
  domain: jac-zunjie-s800
  data-source: toolsnet-acdc
  granularity: 多枪 / 多程序横截面
  owner: 涂装质量
---

# jac-tightening-tool · 枪与程序的横向体检

## 与 `jac-tightening-spc` 的分工

| 关注点 | 技能 |
|---|---|
| 单枪某段时间的曲线、控制图、Cpk 细节 | `jac-tightening-spc` |
| 多把枪谁好谁差、程序限值配没配、先修哪个 | **本技能** |

两个技能共用同一份 `services/tightening.py`，数字不会互相打架。

## 子命令

| 子命令 | 回答什么 |
|---|---|
| `stats` | 全车间按枪汇总（结果数 / 合格率 / 能力指数），排名；`--serial` 可只看指定枪 |
| `compare` | 指定多把枪并排比：样本量、合格率、均值、σ、Cpk、量程余量 |
| `programs` | 这把枪用到的 Program 限值覆盖率、限宽合理性、被拒原因 |
| `gap` | 短板清单：Cpk 低于阈值 / 合格率低 / 程序限缺失 / 扭矩逼近额定 |
| `check` | 连通性与阈值配置自检 |

## 三条判读规则（写结论时必须带上）

1. **样本量先看再看 Cpk。** `n < 30` 的枪 Cpk 只能当参考（置信区间宽到没意义），
   返回里会带 `n`，别拿 8 个点的枪去和 300 个点的枪排名。
2. **Program 限值可能"存在但不可信"。** 生产库的 `ProgramParameter` 是随机种子，
   出现过角度限宽 7.96~592（配置是 20~70）这种差一个数量级的组合。这类限值
   会被合理性校验拒绝并**回落到指标级配置**，`limitsOf.<metric>.program.plausible=false`
   就是这种情况，必须说明「限值来自配置而非程序」。
3. **`Tool.MaxTorque` 是物理上限，不是规格上限。** 均值逼近它说明工艺窗口
   本身有问题（或枪选错了），不是"快超差了"。

## 口径

- 时间锚点 `MAX(ResultDateTime)`，不是本机当前时间；
- 合格判定只认 `ResultStatusType.LanguageConstant`；
- `status` 默认 `all`：本库状态随机分布，按 `ok` 过滤会让九成样本消失；
- 汇总表的规格限取指标级配置，逐枪精确限值以 `limitsOf` 为准。

## 调用示例

```bash
python skills/jac-tightening-tool/scripts/main.py stats --metric torque --hours 24 --json
python skills/jac-tightening-tool/scripts/main.py stats --serial C6460834 --hours 720 --json
python skills/jac-tightening-tool/scripts/main.py compare --serial C6460834 --serial A6550165 --metric torque --hours 24 --json
python skills/jac-tightening-tool/scripts/main.py programs --serial C6460834 --hours 720 --json
python skills/jac-tightening-tool/scripts/main.py gap --metric torque --hours 24 --json
python skills/jac-tightening-tool/scripts/main.py check --json
```

## 近期扩展

- 新增 `alerts` 子命令：读取归档库 `jac_tightening_anomaly` 的告警统计与列表（只读，不触发扫描/写工单）。
- `check` 补充 `archiveOps.alerts` 摘要；告警、根因缓存、拧紧预警工单分别位于归档库，不要用 `toolsnet_sql` 查询这些表。
- 读取策略默认 `snapshotMode=auto`（快照优先、缺失回退源库），返回可能来自快照，结论需注明可能滞后。
