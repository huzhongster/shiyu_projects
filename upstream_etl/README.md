# upstream_etl — 上下游系统 8 接口例行采集

独立子项目：每 20 分钟调用一次上下游系统 8 个 HTTP 接口，把增量数据写入 GaussDB（M 兼容）`jac_paint_agent` 库的 8 张 ODS 表。

不依赖主项目代码，所有文件都在本目录内（`upstream_etl/`），不会改动主项目的 `tools/`、`db_schema/`、`services/`、`conf/`。

## 目录结构

```
upstream_etl/
├── upstream_etl.py          # CLI 入口（单次采集 / 建表 / 校验 / dry-run）
├── profile_compute.py       # 供应商多维画像 CLI（只读 ODS+MES，输出 JSON/CSV）
├── upstream_etl.sh          # Bash 封装：例行运行、常驻、一次性回捞、建表/校验/画像
├── requirements.txt         # httpx + psycopg2-binary
├── .env.example             # 环境变量模板（复制为 .env 后填口令/Token）
├── conf/upstream_etl.json   # 接口清单、表名、分页/响应风格、时间格式、重试与回补配置
├── conf/supplier_profile_weights.json  # 画像六维权重、anchors、派生口径（关键词/映射/阈值）
├── profile/                 # 画像模块：config / identity / sources / metrics / scoring / engine / report
├── sql/
│   ├── upstream_etl_schema.sql  # 8 张 ODS 表 + etl_sync_cursor + etl_sync_run 建表语句
│   └── init_schema.py           # 独立建表脚本（--dry-run / --verify）
├── src/
│   ├── config.py            # 配置 + .env 加载、校验
│   ├── db.py                # 连接、表结构元数据、已存在 id 查询、INSERT IGNORE 分批写入
│   ├── client.py            # HTTP POST（Authorization 原始 token）、重试退避、分页抓取
│   ├── schema_init.py       # 执行/校验建表 SQL
│   └── sync.py              # 时间窗口、分页入库去重、游标推进、运行记录
├── deploy/
│   ├── upstream_etl.cron        # crontab 示例（*/20）
│   ├── upstream-etl.service     # systemd oneshot service
│   └── upstream-etl.timer       # systemd timer（每 20 分钟）
├── tests/                   # 纯单测（伪造 HTTP 与 DB，不依赖真实环境）
├── logs/                    # 运行日志与文件锁（运行时自动创建）
└── conftest.py              # pytest 路径设置
```

## 接口与表对应关系

| key | 上游接口（path 前缀 `/jac_ipaas/dehoop_out/`） | 目标表 | 分页字段 | 响应风格 | 时间格式 | Token 组 |
|---|---|---|---|---|---|---|
| `srm_process_param` | `DT_SRM_ProcessParam_to_CMQCS` | `ods_srm_process_param` | `page/pageSize` | `data.rows` | `yyyy-MM-dd HH:mm:ss` | A |
| `srm_process_param_detail` | `DT_SRM_ProcessParamDetail_to_CMQCS` | `ods_srm_process_param_detail` | `page/pageSize` | `data.rows` | `yyyy-MM-dd HH:mm:ss` | A |
| `srm_quality_issue` | `DT_SRM_QualityIssue_to_CMQCS` | `ods_srm_quality_issue` | `page/pageSize` | `data.rows` | `yyyy-MM-dd HH:mm:ss` | A |
| `qms_incoming_record` | `DT_QMS_IncomingRecord_to_CMQCS` | `ods_qms_incoming_record` | `page/pageSize` | `data.rows` | `yyyy-MM-dd HH:mm:ss` | A |
| `qms_incoming_badness` | `dt_qms_incoming_badness_to_cmqcs` | `ods_qms_incoming_badness` | `page/page_size` | `data[]` | `yyyy-MM-dd` | B |
| `qms_allquestlist` | `dt_qms_allquestlist_to_cmqcs` | `ods_qms_allquestlist` | `page/page_size` | `data[]` | `yyyy-MM-dd` | B |
| `qms_reject_disposition` | `dt_qms_reject_disposition_to_cmqcs` | `ods_qms_reject_disposition` | `page/page_size` | `data[]` | `yyyy-MM-dd` | B |
| `qms_incoming_inspection` | `dt_qms_incoming_inspection_to_cmqcs` | `ods_qms_incoming_inspection` | `page/page_size` | `data[]` | `yyyy-MM-dd` | B |

辅助表：

- `etl_sync_cursor`：每个接口的水位（`last_end_time`、`last_success_time`）。
- `etl_sync_run`：每次运行记录（批次、窗口、页数、拉取/入库/丢弃数、状态、错误、耗时）。

## 安装与配置

```bash
cd upstream_etl
python3 -m pip install -r requirements.txt
cp .env.example .env
# 编辑 .env：数据库连接、base_url、两组 Token
```

`.env` 关键变量（其余可选变量见 `.env.example`）：

| 变量 | 说明 |
|---|---|
| `JAC_ETL_DB_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_NAME` | GaussDB 连接（默认端口 8000，库 `jac_paint_agent`） |
| `JAC_ETL_DB_SCHEMA` | 目标 schema，默认 `jac_paint_agent` |
| `JAC_UPSTREAM_API_BASE_URL` | 生产 `http://192.168.20.155:8000`，测试 `http://192.168.20.115:8000` |
| `JAC_UPSTREAM_TOKEN_GROUP_A` | 接口 1–4 的 Authorization 原始 token（不加 Bearer） |
| `JAC_UPSTREAM_TOKEN_GROUP_B` | 接口 5–8 的 Authorization 原始 token |
| `JAC_UPSTREAM_TOKEN_<KEY>` | 可选，按接口 key 单独覆盖（大写，如 `JAC_UPSTREAM_TOKEN_SRM_PROCESS_PARAM`） |
| `JAC_UPSTREAM_OVERLAP_MINUTES` | 回看分钟数，默认 5（date 接口有回看则重叠 1 天） |
| `JAC_UPSTREAM_INITIAL_BACKFILL_DAYS` | 首次运行回补天数，默认 1 |

支持 `--env prod` 加载 `.env.prod`（`JAC_ENV` 也可指定）；进程环境变量优先于 `.env` 文件，`.env` 不覆盖已存在的环境变量。

## 建表

```bash
# 只看将执行的语句（不连库）
python sql/init_schema.py --dry-run
# 执行建表（CREATE SCHEMA IF NOT EXISTS + CREATE TABLE IF NOT EXISTS）
python sql/init_schema.py
# 校验 10 张表
python sql/init_schema.py --verify
```

也可通过主 CLI：`python upstream_etl.py --init-schema` / `--verify-schema`。

## 运行

```bash
# 计划窗口预演（不连库、不调用接口）
python upstream_etl.py --once --dry-run

# 单次执行全部 8 个接口
python upstream_etl.py --once

# 只执行部分接口
python upstream_etl.py --once --api srm_process_param,qms_incoming_badness

# 手动指定时间区间（必须同时提供；date 风格接口会归一到自然日）
python upstream_etl.py --once --api srm_process_param \
  --start "2026-12-01 00:00:00" --end "2026-12-01 01:00:00"
python upstream_etl.py --once --api qms_incoming_badness \
  --start 2026-12-01 --end 2026-12-03
```

退出码：`0` 全部成功；`1` 有接口失败；`2` 配置/数据库连接等启动失败。日志写到 `logs/upstream_etl.log`（同时输出到 stderr），可用 `--log-file` 覆盖。

## Bash 封装脚本（例行 + 一次性回捞）

`upstream_etl.sh` 把上面的常用命令封装成子命令，避免手敲一长串参数：

```bash
chmod +x upstream_etl.sh

# 例行运行一次（全部 8 接口，按水位窗口）
./upstream_etl.sh once

# 只跑某个接口 / 预演 / 建表 / 校验
./upstream_etl.sh api srm_process_param
./upstream_etl.sh dry-run
./upstream_etl.sh init-schema
./upstream_etl.sh verify-schema

# 常驻：每 20 分钟执行一次（不装 cron 时可用；Ctrl+C 停止）
./upstream_etl.sh daemon
RUN_INTERVAL_MIN=15 ./upstream_etl.sh daemon

# 一次性回捞（自动按天分段、由旧到新；某段失败不中断，最后返回非 0）
./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-25 00:00:00"   # datetime 分段：8 个接口
./upstream_etl.sh backfill 2026-12-01 2026-12-25                            # date 分段：4 个 date 接口
BACKFILL_STEP=hour ./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-02 00:00:00"
./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-02 00:00:00" --api srm_process_param
BACKFILL_STEP=none ./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-02 00:00:00"   # 不分段

# 先预演回捞分段（ETL_DRY_RUN=1 给所有子命令附加 --dry-run，不连库不调接口）
ETL_DRY_RUN=1 ./upstream_etl.sh backfill "2026-12-01 00:00:00" "2026-12-03 00:00:00"
```

说明：

- `backfill` 默认按 `day` 分段（datetime 用 `YYYY-MM-DD HH:MM:SS` 区间，date 用 `YYYY-MM-DD` 自然日）；`BACKFILL_STEP=hour` 只对 datetime 分段生效，date 区间自动退回按天。
- datetime 分段时默认传入全部 8 个接口（4 个 date 接口会由 `sync.py` 自动归一到自然日）；date 分段时默认只传 4 个 date 接口。
- 回捞会自动把各接口水位推进到最后一个窗口，回捞结束后建议再跑一次 `./upstream_etl.sh once` 补齐到当前时间。
- 回捞期间如需避免与定时任务并发，可先停 timer/cron；脚本自身写入 `logs/upstream_etl_sh.log`（可用 `LOG_FILE` 覆盖），CLI 仍有 `flock` 并发保护。

并发保护：CLI 启动时对 `logs/upstream_etl.lock` 加 `flock` 非阻塞锁，前一次未结束时本次直接跳过（退出码 0）。

## 供应商多维画像计算（默认输出 JSON/CSV，支持 `--persist` 落库）

基于上游采集落地的 ODS 表 + MES 交付表（`mes_supplier_delivery`），按供应商计算六维画像并输出 JSON/CSV；Web 页面「全量供应商画像」使用 `--persist` 写入的五维快照。

```bash
./upstream_etl.sh profile --snapshot 2026-12-25 --days 28
./upstream_etl.sh profile --check-sources --dump-events   # 附带数据源诊断与事件明细
./upstream_etl.sh profile --supplier-code HW00123 --json-stdout
# 计算五维画像并落库（覆盖当日快照，供 Web 查询）
./upstream_etl.sh profile-refresh --snapshot 2026-12-25
# 等价直接调用
python3 profile_compute.py --snapshot 2026-12-25 --out out/profile
python3 profile_compute.py --snapshot 2026-12-25 --persist
```

参数：`--snapshot`（默认今天）、`--days`（默认取权重配置 28）、`--supplier-code`（可重复/逗号）、`--env`、`--schema`、`--mes-schema`、`--weights`、`--out`、`--dump-events`、`--check-sources`、`--json-stdout`、`--persist`。

落库说明：

- 目标表 `jac_supplier_profile_snapshot` 由主项目 `db_schema/sql/supplier_profile.sql` 创建；首次使用前先执行主项目表结构初始化/迁移（`db_schema.init_all_tables` 或服务启动时的 schema init）。
- `--persist` 会在事务内按 `snapshot_date` 替换旧快照；带 `--supplier-code` 时只替换指定供应商。`unresolved:*` 临时键跳过不落库。
- 落库维度为 5 维：`incoming / process / delivery / rectify / change_claim`，其中 `change_claim` = 原 `change` + `claim` 按权重合并，总分、评级、风险与六维结果一致；`dims_json` 保留 5 维指标明细，`metrics_json` 保留原始指标值。

输出（`out/profile/`）：

- `supplier_profile_<日期>.json`：总分/等级/风险、六维得分与指标明细（value/score/weight）、缺失维度、告警、数据源行数/诊断。
- `supplier_profile_summary_<日期>.csv`：宽表（总分、六维分、全部指标值）。
- `supplier_profile_indicators_<日期>.csv`：指标长表（每行一个指标，含 missing 标记）。
- `--dump-events`：`change_events_<日期>.csv`、`claim_events_<日期>.csv`。
- `--check-sources`：`supplier_profile_sources_<日期>.json`（各表窗口行数、fb_id 关联命中率、未解析供应商、告警）。

### 口径（与 `conf/supplier_profile_weights.json` 一一对应，可改配置不改代码）

| 维度 | 权重 | 指标 | 数据源与算法 |
| --- | --- | --- | --- |
| 来料合格率 incoming | 28 | 批次合格率40 / PPM 30 / 致命缺陷数20 / 重复不合格率10 | `ods_qms_incoming_inspection`（批次=`form_no`，判定=`final_judgment`）；PPM=Σpoor/Σ(qualified+poor)×1e6（分母为0时用 aog_number）；不良明细 `ods_qms_incoming_badness` 经 `fb_id=inspection.id` 关联，`defect_level` 按映射表（A/致命→致命、B/严重→严重、C/轻微→轻微）；重复=同（物料code, defect_type）下 NG 批次≥2 |
| 过程能力 process | 28 | Cpk最小值40 / SPC红灯30 / 判异20 / Cpk达标占比10 | `ods_srm_process_param` JOIN `ods_srm_process_param_detail`（`detail.process_param_id=param.id`），按（供应商, bom_code, check_item_name）分组；Cpk=min((USL-μ)/3σ,(μ-LSL)/3σ)（样本标准差 n-1，n≥5 且双边限）；红灯=超出[下限,上限]（无界限时回退 `check_conclusion` 不合格）；判异=\|v-μ\|>3σ |
| 交付履约 delivery | 14 | 准时率60 / 平均延迟天数25 / 缺件率15 | MES `mes_supplier_delivery`（`mes_supplier_delivery` 同 `services/supplier_score.py::_delivery_metrics`：delay_days≤0 为准时；缺件率=Σshortage/Σorder×100）。缺表时该维指标为 null |
| 整改及时率 rectify | 10 | 闭环率35 / 超期工单30 / 8D及时率20 / 复发次数15 | `ods_srm_quality_issue`（supplier_id 经 `ods_srm_process_param.supplier_id→supplier_code` 映射）；已闭环=`actual_completion_time` 非空或 `status` ∈ {2,已完成,已关闭,已闭环,已解决}；超期=未闭环且 `required_date`（回退 `d8_summary_date`）< snapshot；8D=闭环单中 `actual_completion_time ≤ COALESCE(d8_summary_date, required_date)`，无闭环记100；复发=按 `problem_code`（回退 bom_code）出现≥2次的组数 |
| 变更频次 change | 10 | 变更/让步批次70 / 涉及物料种类30 | `ods_qms_reject_disposition` 中 `final_mode/decision_opinion/disposal_opinion` 含“让步”的单据；批次=`form_no`，物料=`code`（回退 name）；`ods_srm_quality_issue` 中 `problem_scenario/title/problem_code` 含“变更/ECN/ECR”的仅作事件明细（不计入 chg_cnt） |
| 索赔 claim | 10 | 退货批次60 / 质量损失金额40（万元） | `ods_qms_reject_disposition` 含“退货/退运”的单据（批次=`form_no`）；金额优先取 SRM `ods_srm_quality_issue.claim_amount`（元，>0），否则 Σ `poor_number × 等级单价`（致命800/严重200/轻微50/默认50，`poor_number` 缺失时按 `checkout_number=inspection.form_no` 回退主表），最后 /10000 万元 |

- **窗口**：默认 `snapshot-27 .. snapshot`，各表按业务日期 `COALESCE(business_date, created_time)` 过滤（检验 `inspector_date`、过程参数 `check_date`、质量问题 `issue_date`、处理单 `checkout_data`、不良明细 `bad_entry_time`）。
- **缺失处理**：某表窗口内无数据 → 相应指标为 null（不记 0）；评分时该指标从分母剔除并重新归一；整维缺失取中性分 80；供应商在任一数据源出现即进入名单。
- **供应商识别**：`supplier_code`（去空格大写）优先 → `supplier_name` 反查 → `supplier_id` 映射（SRM 过程参数）；都失败记 `unresolved:<名称>` 并告警，不丢数据。
- **等级**：A≥90 优秀 / B≥80 良好 / C≥70 合格 / D≥60 预警 / E<60 淘汰；风险 低(A/B)/中(C)/高(D/E)。
- **与 `conf/supplier_t1_weights.json` 的差异**：用户口径描述为 28/28/14/1/1/1（合计 73%），当前默认沿用主项目 T1 权重 28/28/14/10/10/10（合计 100%）；如需改为 1/1/1 只改本目录 JSON 中 `weight` 字段即可。
- **真实运行前提**：`upstream_etl/.env` 需配置 GaussDB 的 `JAC_ETL_DB_*`（主项目 `.env` 指向的是 MySQL 本地库，psycopg2 不可用）；且需先回捞覆盖窗口的 ODS 数据：`./upstream_etl.sh backfill <start> <end>`。启用 `--persist` 还需先由主项目创建 `jac_supplier_profile_snapshot` 表。

## 定时调度（每 20 分钟）

crontab（参考 `deploy/upstream_etl.cron`）：

```cron
*/20 * * * * cd /opt/upstream_etl && /usr/bin/python3 upstream_etl.py --once >> /opt/upstream_etl/logs/cron.log 2>&1
# 或者复用封装脚本（日志同时落 logs/upstream_etl_sh.log）
*/20 * * * * /opt/upstream_etl/upstream_etl.sh once >> /opt/upstream_etl/logs/cron.log 2>&1
# 每日计算并落库五维画像快照（避开每 20 分钟的 ODS 采集；按需调整时间）
30 2 * * * /opt/upstream_etl/upstream_etl.sh profile-refresh >> /opt/upstream_etl/logs/cron.log 2>&1
```

systemd（参考 `deploy/upstream-etl.service` 与 `upstream-etl.timer`）：

```bash
sudo cp deploy/upstream-etl.service deploy/upstream-etl.timer /etc/systemd/system/
# 按实际部署路径修改 WorkingDirectory / ExecStart
sudo systemctl daemon-reload
sudo systemctl enable --now upstream-etl.timer
systemctl list-timers upstream-etl.timer
```

## 时间窗口与去重逻辑

- **水位**：每个接口在 `etl_sync_cursor` 记录上次成功窗口的 `end_time`；某次失败**不推进**水位，下次自动重试同一区间。
- **datetime 接口**：`start = 上次 end_time - overlap_minutes`，`end = 当前时间（秒级）`；首次 `start = now - initial_backfill_days`。
- **date 接口**：按自然日；`end = 今天`，`start = 上次 end 的日期 - 1 天`（重叠 1 天以覆盖迟到数据）；首次回补 `initial_backfill_days` 天。
- **去重丢弃**（不更新已存在行）：
  1. 页内出现相同 `id` 只保留第一条；
  2. 入库前 `SELECT id FROM <表> WHERE id IN (...)` 批量查询已存在 id；
  3. 已存在的直接丢弃，仅缺失行用 `INSERT IGNORE INTO ... VALUES (...),(...)` 分批（默认 200 行/批）插入；
  4. 缺少有效整数 `id` 的记录丢弃并记警告。
- **字段归一化**：`dict/list` 转 JSON 字符串；布尔转 1/0；数值列空串/非法值置 `NULL`；时间列空串置 `NULL`；插入时写入 `local_etl_time`（采集时间），上游的 `etl_time` 按原值入库。
- **分页终止条件**：空页 / 累计条数达到 `totalCount` / 无 `totalCount` 时本页不满 `page_size` / 达到 `max_pages`（默认 500）保护。

## GaussDB（M 兼容）注意事项

- 连接后执行 `SET search_path TO <schema>`。
- 不使用 `INSERT ... RETURNING`（生产 M 兼容模式不支持）；`run_id` 客户端生成，游标用 `UPDATE` 再 `INSERT` 规避。
- 使用 `INSERT IGNORE` 幂等写入；占位符统一 `%s`。
- 表字段类型采用保守集合：`BIGINT` / `DOUBLE PRECISION` / `TEXT` / `TIMESTAMP` / `DATE`；除 `id` 外全部可空，避免上游字段缺失/格式变化导致整批失败。

## 本地验证

```bash
cd upstream_etl
python -m py_compile upstream_etl.py profile_compute.py sql/init_schema.py src/*.py profile/*.py
python -m pytest tests -q
python sql/init_schema.py --dry-run
python upstream_etl.py --once --dry-run
```

## 排查

- `[上游请求]` / `[上游响应]`：每次请求的 payload、URL（不打印 token 明文）、状态码、耗时、响应顶层 `body_keys`、`code`、`msg`、`totalCount`。
- `[上游分页]` / `[上游字段]`：每页 `page/page_size/rows/totalCount`，首页记录字段名与示例记录（字段名不一致排查的关键）。
- `[DB表结构]` / `[字段对齐]` / `[字段不一致-*]`：入库前对比接口字段与表字段，分别为“接口多出（入库忽略）”“接口缺少（入库 NULL）”“疑似仅大小写/下划线不同”，都会带 api、table 和字段名列表。
- `[入库去重]` / `[入库完成]` / `[DB入库]`：本页有效记录数、库中原有 id 数、待插入数、分批插入行数与列名。
- `[入库-字段值异常]` / `[入库-字段值提示]`：数值无法解析置 NULL、时间字符串非标准格式、DATE 列含时间部分，按 (列, 类型) 只提示一次。
- `[水位推进]` / `[水位保持]`：游标变化情况。
- `[上游HTTP] ... status=...`：5xx/429/超时/连接错误会按 `backoff_base * 2^(n-1)`（上限 `backoff_max`）退避重试，重试次数 `max_retries`。
- `etl_sync_run.error_msg`：失败接口的错误摘要（最多 `max_error_len` 字符）。
- `[接口失败] ...（水位不推进）`：失败接口下次会重试同一窗口，已入库数据由去重逻辑丢弃。
- 配置改了不生效：`.env` 只在进程启动时加载，定时任务每次都是新进程；手动测试的同名 shell 环境变量会覆盖 `.env`。
