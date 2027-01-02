---
name: jac-tdengine-skill
description: 江淮涂装车间设备时序库（TDengine 3.4，库 paint_ts / paint_ts_hourly / paint_ts_daily）的探查与口径正确的聚合技能。覆盖 100 台涂装设备的六测点 UNB/VIB/BRG/TMP/CUR/SPD（对应 unbalance_um / vib_mm_s / bearing_temp_c / temp_c / current_a / speed_rpm），以及语义待确认的 bearing_index、全空的 voltage_v。当问题涉及膜厚烘房 PMT 炉温、喷房温湿度、风机振动/轴承/转速/电流的趋势、漂移、波动、退化速率、极值，或设备运行状态（run_state）、采样质量（quality）时使用；内含「测点是列不是 tag」「用子表名而不是 device_code 当设备身份」「停机样本会污染极值」「数据覆盖范围以实时查询为准」「环境表与告警表为空」等硬口径。数据基线包括 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、100 台涂装设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 5 条故事线。
license: internal-poc
compatibility: 只读 TDengine 3.4.x（REST 6041，库 paint_ts / paint_ts_hourly / paint_ts_daily）+ skills/_shared/jac_ts.py；不查 MySQL jac_paint_mes、不查 Neo4j Paint*；Python 3.11+
allowed-tools: ts_query ts_profile run_skill mes_sql
metadata:
  domain: jac-zunjie-s800
  store: tdengine
  version: "2.0"
  owner: jac-poc
---

# jac-tdengine-skill

本项目**唯一**的时序库是 TDengine。100 台涂装设备的六测点只在这里，
56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）的实测结果只在 MySQL ——
两者是不同的事实，不能互查也不能相加。

## 一、库与表的拓扑（5 张超级表分布在 3 个库）

| 逻辑名 | `库.超级表` | 状态 | 说明 |
|---|---|---|---|
| `equip` | `paint_ts.st_equip_metric` | **有数据** 100 子表（行数以实时查询为准） | 设备宽表，8 个测点列 |
| `env` | `paint_ts.st_env_metric` | 空表 | 环境温湿度（temp_c / humidity_pct / pressure_pa / pm_pct / dew_point_c） |
| `alarm` | `paint_ts.st_alarm_event` | 空表 | 报警事件流 |
| `hourly` | `paint_ts_hourly.st_equip_hourly` | 空表 | 小时聚合（avg/max/min/std/p95/cnt/run_ratio） |
| `daily` | `paint_ts_daily.st_equip_daily` | 空表 | 日聚合 |

> ⚠ `SHOW paint_ts.STABLES` 只返回 **3** 张 —— 小时/日两张在**别的库**里
> （`DURATION`/`KEEP` 不同：明细 365 天、小时 730 天、日 3650 天）。
> 说"5 张超级表"时必须带库名。

`st_equip_metric` 的结构：

* **六测点列**（业务码 → 列名）：`UNB` → `unbalance_um`、`VIB` → `vib_mm_s`、
  `BRG` → `bearing_temp_c`（本项目补充）、`TMP` → `temp_c`、
  `CUR` → `current_a`、`SPD` → `speed_rpm`
* **辅助测点列**（2 个）：`bearing_index`（源清单语义待确认）、`voltage_v`（全 NULL）
* **状态列**（2 个）：`run_state`（1 运行 / 0 停机）、
  `quality`（**数据语义标记**，不是质量判定：`2` = 该设备有 `bearing_index`、
  语义待确认；`0` = 没这一列。实测 `2` 占 937,440 行、`0` 占 70,560 行 = 7 台）
* **tag**（9 个）：`area_code`、`area_name`、`system_code`、`system_kind`、
  `device_code`、`device_name`、`device_type`、`device_class`、`src_level`

## 二、九条硬口径（违反就会得到看似合理的错答案）

1. **测点是列，不是 tag。** 没有 `param_code` 这一列；`param` 只能传上面 8 个列名
   （`temp_c`，不是 `P-TMP`）。业务码 UNB/VIB/BRG/TMP/CUR/SPD 只在文档里做别名。
2. **设备身份用子表名（`tbname`），不是 `device_code`。** 全库只有 **73 个**
   `device_code`（含 `@SYSTEM` 哨兵），其中 16 个跨实例复用（27 个复用实例）——
   拿它分组会把不同工段的设备并成一条曲线。子表名形如 `d_ed01_pe201pp101`、
   `p_spts02_eau104`；生成规则是 `d_<area_code>_<device_code>`（小写、非法字符
   替换下划线、同区域冲突加 `_2`，中文设备名用 `p_<crc32>`）。用
   `python scripts/main.py devices --code EAU103FAN061_MA1 --json` 查
   device_code → 子表名/uid 的映射。
3. **行数 ≠ 读数。** 一行 = 一台设备一个时刻的 5~6 个非空测点。
   当前实测 1,008,000 行 = **6,115,200** 个非空读数（637 条有效序列，有缺测）；
   具体行数与覆盖范围以实时查询为准。问"多少条数据"要问清是行还是读数。
4. **`voltage_v` 是全 NULL 空列。** 建表留了位，生成器没写值；任何"平均电压"都是编的。
   `bearing_temp_c` 是 FAN/PUMP 的合成补充列（100 台都有读数），不是源清单原始测点。
   有效序列 637 = 800（100×8）− 163（voltage 全空 + 部分设备缺列）。
5. **`run_state` 与 `quality` 都不是 OK/NOK 判定。** `run_state=0` 是**停机**
   （每天约 8 小时，占 33%），`quality` 是「轴承测点语义待确认」的标记位
   （`2` = 有 `bearing_index`，`0` = 没有）。涂装参数是否超限要看
   `mes_paint_param_result.status_code`，不是这里。
   停机时列**不是全 NULL**：`speed_rpm=0`、`vib_mm_s≈0.15`、`current_a≈0.4`、
   `temp_c` 缓降 12 ℃，只有 `unbalance_um` 是 NULL（转速为 0 测不出不平衡量）。
6. **算极值/波动前先决定要不要剔除停机样本。** 停机时温度降 12 ℃，会把
   `min` 拉低、把 `cv` 放大；`agg` 子命令同时给两套数。
7. **数据覆盖范围以实时查询为准（先查 `MIN(ts)` / `MAX(ts)`）。**
   问窗口外日期返回 0 行是数据范围问题，**不是故障**。
8. **REST 的 `ts` 是 ISO 字符串**，跨库比对前必须用 `jac_ts.td_parse_ts()`
   归一成毫秒；不要手工加减 8 小时。
9. **环境表、告警表是空的。** 问"车间湿度""昨天有哪些报警"必须如实回答
   "演示数据为空"，不能用设备表数据凑。

## 三、测点列速查（`metrics` 子命令可复核）

| 业务码 | 测点列 | 含义 | 单位 | 有读数的设备数 | 读数条数 |
|---|---|---|---|---|---:|---:|
| `TMP` | `temp_c` | 温度（随 system_kind 双语义） | ℃ | 87 | 876,960 |
| `VIB` | `vib_mm_s` | 振动速度 | mm/s | 91 | 917,280 |
| `BRG` | `bearing_temp_c` | 轴承温度（合成补充） | ℃ | 100 | 1,008,000 |
| `SPD` | `speed_rpm` | 转速 | rpm | 89 | 897,120 |
| `CUR` | `current_a` | 电流 | A | 86 | 866,880 |
| `UNB` | `unbalance_um` | 不平衡量 | μm | 91 | 611,520（停机时 NULL） |
| — | `bearing_index` | 轴承综合指标（语义待确认） | — | 93 | 937,440 |
| — | `voltage_v` | 电压 | V | **0（空列）** | 0 |

合计 **637** 条有效序列 / **6,115,200** 个读数。设备类型只有 `FAN`（风机）与
`PUMP`（泵），分属 **17** 个区域（`前处理电泳`、`面漆烘房`、`套色喷房送风` …）。

## 四、子命令

```bash
# 5 张超级表：库、行数、子表数、列/tag 清单
python scripts/main.py supertables --json

# 8 个测点列：业务码、单位、有读数的设备数（取数前先看一眼）
python scripts/main.py metrics --json

# ⭐ 设备台账：device_code / uid → 子表名（不连库，毫秒级）
python scripts/main.py devices --code EAU103FAN061_MA1 --json
python scripts/main.py devices --uid SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1 --json
python scripts/main.py devices --area 面漆 --json

# 区域 × 测点 覆盖矩阵（格子 = 有读数的子表数，不含具体子表名）
python scripts/main.py matrix --json
python scripts/main.py matrix --area 面漆 --json

# 单曲线画像：描述统计 + 趋势（斜率/日、R²、方向）+ 停机占比
python scripts/main.py profile --entity d_ed01_pe201pp101 --param temp_c --json
python scripts/main.py profile --entity d_ed01_pe201pp101 --param temp_c --day YYYY-MM-DD --json
python scripts/main.py profile --entity d_ed01_pe201pp101 --param temp_c --running-only --json

# 序列：原始点，或服务端降采样（INTERVAL + AVG，窗口起点用 _wstart）
python scripts/main.py series --entity d_ed01_pe201pp101 --param temp_c --every 3600 --json

# 极值对照：全样本 vs 生产样本（run_state=1）
python scripts/main.py agg --entity d_ed01_pe201pp101 --param temp_c --json

# 数据可用性：缺测率 / 停机占比 / 恒定值 / 滞后（blockers 与 warnings 分开）
python scripts/main.py quality --entity d_ed01_pe201pp101 --param temp_c --json

# 只读 SQL 直查（拒绝多语句与写操作）
python scripts/main.py sql --query 'SELECT area_name, COUNT(*) AS n FROM paint_ts.st_equip_metric GROUP BY area_name' --json

# 口径自检（5 表 / 637 序列 / 1 空列 / 空表如实报空）
python scripts/main.py check --json
```

时间窗四选一（互斥），默认 = 数据末日整天：

```bash
--day YYYY-MM-DD                              # 只查这一天（00:00:00 ~ 23:59:59.999）
--start YYYY-MM-DD --stop YYYY-MM-DD          # ISO 日期，只写日期时 stop 补到 23:59:59.999
--start YYYY-MM-DDT06:00:00                   # 带时分秒
--days N                                      # 截至数据末日回溯 N 天
```

## 五、拿到结果后的写法

- 必须写清 **子表名 + 测点列 + 时间窗 + 是否剔除停机样本**。
- 报趋势要带 R²；`R² < 0.3` 只能说"看不出趋势"，不能说"平稳"。
- 报极值/波动要说清用哪一套样本（全样本 / `run_state=1`），两套差得很远。
- 与 MySQL 并列时用"两个不同的库"，明确写出"未相加、未互查"。
- 表是空的就回答"演示数据为空"，不要用设备测点去替代环境/告警事实。

## 六、环境与连接（测试 / 生产）

本技能**不持有任何连接地址**，一律由 `skills/_shared/jac_datasource.py` 解析
`tdengine` 段，所以同一份代码在测试机和信创生产机上都能跑：

| 优先级 | 来源 |
| --- | --- |
| 1 | `JAC_TDENGINE_URL/USER/PASSWORD/DATABASE/TIMEOUT` 环境变量 |
| 2 | `config/env/{JAC_ENV}/db_config.json` 的 `tdengine` 段 |
| 3 | `config/db_config.json` 的 `tdengine` 段（测试默认值） |
| 4 | 内置默认（`http://127.0.0.1:6041`） |

- `JAC_ENV` 由父进程/容器环境继承，**脚本里不要写死 IP、端口、口令**。
- `JAC_ENV=prod` 却解析到 `127.0.0.1` 会直接 `ConfigError` 失败（防止"生产连测试库"静默查 0 行）；演练时可用 `JAC_STRICT_ENV=0` 临时关闭。
- 排查连接问题先跑：`python skills/_shared/selftest.py --datasources`（加 `--probe` 会真连一次库，只报 ok/version）。

## 近期补充：告警表为空不等于平台无告警

- `paint_ts.st_alarm_event` 为空只表示 TDengine 超级表没有数据；平台运行期告警/预警工单/静默在归档库 `jac_alarm_event`、`jac_warning_ticket` 等表，勿用 TDengine 空结果推断全系统无告警。
- 需要查询工单闭环/通知/静默/生产日历/非生产窗口/健康掩码请走 `jac-warning-ops`（只读归档库）。
