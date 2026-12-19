---
name: scheduling-or-analysis
description: 用运筹学(MILP)分析生产排产问题。当用户上传 Excel 或给出数据库表（含订单需求、产能主数据、人员编制、换型等字段），要求分析人员变动/资源变动对排产计划的影响并输出总结报告时使用。触发词：排产、人员变动影响、产能分析、生产计划优化、scheduling、排产报告。
agent_created: true
---

# 生产排产影响分析（OR/MILP）

核心原则：**优先复用 bundled 脚本完成计算；仅当实际数据字段与脚本假设不匹配时，才动态生成 Python 代码**。两条路径都必须以总结报告收尾。

## 决策流

```
输入(Excel/数据库)
  → ① 提取数据（scripts/extract_excel.py 或 scripts/db_extract.py）
  → ② 结构比对：字段是否同构于模板？（需求=产品×月份；产能=产品→产线/人数/共享资源；人员池；换型）
       ├─ 同构  → ③A 改 scripts/scheduling_model_template.py 的 DATA 区参数后直接运行
       └─ 不同构 → ③B 读 references/modeling-guide.md，按实际字段动态生成建模脚本
  → ④ 情景分析（人员梯度扫描 + 扩容对照 + 均衡交付）
  → ⑤ 图表（scripts/make_charts_template.py 或按生成脚本配套改写）
  → ⑥ 总结报告（HTML，含假设/数据质量/可执行建议）+ present_files
```

## 执行步骤

1. **提取**：Excel 用 `scripts/extract_excel.py "<路径>" <输出txt>`；数据库用 `scripts/db_extract.py sqlite "<db路径>" [表名] [输出txt]`（非 sqlite 先在脚本 connect() 中扩展驱动）。本地 Excel 先走 tencent-docs-routing 技能路由；子代理无法解析时再降级到本脚本并告知用户。
2. **解读 + 数据质量快检**：识别需求表/主数据表/换型矩阵；必查——订单与主数据的产品集是否互相缺失、产线命名是否一致、单产品多行（柔性路由）、合并单元格前向填充。缺失数据必须标注"估算依据"，绝不静默编造。
3. **建模求解**：
   - 同构：复制 `scripts/scheduling_model_template.py` 到工作区，仅改 DATA 区（DEMAND/ASSIGN/LINE_DAILY_CAP/BENCH_DAILY_CAP/CO_LOSS/BASE_WORKERS/YEAR）后运行 `run_scenarios()`。
   - 不同构：先读 `references/modeling-guide.md`（字段→模型映射表、标准骨架、人员约束 MAX 线性化等关键坑），再动态生成脚本。**人员约束取单线品种人数最大值，勿求和**。
4. **情景**：人员梯度（现有编制 ±，步进 5）定位平台区与断崖点（=并行产线最大人力之和）；扩容对照（共享资源×2、瓶颈线+50%、组合）证明瓶颈在设备还是人；fair_floor 做均衡交付暴露被牺牲的产品。结果存 JSON。
5. **图表**：`scripts/make_charts_template.py <json> <输出目录>` 出 4 图（需求vs产能/人员敏感性/资源利用率/情景欠产对比）。Windows 中文用 Microsoft YaHei。
6. **报告**：HTML 内嵌相对路径 PNG；KPI 卡片开头；假设清单 + 数据质量问题 + 敏感性全表 + 2-3 条可执行建议（减员底线含缓冲、扩容优先级、数据补录项）；附交付物清单。完成后 present_files。

## 环境

- Python venv：`C:\Users\74755\.workbuddy\binaries\python\envs\default\Scripts\python.exe`（已装 openpyxl/pandas/pulp/matplotlib；缺包装进该 venv，勿全局安装）。
- 所有脚本开头保留 `sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")` 防 Windows 中文乱码。
- PuLP 自带 CBC 求解器，`pulp.PULP_CBC_CMD(msg=0)` 静默求解。

## 参考实现

完整实战案例（POC 模拟数据：40人编制、双线、5产品、年需求1128台）见工作区 `D:\workbuddy_workplace\POC数据分析\`：scripts/ 下三个脚本 + 排产分析报告.html。结论范式：人员平台区/断崖点、瓶颈耦合需组合扩容、纯产出最大化会牺牲特定产品需管理层定优先级。
