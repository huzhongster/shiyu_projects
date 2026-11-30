---
name: fmg-mes-quality-ops
description: 质量运营口径与调用指引：EOL 首测/最终良率/复测、拧紧点级与包级首末次、焊接参数与检测关联、涂胶规格窗口与错配提示。当需要回答「这批质量怎么样、首测为什么低、复测有没有救回来、拧紧/焊接/涂胶该先查哪里」时使用。
agent_created: true
---

# 质量运营：EOL / 拧紧 / 焊接 / 涂胶

这是**纯指引技能**，没有脚本。质量指标已经由
`services/quality_ops_service.py` 算好，前端 `#/production/quality` 也直接渲染
同一份结论。**不要自己拼 SQL 重新定义首测、末次或最终良率**，否则一定和页面
对不上。

## 先看数据源

| 表 | 用途 | 当前真实库状态 |
|---|---|---|
| `Pack_TestEOL` | EOL 终检 | 有数据 |
| `Pack_BatteryScrew` | 拧紧扭矩/角度/结果 | 有数据 |
| `Pack_GlueData` | 涂胶参数与结果 | 有数据 |
| `Pack_WeldingTest` | 焊接检测结果 | 有数据 |
| `Pack_Welding` | 焊接过程参数 | 有数据，按包与检测关联 |
| `Pack_BatteryPackInfo` | 包主档/产品/工单 | 有数据 |

工具返回 `quality.empty=true` 或「数据源为空」时，先回答「窗口内没有记录」，
不要把空表解释成 0 不良。需要全局数据源状态时调用 `data_source_status`。

## 四个工具

| 问题 | 工具 | 关键参数 |
|---|---|---|
| 四域头部 KPI | `quality_ops_overview` | `window` / `start` / `stop` / `station` / `product` |
| EOL 首测、最终良率、复测、NG 测试项 | `eol_quality` | 同上，另可加 `work_order` |
| 拧紧点级/包级首测与末次、重试、高 NG 点位 | `screw_quality` | 同上 |
| 焊接检测 NG、参数分箱、参数覆盖缺口 | `welding_quality` | 同上 |
| 涂胶参数分布、规格限越界、错配提示 | `glue_window` | 同上 |

对应页面：`#/production/quality`（EOL / 拧紧 / 焊接 / 涂胶四个页签）。
接口：`GET /api/v1/quality/ops/overview|eol|screw|welding|glue`。

## 口径铁律

### EOL

1. **首测** = 同一 `BatteryPackCode` 在窗口内按 `StartTime, Id` 的**第一条**。
2. **最终** = 同包最后一条；最终良率不是首测通过率。
3. **复测率** = 窗口内出现多于一条 EOL 记录的包 / 总包数。
4. 窗口边界会把同一包拆到两个窗口，按两个包计；回答必须带窗口。
5. `TestDetail` 解析失败时归入「未解析的测试项」，不能丢掉不算。

### 拧紧

1. 按 `BatteryPackCode + TightenPositionId` 取首测/末次，**不能按行直接算合格率**。
2. 点级首测率与包级首测率分母不同：
   - 点级 = 合格拧紧点 / 全部拧紧点；
   - 包级 = 没有首测 NG 点的包 / 全部包。
3. 首测 NG 但末次 OK 表示返修/重试救回，不等于该点从未失败。
4. 重试分布要一起看；高重试点位优先排查程序、限值和来料。

### 焊接

1. `Pack_Welding` 与 `Pack_WeldingTest` 的 `Position` 编号来自不同工位，
   **不能按 Position 硬连**；服务层按 `BatteryPackCode` 聚合参数后再关联检测。
2. 参数覆盖 = 检测包与参数包的交集；交集不足时只能提示覆盖缺口，
   不能把未关联的包判成 OK。
3. `Pack_WeldingTest.Result`：1=OK，2=NG，0/NULL=未判定；未判定不并入 OK。
4. 参数分箱只用于提示方向，不能单独证明因果；需要 Cpk 时转 `fmg-mes-spc-cpk`。

### 涂胶

1. 只使用 `spec_limits.json` 中 `enabled=true` 的规格限。
2. 当前启用：`GlueRatio` 0.85~1.17（按 `Pack_StationParamInfo` 的 A/B 胶比例校准）。
3. `GlueWidth` / `GlueVolume` 的旧 mock 限值已停用，不得拿来判 NG。
4. 越界占比 > 50% 时返回 `specMismatch=true`，优先怀疑字段语义/量纲或限值配置，
   不要直接归因设备能力。
5. 涂胶 NG 率按 `Pack_GlueData.Result`（1=OK，0=NG）算，不能把越界直接当 NG。

## 回答骨架

1. **结论**：首测/最终/复测（EOL）、点级/包级（拧紧）、点 NG/包 NG（焊接）、
   NG 率与规格错配（涂胶）。
2. **窗口与样本量**：起止时间、包数、点数、分母。
3. **定位**：高 NG 工位/点位/测试项/参数区间，给 Top 3~5。
4. **数据质量**：是否空表、参数覆盖缺口、规格错配、未解析测试项。
5. **下一步**：质量转 `mes-ng-rootcause-analyst`；参数能力转 `mes-spc-cpk-analyst`；
   设备/程序转对应工艺或设备代理。

## 交接边界

- 批量 NG / 良率突降根因 → `mes-ng-rootcause-analyst`
- Cpk / 控制图 / 趋势判异 → `mes-spc-cpk-analyst`
- 拧紧/焊接/涂胶工艺参数深挖 → 对应工艺子代理
- 测试设备/接口断链 → `mes-equipment-analyst` / `mes-integration-analyst`
- OEE 质量率 → `mes-oee-analyst`（它取业务表末次判定，不取生命周期 Result）
