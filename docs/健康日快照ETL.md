# 设备健康日快照 ETL（health_daily_etl）

> **业务边界说明**：本文属于**设备预测性维护（PdM）**模块；`jac_paint_*` 为历史库名/schema 名，`mes_equipment_health` 等设备健康数据不参与知识库、图谱或 PFMEA 的涂装业务口径。

> 实现：`services/health_daily_etl.py`、`core/etl_config.py`。
> 调度：`conf/inspect_plans.json` 的 `INS-HEALTH-DAILY`（`5 * * * *`，每小时 05 分）。
> 适用：应用侧对 `mes_equipment_health` 保持只读，另用独立 ETL 账号按日回写。

> **机制：每轮例行重算并覆盖。** 目标日只要还存在数据/时间在流转，
> 快照就应该跟着更新 —— 不设「今天已经算过」闸门，也不要求目标日数据先「齐」。
> 唯一的保护是**覆盖率不下降**（见 §4、§9）：新一轮算出的行数明显少于库里
> 已有行数时，宁可保留上一轮结果，也不把已覆盖的设备擦掉。

## 1. 它做什么

```text
Scheduler 每小时 05 分
  → precheck（disabled / config_missing / ETL 库不可达 → skipped；不再拦“已完成/未就绪”）
  → TDengine 日聚合（st_equip_metric，run_state=1）
       └ 目标日无运行样本的设备，按 idle_metrics 白名单回退停机样本（置信度封顶）
  → conf/ts_anomaly_rules.json 阈值 + health-v1 评分
  → 覆盖率保护（本轮行数 < 已有行数 × preserve_ratio → 跳过，保留旧结果）
  → 事务：DELETE 目标日 + 批量 INSERT mes_equipment_health
  → 归档到 jac_health_score_snapshot
  → 顺带清理 90 天前的巡检批次（retention_days）
```

目标日默认是“业务今天的前一天”（`Asia/Shanghai`，遵循 `JAC_NOW` 演示时钟），
可用任务参数 `target_date=YYYY-MM-DD` 回填历史日。

## 2. 任务参数

`jac_inspect_task.params`（首次启动由种子写入，之后以 DB 为准）：

| 参数 | 默认 | 说明 |
|---|---|---|
| `target_date` | `null` | `null` = 前一天；指定日期用于回填 |
| `agg` | `max` | `max` / `avg`；`p95` 因 TDengine 超表限制降级为 `max` |
| `trend_days` | `7` | 传给 health-v1 的日 ratio 序列长度（上限 14） |
| `ready_lag_minutes` | `10` | 仅用于 `dataInfo` 诊断：目标日最后样本距 23:59 是否够近 |
| `min_samples` | `1` | 单设备日聚合最少样本数 |
| `run_state` | `1` | 只用运行样本；`null` 表示不过滤 |
| `idle_metrics` | `["TMP","BRG"]` | 整日只有停机样本时允许回退的指标白名单（见 §9） |
| `idle_confidence_max` | `0.6` | 停机回退行的 `confidence` 上限（0.1–1.0） |
| `preserve_ratio` | `0.8` | 覆盖率保护：本轮行数 / 已有行数 低于此值则不覆盖 |
| `min_coverage` | `0.8` | 覆盖率低于此值在批次 note 里 WARN（不阻断） |
| `retention_days` | `30` | 顺带清理多少天前的 `jac_inspect_run` 批次 |
| `device_metric_overrides` | `{}` | 设备 uid/子表 → 指标码（`VIB`/`BRG`/`TMP`） |
| `threshold_overrides` | `{}` | 设备 uid/子表 → `{指标: 阈值}` |
| `maintain_window` | `计划保养` | 写入 `maintain_window` |
| `root_cause_overrides` | `{}` | 设备/指标 → 根因分类 |

> 旧参数 `min_rows` / `force` / `require_ready` 已废弃：仍然接受（不报错，
> 只在启动后 WARN 一次），但不再影响任何判定 —— 覆盖策略统一由
> `preserve_ratio` 控制。

POC 种子里给 `SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1` 配了
`BRG` + 75℃ 覆盖；现场可在 DB 的 `params` 里改掉，不影响其它设备。

## 3. 指标、阈值与评分

- 设备清单来自 `dict/equipment_dictionary.json`（100 个物理实例）；
- 默认 `VIB` → `vib_mm_s`，无列/无数据回退 `BRG` → `bearing_temp_c`，
  再回退 `TMP` → `temp_c`；
- 阈值由 `skills/_shared/jac_ts_anomaly.resolve_rules()` 按
  `metric + system_kind + device_uid` 解析，取 `limit.high`；
- 评分复用 `skills/_shared/jac_health_score.score_snapshot()`：
  `0.60×余量 + 0.25×趋势 + 0.15×窗口`；
- 故障窗口只按“当前是否越限”写：
  - `current > threshold` → `目标日 ~ 目标日`（active，窗口分 60）；
  - 否则 `暂不预警`（窗口分 100）。
  不生成预测窗口，因此 ETL 生成的记录没有“预警提前量/leadDays”。

## 4. 幂等与事务

`mes_equipment_health` 没有唯一键，因此按**目标日整体**处理：

```sql
BEGIN;
DELETE FROM mes_equipment_health WHERE snapshot_date = %s;
INSERT INTO mes_equipment_health (15 个业务列) VALUES (...), ...;
COMMIT;
```

- 写入前校验目标库/schema（MySQL `DATABASE()`；GaussDB M
  `current_database()` + `current_schema()`），不一致立即失败；
- 计算行数为 0 时**不 DELETE**（返回 `skipped/no_rows`，批次记 `skipped`）；
- **覆盖率保护**：本轮行数 < 已有行数 × `preserve_ratio`（默认 0.8）时
  整轮跳过（`skipped/coverage_regressed`），旧数据原样保留；覆盖率上涨时
  不限（见 §9）；
- 任一步异常回滚，不会留下半天数据；
- 写入成功后清 `services.equipment.rows` 缓存，再归档
  `jac_health_score_snapshot`；
- 归档失败只记 ERROR，不回滚 MES；下一轮 `INS-EQ-10M` 仍会补归档。

> 目标日被视为本 ETL 独占。若上游 MES 也写同一天，需先协调，或把删除范围
> 改成“本 ETL 的设备集合”。

## 5. 配置与账号

ETL **不复用** `JAC_DB_*`，也不走 `ConfigManager.get_db_config("mysql")`。
配置优先级：

```text
JAC_ETL_DB_*  >  config/env/{env}/db_config.json[etl_mysql]
              >  config/db_config.json[etl_mysql]
```

| 变量 | MySQL 示例 | GaussDB M 示例 |
|---|---|---|
| `JAC_HEALTH_ETL_ENABLED` | `1` | `1`（授权后） |
| `JAC_ETL_DB_DIALECT` | `mysql` | `gaussdb` |
| `JAC_ETL_DB_HOST/PORT` | `127.0.0.1:3306` | `10.120.35.2:8000` |
| `JAC_ETL_DB_USER/PASSWORD` | `CHANGE_ME/***` | `CHANGE_ME/***` |
| `JAC_ETL_DB_NAME` | `jac_paint_mes` | `jac_paint_agent` |
| `JAC_ETL_DB_SCHEMA` | 空 | `jac_paint_mes` |

> 当前 `.env` / `.env.test` 临时复用测试 MySQL `root`，`.env.prod` 临时复用
> GaussDB `root`。正式上线建议按下面的最小权限示例换成独立 `CHANGE_ME` 账号。

生产账号最小权限（示例，按现场 DBA 规范调整）：

```sql
-- MySQL
CREATE USER 'CHANGE_ME'@'%' IDENTIFIED BY '***';
GRANT SELECT, INSERT, DELETE ON jac_paint_mes.mes_equipment_health TO 'CHANGE_ME'@'%';

-- GaussDB M（库 jac_paint_agent / schema jac_paint_mes）
CREATE USER CHANGE_ME PASSWORD '***';
GRANT USAGE ON SCHEMA jac_paint_mes TO CHANGE_ME;
GRANT SELECT, INSERT, DELETE ON jac_paint_mes.mes_equipment_health TO CHANGE_ME;
```

不要授予 DDL / TRUNCATE / DROP。`.env` / `.env.test` / `.env.prod` 当前均已设置
`JAC_HEALTH_ETL_ENABLED=1`；测试环境调度器仍默认关闭，需要自动执行时再显式设置
`JAC_INSPECT_ENABLED=1`。

## 6. 启用与回填

1. 建账号、授权，填 `JAC_ETL_DB_*`；
2. `JAC_HEALTH_ETL_ENABLED=1`；
3. 重启后端（进程启动时读配置）；
4. 回填历史日：把 `target_date` PATCH 成目标日再手动触发即可，无需 `force`
   —— 已有数据也会重算覆盖（只受 `preserve_ratio` 约束）：

```bash
# 注意 URL 编码；也可在前端计划编辑里改 params
curl -X PATCH \
  'http://127.0.0.1:8012/api/v1/inspect/plans/INS-HEALTH-DAILY?params=%7B%22target_date%22%3A%222026-08-12%22%7D'
curl -X POST http://127.0.0.1:8012/api/v1/inspect/plans/INS-HEALTH-DAILY/run

# 或走 CLI（会加载 .env；需显式开 ETL）
JAC_HEALTH_ETL_ENABLED=1 python tools/inspect_cli.py run \
  --task INS-HEALTH-DAILY --dry-run
```

5. 确认 `mes_equipment_health` 目标日行数、页面
   `/api/v1/equipment/health?snapshot_date=2026-08-12`、归档表；
6. 再让 `5 * * * *` 自动任务跑 —— 每小时都会重算前一业务日并覆盖。
   回填完成后把计划 params 的 `target_date` 改回 `null`，否则每小时都会重写该历史日。

> **升级注意**：`init_inspect_tables()` 只补缺失的计划，**不会**覆盖库里已有的
> cron/params。老环境升级后仍是 `*/10 * * * *` 且缺新参数（新参数都有代码默认值，
> 行为一致，只是重算更频繁）。要按文档节奏跑，PATCH 一次即可：
>
> ```bash
> curl -X PATCH --get \
>   --data-urlencode 'cron=5 * * * *' \
>   --data-urlencode 'params={"idle_metrics":["TMP","BRG"],"idle_confidence_max":0.6,"preserve_ratio":0.8,"min_coverage":0.8,"retention_days":30}' \
>   'http://127.0.0.1:8012/api/v1/inspect/plans/INS-HEALTH-DAILY'
> ```
>
> `params` 是**合并**语义（`update_task` 里 `{**old, **new}`），不会把
> `threshold_overrides` 这类现场配置冲掉。

若历史库已有该计划（`init_inspect_tables` 只补缺失），重启后会自动插入；
运行中的服务也可直接向前端 PATCH 参数，或手工插入
`jac_inspect_task` 后等调度器 60 秒对账。

## 7. 验证点

- `precheck`：只有 `disabled` / `config_missing` / `error` 会阻止执行；
  `已完成`、`数据未齐` 都**不再是闸门**（后者仅写进 `dataInfo` 供排查）；
- dry-run：`python tools/inspect_cli.py run --task INS-HEALTH-DAILY --dry-run`
  只读 TDengine，不写 MES；
- 正式写入：每小时一条 `ok` 批次（不是每天一条 —— 例行重算）；
- 覆盖率：批次 note 里带上 `coverage.scored/expected/ratio`；
  `ratio < min_coverage` 会在 note 末尾 WARN 但照常写入；
- 覆盖保护：把 TDengine 查询结果人为清空后重跑，应得到
  `skipped / coverage_regressed`，MES 行数不变；
- 回滚：模拟 INSERT 失败后目标日无残留；
- 归档：`jac_health_score_snapshot` 目标日行数跟 MES 一致（每轮覆盖，不累积重复）；
- 留存：批次超过 `retention_days` 的会在归档后被清掉（`snapshot_meta.cleanup`）。

## 8. 已知边界

- TDengine 历史覆盖不足时不再阻塞执行，但会算出 0 行 → 被覆盖率保护拦下，
  页面仍显示上一轮结果（TDengine 实际数据覆盖范围以实时查询为准）；
- 阈值来自 `conf/ts_anomaly_rules.json`，当前标注为“建议值”，上线前需业务确认；
- 只写 active 窗口，不生成预测窗口；
- `p95` 在 TDengine 3.4 超表上不可用，降级为 `max`（会在任务 note 里标注）；
- 停机样本回退**只解决“整天没有运行数据”**，不区分班中短时停机。

## 9. 例行覆盖与降级保护

### 9.1 为什么不是“算过就跳过”

旧实现用 `already_done` / `not_ready` 两道闸门守住幂等，副作用是：

- 目标日第一次算早了（TDengine 还只有半日数据），当天就再也不会补齐 →
  覆盖率长期停在 25/75 这种级别的分裂；
- 修了阈值或设备字典后，重跑还得人工 `force`，容易被忘。

改成每轮重算后，幂等靠“同一天整体 DELETE + INSERT”保证，**覆盖率靠下面
两条规则单向往上走**。

### 9.2 覆盖率保护（`preserve_ratio`）

```text
existing = SELECT COUNT(*) WHERE snapshot_date = 目标日
if existing >= 1 and incoming < existing * preserve_ratio:
    跳过整轮（不 DELETE）→ 批次 status=skipped, reason=coverage_regressed
```

- 只拒绝**明显变少**的写入；行数持平或上涨一律照写；
- `preserve_ratio=1.0` 可以关掉“允许缩水”，`0` 等于关闭保护（不推荐）；
- 目标日库里本就为 0 行时不受限制（首次写入）。

### 9.3 停机样本回退（`idle_metrics`）

工位整日停机时 `run_state=1` 样本为 0，该设备当天就没分 —— 这正是“100 台
台账只算出 25 台”的主因。第一轮查询命中不到的设备，会对白名单指标**补一次**
不带 `run_state` 过滤的查询：

- 白名单默认只剩 `TMP`（温度）、`BRG`（轴承温度）：停机后仍会缓慢回落到
  环境温度，读数有意义；
- `VIB`（振动）、`CUR`（电流）停机后是常量噪声，算进评分等于虚高，**不进白名单**；
- 回退行的 `confidence` 被压到 `idle_confidence_max`（默认 0.6）以下，
  前端可据此区分“真跑过的分”与“停机推断的分”；
- 批次结果里 `idleDevices` 列出用了回退的设备，`skipReasonCounts` 给出
  剩余未评分设备的原因（`目标日无运行数据` / `无可用阈值` /
  `仅有停机数据（指标不在回退白名单）`）。

### 9.4 台账降噪

`5 * * * *` 的计划一天会写 24 条批次，会把真正需要关注的日/周计划冲走，
所以巡检台账默认折叠「cron 间隔 ≤ 60 分钟」的计划（前端 `只看关键批次`）：

- 只折叠列表展示，数据仍完整落库；
- 被折叠计划的 `failed` 批次**不折叠**（`keep_failed=true`）；
- 指定了计划/类型筛选时自动不折叠；
- `retention_days`（默认 30）到期的批次在归档后被清理。
