---
name: influxdb-skill
description: >
  InfluxDB 2.x 时序数据库操作技能。支持 Bucket 的创建/查看/更新/删除，
  数据的写入插入（单条/批量/Line Protocol/CSV/JSON）、读取查询
  （原生 Flux、便捷过滤、窗口聚合）、按时间范围与 predicate 删除数据，
  以及各种复杂逻辑的数据分析查询。内置产线时序 schema/数据字典
  （字段定义/类型/含义/tag-field 归属，seat_line/seat_rail/foam_line/scm_events）。
  内置常用操作脚本；当现有脚本无法满足需求时，根据用户意图动态生成
  Python/Flux 脚本执行读写删改操作。
license: MIT
allowed_tools:
  - run_in_terminal
  - create_file
  - read_file
---

# InfluxDB 2.x 操作技能

## 技能概述

本技能封装对 InfluxDB 2.x 的常见运维与数据操作，涵盖：

- **Bucket 管理**：创建、列出、查看、更新保留策略、删除。
- **写入 / 插入**：命令行单条、批量、Line Protocol、CSV / JSON 文件导入。
- **读取 / 查询**：原生 Flux、便捷过滤查询、窗口聚合、结果导出 CSV。
- **删除**：按时间范围 + predicate 删除数据。
- **复杂逻辑查询**：分组、pivot、top/bottom、差值、滑动平均、异常检测等
  （参考 `reference/influxdb_query_and_select.md`）。

优先复用 `scripts/` 下的现成脚本；若脚本无法覆盖用户需求，则**依据用户意图
动态生成脚本**并执行。

## 目录结构

```
influxdb-skill/
├── SKILL.md                  # 本文件
├── reference/                # 语法参考与操作样例（权威依据）
│   ├── influxdb_setting.md               # 连接配置与安全实践
│   ├── influxdb_create_and_write_and_insert.md  # 创建 Bucket / 写入样例
│   ├── influxdb_query_and_select.md      # 12 类查询/分析 Flux 样例
│   ├── influxdb_fqa.md                    # 常见问答
│   ├── schema-seat_line.md                # 焊装线数据字典（生成物）
│   ├── schema-seat_rail.md                # 滑轨线数据字典（生成物）
│   ├── schema-foam_line.md                # 发泡线数据字典（生成物）
│   └── schema-scm_events.md               # 供应链事件数据字典（生成物）
├── schema/                   # schema 真相源（JSON，运行时 loader 读取）
│   ├── seat_line.json / seat_rail.json / foam_line.json / scm_events.json
│   └── _README.md                        # 维护方式说明
├── scripts/                  # 可执行操作脚本
│   ├── influx_client.py      # 共享连接工具（所有脚本 import 它）
│   ├── manage_bucket.py      # Bucket 增删查改
│   ├── write_data.py         # 写入/插入数据
│   ├── query_data.py         # 读取/查询/聚合
│   ├── delete_data.py        # 删除数据
│   └── requirements.txt      # 依赖
└── data/                     # 输入/输出数据文件（示例与临时数据）
    ├── sample.csv
    └── sample.json
```

## 连接配置

脚本从环境变量读取配置，未设置时回退到 `reference/influxdb_setting.md` 中的默认值。

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `INFLUXDB_URL` | `http://localhost:8086` | 服务地址 |
| `INFLUXDB_TOKEN` | *（见 reference）* | 访问 Token，**建议用环境变量注入** |
| `INFLUXDB_ORG` | `shiyu` | 组织名 |
| `INFLUXDB_BUCKET` | `shiyu` | 默认 Bucket |

```bash
export INFLUXDB_URL="http://localhost:8086"
export INFLUXDB_TOKEN="你的专用Token"
export INFLUXDB_ORG="shiyu"
export INFLUXDB_BUCKET="shiyu"
```

> ⚠️ 安全：生产环境请勿硬编码 Token，使用最小权限专用 Token。

## 环境准备

```bash
cd skills/influxdb-skill/scripts
pip install -r requirements.txt
python3 skills/influxdb-skill/scripts/influx_client.py          # 验证连接
```

## 工作流程

### 步骤 1：识别用户意图

将用户请求归类到以下操作类别：

| 类别 | 关键词 | 使用脚本 |
|------|--------|----------|
| Bucket 管理 | 创建/删除/列出 bucket、保留策略 | `manage_bucket.py` |
| 写入数据 | 写入/插入/导入、上报数据 | `write_data.py` |
| 查询数据 | 查询/读取/统计/聚合/分析 | `query_data.py` |
| 删除数据 | 删除/清理某段数据 | `delete_data.py` |
| 复杂分析 | 分组/pivot/排名/差值/滑动平均/异常检测 | 见步骤 3 |
| 产线数据字典 | 产线字段/信号位/表结构/schema/tag/field 归属 | `reference/schema-*.md` |

### 步骤 0：涉及产线数据时——先读数据字典

写 Flux 或生成脚本前，若涉及本项目产线（焊装 FS01~FS11/A01~A03、
滑轨 ST00~ST90/RA01、发泡 HK1/HK2/LOOP、供应链事件），**必须先读对应的
数据字典**，确认 measurement 名、tag/field 归属与字段含义：

- 焊装线：`reference/schema-seat_line.md`（bucket `seat_line_data`）
- 滑轨线：`reference/schema-seat_rail.md`（bucket `seat_rail_line_data`）
- 发泡线：`reference/schema-foam_line.md`（bucket `foam_line_data`）
- 供应链：`reference/schema-scm_events.md`（bucket `scm_events`）

程序化访问用 loader（勿手写路径）：

```python
import sys; sys.path.insert(0, 'skills/_shared')
from db_schema import load_influx_schema, get_measurement_fields, resolve_bucket
fields = get_measurement_fields('seat_rail', 'ST50')   # 含 common 字段
bucket = resolve_bucket('发泡线')                        # 别名/产线/桶名 → bucket
```

### 步骤 2：优先调用现成脚本

**Bucket 管理**
```bash
python3 skills/influxdb-skill/scripts/manage_bucket.py list
python3 skills/influxdb-skill/scripts/manage_bucket.py create --name iot_data --retention-days 30
python3 skills/influxdb-skill/scripts/manage_bucket.py get    --name iot_data
python3 skills/influxdb-skill/scripts/manage_bucket.py update --name iot_data --retention-days 90
python3 skills/influxdb-skill/scripts/manage_bucket.py delete --name iot_data --yes
```

**写入数据**
```bash
# 单条
python3 skills/influxdb-skill/scripts/write_data.py point --bucket shiyu --measurement temperature \
    --tags location=room1,sensor=T001 --fields value=23.5,battery=98
# Line Protocol
python3 skills/influxdb-skill/scripts/write_data.py line --bucket shiyu \
    --data 'weather,location=us temperature=82;weather,location=cn temperature=30'
# CSV / JSON 批量
python3 skills/influxdb-skill/scripts/write_data.py csv  --bucket shiyu --file skills/influxdb-skill/data/sample.csv
python3 skills/influxdb-skill/scripts/write_data.py json --bucket shiyu --file skills/influxdb-skill/data/sample.json
```

**查询数据**
```bash
# 原生 Flux
python3 skills/influxdb-skill/scripts/query_data.py flux --query 'from(bucket:"shiyu") |> range(start:-1h) |> limit(n:10)'
# 便捷过滤
python3 skills/influxdb-skill/scripts/query_data.py filter --bucket shiyu --measurement temperature \
    --field value --tags location=room1 --start -1h --limit 20
# 窗口聚合
python3 skills/influxdb-skill/scripts/query_data.py agg --bucket shiyu --measurement cpu --field usage \
    --start -1d --window 5m --fn mean
# 导出 CSV
python3 skills/influxdb-skill/scripts/query_data.py filter --bucket shiyu --measurement temperature \
    --field value --start -6h --csv skills/influxdb-skill/data/out.csv
```

**删除数据**
```bash
python3 skills/influxdb-skill/scripts/delete_data.py --bucket shiyu --measurement temperature \
    --start 2026-01-01T00:00:00Z --stop 2026-12-31T00:00:00Z --yes
```

### 步骤 3：脚本无法满足时——动态生成脚本

当用户需求超出现成脚本能力（例如复杂 Flux：`pivot`、`join`、`difference`、
`movingAverage`、多源 `union`、异常检测、跨 bucket 分析等），执行：

1. 阅读 `reference/influxdb_query_and_select.md` 找到最接近的样例语法。
2. 复用 `/skills/influxdb-skill/scripts/influx_client.py` 的 `get_client()` 获取连接，避免重复写配置。
3. 在 `/skills/influxdb-skill/scripts/` 或 `/skills/influxdb-skill/data/` 下用 `create_file` 生成一次性脚本，例如：

   ```python
   # /skills/influxdb-skill/scripts/_dynamic_task.py
   import sys, os
   sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
   from influx_client import get_client, INFLUXDB_ORG

   flux = '''
   from(bucket: "shiyu")
     |> range(start: -6h)
     |> filter(fn: (r) => r._measurement == "temperature" and r._field == "value")
     |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
   '''
   with get_client() as client:
       df = client.query_api().query_data_frame(flux, org=INFLUXDB_ORG)
       print(df.head())
       df.to_csv("../data/dynamic_out.csv", index=False)
   ```

4. 用 `run_in_terminal` 执行，检查输出并根据错误迭代修正。
5. 对写/删操作，生成脚本时务必保留确认逻辑，避免误删。

### 步骤 4：返回结果

- 查询类：输出记录摘要或导出的 CSV 路径。
- 写入/删除/Bucket 类：输出操作结果与影响范围。
- 出错时：读取错误信息，对照 `reference/influxdb_fqa.md` 排查后重试。

## 安全与注意事项

| 项目 | 说明 |
|------|------|
| Token 权限 | 创建 Bucket 需 `buckets:write` + `orgs:read`；删除数据需写权限 |
| 删除不可逆 | `delete_data.py` 与 `manage_bucket.py delete` 均需 `--yes` 确认 |
| 时间精度 | 写入默认纳秒；查询默认 UTC，展示时按需转时区 |
| 批量大小 | 单次写入建议 ≤ 5000 点，过大触发 413 |
| Flux 注入 | 对用户传入的 tag/measurement 做白名单校验，避免注入 |
| predicate 限制 | 删除只支持 measurement + tag，**不支持按 field value 删除** |

## 参考文档

- 连接与安全：`reference/influxdb_setting.md`
- 创建 / 写入：`reference/influxdb_create_and_write_and_insert.md`
- 查询 / 分析：`reference/influxdb_query_and_select.md`
- 常见问答：`reference/influxdb_fqa.md`
- 产线数据字典（字段/类型/含义/tag-field 归属）：
  `reference/schema-seat_line.md` · `schema-seat_rail.md` ·
  `schema-foam_line.md` · `schema-scm_events.md`
  （真相源在 `schema/*.json`，改结构后运行
  `python db_schema/gen_references.py` 重新生成）
