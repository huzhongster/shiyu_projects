# 技能 / 子代理扩展与优化记录

> 日期：2026-11-29  
> 范围：`skills/`、`subagents/`、数据字典与少量服务层口径  
> 原则：不新增重复子代理，优先把已落地的服务能力包装成“结论工具”，再挂到现有领域代理。

## 1. 本次新增的结构化工具

### 1.1 质量运营（5 个）

`subagents/tools/quality_ops_tools.py`：

| 工具 | 作用 |
|---|---|
| `quality_ops_overview` | EOL / 拧紧 / 焊接 / 涂胶四域头部 KPI |
| `eol_quality` | EOL 首测、最终良率、复测恢复、NG 测试项 |
| `screw_quality` | 拧紧点级/包级首测与末次、重试、高 NG 点位 |
| `welding_quality` | 焊接检测 NG、参数分箱、参数覆盖缺口 |
| `glue_window` | 涂胶参数分布、规格限检查、错配提示 |

直接调用 `services/quality_ops_service.py`，不重新拼 SQL，口径与
`#/production/quality` 页面一致。

### 1.2 OEE（3 个）

`subagents/tools/oee_tools.py`：

| 工具 | 作用 |
|---|---|
| `oee_readiness` | OEE 整值、三要素、门禁、口径提醒 |
| `oee_loss_tree` | 六大损失、量化/归因状态 |
| `oee_downtime_summary` | 区间合并后的停机、分档、班次、MTBF/MTTR |

直接调用 `services/oee_service.py`；报警表为空时标注“工序间隔推断”，不把推断写成实测。

### 1.3 平台事实（5 个）

`subagents/tools/platform_tools.py`：

| 工具 | 作用 |
|---|---|
| `data_source_status` | 核心表行数与空态（含报警/呼叫表 = 0 的显式说明） |
| `list_mes_devices` | 真实设备目录（当前 21 台） |
| `list_device_points` | 设备点位与来源表列 |
| `device_point_stats` | 点位窗口统计 |
| `device_point_series` | 点位时序摘要与代表点 |

### 1.4 追溯（2 个）

`subagents/tools/trace_profile_tools.py`：

| 工具 | 作用 |
|---|---|
| `trace_pack_profile` | 电池包主档、过站、工序、物料、测试、日志摘要 |
| `trace_module_profile` | 模组主档、电芯/物料、过站、工艺参数、候选 Pack |

分段独立降级：某张表不可用时只标记该段缺失，不伪造完整链路。

## 2. 子代理挂载

| 子代理 | 新增工具 |
|---|---|
| `mes-test-quality-analyst` | `quality_ops_overview`、`eol_quality`、`data_source_status` |
| `mes-ng-rootcause-analyst` | `quality_ops_overview`、`screw_quality`、`welding_quality`、`glue_window` |
| `mes-oee-analyst` | OEE 三件套、设备目录/点位统计、`data_source_status` |
| `mes-ops-analyst` | OEE 三件套、`quality_ops_overview`、`data_source_status` |
| `mes-equipment-analyst` | 设备/点位/时序、`data_source_status`、`oee_downtime_summary` |
| `mes-traceability` | `trace_pack_profile`、`trace_module_profile` |
| `mes-data-steward` | `data_source_status`、`list_mes_devices` |

没有新增子代理；避免 38 个代理继续膨胀和路由歧义。

## 3. 技能与文档

- 新增纯指引技能 `skills/fmg-mes-quality-ops/SKILL.md`：固化 EOL 首测/最终、拧紧点级/包级、焊接按包关联、涂胶规格窗口口径。
- 更新 `skills/fmg-mes-oee/SKILL.md` 与 `scripts/oee.py`：不再说“报警表弃用所以 OEE 算不出来”，改为“报警表 0 行 → 工序间隔推断 + 30 天 P5 节拍”。
- 更新 `skills/fmg-mes-equipment/SKILL.md`：报警/呼叫表当前 0 行，OEE 停机来源是推断。
- 更新 `skills/fmg-mes-ops-board/SKILL.md`：旧四工位 `C0200A / C0700A / C1100A / P0170A` 改为当前 21 台 P 线设备，引用 `conf/device_point_map.json`。
- `subagents/orchestrator_prompt.md`：补 `mes-ops-analyst`、`mes-oee-analyst`、`fmg-mes-ops-board`、`fmg-mes-quality-ops` 路由；删除重复的 general-analyst 行。
- `subagents/SUBAGENT_CATALOG.md` 改为由 `tools/gen_subagent_catalog.py` 自动生成，标题/页脚/表格统一为 38 个代理。
- `subagents/README.md` 更新为 38 个代理 / 73 个工具，移除旧 Windows 路径。

## 4. 数据字典 153 表同步

新增 `tools/build_data_dict_from_db.py`：

- 从线上 SQL Server 读取 153 表 / 2862 列的真实结构；
- 按“表名 + 列名”合并历史 HTML 字典中的业务注释；
- 同时写入两份 `data_dict.json` 与 `.sha256`；
- `--check` 可校验字典是否与线上结构一致。

`tools/build_data_dict.py` 现在默认拒绝把字典降级回 92 表，仅保留
`--legacy-html` 供离线重建历史 HTML 字典。

效果：

- SQL 守卫可识别 `ANMS_*`、`Pack_TestEOL` 等新表；
- `list_mes_tables` / `describe_mes_table` / 技能脚本可以看到 153 表；
- 新表没有业务注释时明确显示“字典未写”，不编造含义。

## 5. 验证结果

| 检查 | 结果 |
|---|---|
| `check_skills.py --strict` | 32 个技能（30 可执行 + 2 纯指引），通过 |
| `subagents.selftest` | 38 个代理 / 73 个工具 / 153 表，全部通过 |
| `pytest -m "not db and not llm"` | 全部通过 |
| 质量/OEE/时序/字典 DB 测试 | 通过 |
| `scripts/qa/agent_eval.py` | 18/18 黄金路由用例可达 |
| `scripts/qa/uat_smoke.py` | 7 个页面 + 质量 4 页签，0 failures |
| 线上接口冒烟 | `/health`、`/api/v1/quality/ops/overview`、`/api/oee/readiness`、`catalog?prefix=ANMS_` 均 200 |

## 6. 仍需后续处理

1. 空报警/旧四工位相关的 DB 测试基线仍未全部改写（`Pack_EquipmentAlarmLog=0`、
   `Pack_ButtonCallRecord=0` 是数据事实，不是代码缺陷）。
2. 新导入表没有 `MS_Description`，业务注释为空；需要数据管理员补注释后重跑
   `tools/build_data_dict_from_db.py`。
3. Agent 可观测性（工具成功率/耗时/路由命中率）尚未落库；当前只有 usage/token 统计。
4. 120 条推荐问题的完整 LLM 评测尚未执行；本次先建立了 18 条静态路由黄金集。
