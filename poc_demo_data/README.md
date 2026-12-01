# 江淮汽车 尊界S800 POC 演示数据套件

在样例数据集《20261112 尊界S800左前车门_Mo业务数据集.xlsx》口径基础上扩展生成，
用于 POC 系统（根因分析 / SPC-CPK / 追溯 / 预测维护 / 知识图谱）演示。
**全部为模拟数据，不含任何真实车辆与供应商信息。**

## 一、相对样例的扩展

| 维度 | 样例数据 | 本套件（丰富后） |
|---|---|---|
| 车门范围 | 仅左前门（LF） | 四门 LF/RF/LR/RR |
| 产线 | 总装-车门线 | 总装-车门线 + 焊装-车身线 + 涂装-面漆线 |
| 拧紧点 | 14 个 | 56 个（4 门 × 14） |
| 拧紧工具 | 6 把 | 16 把拧紧轴 + 4 焊枪 + 4 喷涂机器人 + 2 环境传感器 |
| 车辆 | 50 台 / 1 天 | 4108 台 / 79 个生产日（2026-08-13 ~ 11-12，近 3 个月，周日停产，两班倒） |
| 拧紧记录 | 700 条 | 230048 条（含 1181 条 NOK） |
| 设备时序 | 540 条（3 参数 1 设备） | 约 149.8 万点（设备/环境 126.8 万 + 拧紧结果 23.0 万，5 分钟间隔，InfluxDB LP） |
| BOM | 18 行 | 56 行（T1/T2/T3 三级） |
| 供应商 | 12 家 | 14 家（T1×6 / T2×4 / T3×4） |

## 二、异常故事线（POC 根因分析演示的核心，对齐样例真值口径）

| 编号 | 日期 | 现象 | 真值根因（四维分类） | 联动数据 |
|---|---|---|---|---|
| S1 | 11-03 A班 | LH-09/10/11 锁体点扭矩低于下限 12~17%（24 台 × 3 点 = 72 条） | 参数层：LOT-2610-B 螺栓摩擦系数 0.161 超上限（T2 宁波紧固件） | SPC 判异 + 红灯拦截、IQC 不合格、RW001/002/003/008、TR001/002、供应商画像 T2-001 升"高"风险 |
| S2 | 11-05 | 8 例拧紧滑牙（峰值骤降 + 角度突增） | 硬件层：TQ-014 套筒磨损（本厂设备） | RW005、TR003、TQ-014 健康度 11-06 换件后回升 |
| S3 | 11-07 | LH-01~04 铰链点扭矩偏高 4%~13%（208 条，53 条超限 NOK） | 参数层：TQ-011 标定漂移 2.1% | RW004、TR004、SPC 连续7点上升 |
| S4 | 11-09 B班 | LR-12/13 升降器点扭矩偏低（5 台 × 2 点 = 10 条） | 运维层：新员工 OP-1026 未按对角顺序拧紧 | RW006、TR005 |
| S5 | 全窗口 | TQ-026 轴端温度 38℃→47℃ 缓升越限 | 硬件层：轴承磨损 | 设备健康度每日快照递减、RW007（进行中）、时序带 A-TMP-H 报警 |

故事线涉及的具体记录 ID 已自动写入 `poc_ground_truth.csv`，可直接用于根因命中率核算。

## 三、目录结构

```
poc_demo_data/
├── generate_data.py          # 数据生成器（纯标准库，改 CFG 可调规模/时间窗）
├── sql/
│   ├── 01_mysql_ddl.sql      # MySQL 建库建表（19 张表，utf8mb4/InnoDB/中文注释）
│   ├── 02_mysql_load.sql     # LOAD DATA 灌入脚本（生成器自动生成，路径已填好）
│   ├── 03_neo4j_schema.cypher# Neo4j 约束 + 演示查询示例
│   └── 05_verify_counts.sql  # 灌入验收核对（行数 + 故事线自检 + 字段完整率）
├── scripts/
│   ├── load_mysql.py         # MySQL 灌入（调 mysql 客户端，stdin 管道方式）
│   ├── load_influxdb.py      # InfluxDB 2.x 灌入（纯标准库，gzip 分批）
│   └── load_neo4j.py         # Neo4j 灌入（纯标准库 HTTP 事务端点，无需装 driver）
├── docs/
│   └── influxdb_design.md    # 时序库 measurement/tag/field 设计
└── output/                   # 生成产物
    ├── csv/                  # 19 个 CSV → MySQL
    ├── influx/               # 5 个 .lp → InfluxDB
    └── neo4j/                # 17 个节点/关系 CSV → Neo4j
```

## 四、快速开始

```bash
# 1. 生成数据（约 1~2 分钟，产出见 output/）
python generate_data.py

# 2. MySQL（需服务端 local_infile=1）
python scripts/load_mysql.py --host 127.0.0.1 --port 3306 --user root --password <pwd>

# 3. InfluxDB 2.x（先创建 bucket：poc_ts）
python scripts/load_influxdb.py --url http://localhost:8086 --org jac --bucket poc_ts --token <token>

# 4. Neo4j（Bolt 之外的 HTTP 方式，无需安装任何依赖）
python scripts/load_neo4j.py --uri http://localhost:7474 --user neo4j --password <pwd>
```

## 五、库分工

| 存储 | 内容 | 说明 |
|---|---|---|
| MySQL `jac_poc_mes` | 19 张 MES 业务表 | 主数据、工单、拧紧结果、质量事件、POC 用例/真值/验收 |
| InfluxDB `poc_ts` | `mes_tool_metric` / `mes_env_metric` / `tightening_result` | 设备时序 + 拧紧结果时序（供 SPC/CPK 取数演示） |
| Neo4j | 9 类节点 / 9 类关系 | BOM 层级、供应商穿透、VIN-批次追溯、FMEA 本体关联 |

验收核对：灌入完成后执行 `sql/05_verify_counts.sql`，行数应与本 README 第一节一致，
核心字段完整率 = 1，S1/S3 故事线自检应有预期行数。
