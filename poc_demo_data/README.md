# 江淮汽车 涂装车间工艺质量 POC 演示数据套件（历史 PdM 演示基线）

> **业务边界说明**：本目录为**历史 POC 演示数据**，其中涂装设备与时序数据仅作**设备预测性维护（PdM）**历史演示/回测证据；涂装工艺参数、缺陷故事、`Paint*` 图谱与相关 SQL 不再作为当前知识库、图谱、PFMEA、SPC/质量追溯的业务口径。当前业务对象为**车门拧紧**（见 `docs/车门拧紧域数据契约.md`、`conf/door_tightening_graph.json`、`conf/door_tightening_fmea.json`）。

依据《江淮涂装车间设备与工序技术标准及指标规范手册》（JH-PNT-STD-002，PdM 专用）生成，
用于 POC 系统（预测维护 / 历史根因回测 / 历史数据治理）演示。
**全部为模拟数据，不含任何真实车辆与供应商信息。**

## 一、数据范围

| 维度 | 规模 |
|---|---|
| 工艺参数点 | 56 个（10 道工序：前处理/电泳/电泳烘干/中涂/面漆/套色/返修/质检/输调漆/输送） |
| 车身 | 4,108 台（2026-08-13 → 2026-11-12，79 个生产日，两班倒） |
| 涂装参数记录 | 230,048 条（每车 × 56 点） |
| 曲线特征 | 46,641 条（炉温 PMT / 膜厚 / 黏度） |
| 涂装设备 | 100 台旋转设备 + 13 个工艺工位（复用 TDengine 设备注册表，主键 `区域/系统/设备`） |
| 设备健康快照 | 7,900 条（100 台 × 79 天） |
| 设备时序（TDengine） | 100 台 × 1 分钟采样；行数与覆盖范围以实时查询为准 |
| 注入时序异常 | 6 类：EAU103 VIB 抖动、EW101 BRG 异常抖动/尖峰、PE201 电流跌落/尖峰、EAU102 BRG 缓升、ASU603 转速振荡、EAU101 VIB 单点尖峰 |
| 涂料/化工供应商 | 14 家（T1×6 / T2×4 / T3×4） |
| 涂装物料 BOM | 56 项（T1/T2/T3 三级） |
| 缺陷事件 | 190 条（10 类涂装缺陷码） |
| 历史旧域图谱 | 12 类 `Paint*` 节点 / 13 类关系，4,621 节点 / 4,789 关系（仅作历史演示，当前知识库/图谱为车门拧紧 59 静态节点 / 110 关系） |

## 二、异常故事线（历史 POC 根因分析演示，仅作 PdM/历史回测证据）

| 编号 | 日期 | 现象 | 真值根因（四维分类） | 联动数据 |
|---|---|---|---|---|
| S1 | 11-03 A | MQ-01/MQ-03/MQ-06 面漆膜厚/色差超限（24 台 × 3 点 = 72 条） | 参数层：色浆批次 LOT-MQ-2610-B 施工黏度 58s 超上限 55s（T2 苏州颜料） | SPC 红灯、IQC 致命、RW001/002/003/008、TR001/002、供应商风险升「高」 |
| S2 | 11-05 | MQ-10 断面风速下降、MQ-05 桔皮 8 例 | 硬件层：面漆排风机 EAU103 叶轮积漆（本厂设备） | RW005、TR003、健康度下降后 11-06 清叶轮恢复 |
| S3 | 11-07 | ZT-08 PMT 波动、QC-04 附着力不足（208 条、53 条 NOK） | 硬件层：中涂烘房 EW101 轴承磨损（本厂设备） | RW004、TR004、SPC 连续 7 点上升 |
| S4 | 11-09 B | MQ-03/MQ-04 色差/光泽异常（5 台 × 2 点 = 10 条） | 运维层：新员工 OP-1026 闪干/换色清线不当（本厂班组） | RW006、TR005 |
| S5 | 全窗口 | EAU102 轴承温度 62→78 ℃ 缓升 | 硬件层：轴承磨损（本厂设备） | 健康度每日快照递减、RW007 进行中、TS 报警 |

故事线涉及的具体记录 ID 已写入 `poc_ground_truth.csv`，可直接用于根因命中率核算。

## 三、目录结构

```
poc_demo_data/
├── generate_data.py          # 数据生成器（纯标准库，改 CFG 可调规模/时间窗）
├── mqtt_sub.py               # MQTT 订阅探针（只打印报文，不落库）
├── mqtt_to_tdengine.py       # MQTT → TDengine 实时入库（解析/建表/合并/隔离）
├── run_mqtt_ingest.sh        # 启动脚本（性能默认值 / 前后台 / stop / status / logs）
├── sql/
│   ├── 01_mysql_ddl.sql      # MySQL 建库建表（jac_paint_mes，24 张表）
│   ├── 02_mysql_load.sql     # LOAD DATA 灌入脚本（生成器自动生成）
│   ├── 03_neo4j_schema.cypher# Neo4j Paint* 约束 + 演示查询
│   └── 05_verify_counts.sql  # 灌入验收核对（行数 + 故事线自检）
├── scripts/
│   ├── load_mysql.py         # MySQL 灌入（调 mysql 客户端，stdin 管道）
│   ├── load_tdengine.py      # TDengine 灌入（REST /rest/sql）
│   └── load_neo4j.py         # Neo4j 灌入（HTTP 事务端点，Paint* 标签）
├── docs/
│   └── tdengine_design.md    # TDengine 建库建表/子表命名/写入/查询/降采样全案
└── output/                   # 生成产物
    ├── csv/                  # 24 个 CSV → MySQL
    ├── tdengine/             # 7 个 .sql → TDengine
    └── neo4j/                # 17 个节点/关系 CSV → Neo4j
```

## 四、快速开始

```bash
# 1. 生成数据（约 1~2 分钟）
python generate_data.py

# 2. 灌 MySQL（需 local_infile=1）
python scripts/load_mysql.py --host 127.0.0.1 --user root --password CHANGE_ME

# 3. 灌 Neo4j（只写 Paint* 子图，旧图谱不动）
python scripts/load_neo4j.py --uri http://127.0.0.1:7474 --user neo4j --password CHANGE_ME

# 4. 灌 TDengine（可选，已有 paint_ts 数据可跳过）
python scripts/load_tdengine.py

# 5. 验收
mysql -uroot -p jac_paint_mes < sql/05_verify_counts.sql
```

## 五、关键口径

- 涂装参数结果只在 MySQL `mes_paint_param_result`；设备六测点只在 TDengine `paint_ts`。
- 时间列是 `ts`；实测值列是 `measure_value`；状态列 `status_code`；异常码 `error_code`。
- 规格限只来自 `conf/jac_spec_limits.json`（原始出处 `mes_paint_process_spec`），禁止 ±3σ 反推。
- 缺陷码 10 个：`D-PRT/D-ORO/D-SAG/D-COL/D-CRA/D-PIN/D-BLM/D-ADH/D-GLS/D-SEAL`。
- 涂装设备主键是 `区域/系统/设备`（`equipment_id`），不是会跨区域复用的 `device_code`。
- 旧业务库 `jac_poc_mes` / `jac_agent` 保留但本项目不读写。

## 六、实时链路：MQTT → TDengine

`mqtt_sub.py` 只负责订阅并把报文打印出来；`mqtt_to_tdengine.py` 沿用它的解码、
paho 双版本、`-h`=host 等约定，再加上「解析 → 建表 → 落库」这一段。

```bash
# 1. 离线看它到底会发什么 SQL（不连 broker、不连库）
python poc_demo_data/mqtt_to_tdengine.py \
    --replay poc_demo_data/real_data/real_data.txt --dry-run --print-sql

# 2. 回放一份抓包文本入库（验收/重放用，无需 broker）
python poc_demo_data/mqtt_to_tdengine.py \
    --replay poc_demo_data/real_data/real_data.txt

# 3. 实时订阅（默认订阅 YUCE/#，写 paint_ts）
python poc_demo_data/mqtt_to_tdengine.py -h 127.0.0.1 -p 1883

# 4. 严格注册表模式：未注册设备不建表，只落隔离池
python poc_demo_data/mqtt_to_tdengine.py --strict-registry
```

口径与实现要点：

- **零值一个不丢**：`speed_rpm=0` 正是停机信号，本脚本只统计 `zero_samples`，
  不做任何 `value` 过滤（设计文档 §8.5「0 是合法测量值」）。
- **宽表合并**：`st_equip_metric` 是宽表，而一条报文只带一个测点；TDengine 对
  同一 `(子表, ts)` 是**整行覆盖**，所以同 `(子表, ts)` 的多个测点会在 flush
  窗口（`--flush-interval`，默认 5 s）内合并成一行、一次写全 11 列，缺失列写
  `NULL` 而不是 0（否则 AVG 会被稀释）。见设计文档 §8.2/§8.3。
- **自动建库建表**：库/超级表按 `output/tdengine/00_create_ddl.sql` 的参数
  `IF NOT EXISTS` 创建（`code=954 Vnodes exhausted` 时自动降级 `VGROUPS 1` 重试）；
  子表先按 `dict/equipment_dictionary.json` 的 `physical_key` 命中复用（100 个物理
  实例，绝不会冒出 `_2`），真正的新设备才按命名规则建表并推导 9 个 tag。
- **失败隔离**：D1（测点自嵌套 `不平衡/振动`）、D4（路径截断）、D5（严格模式下
  未注册设备）等异常路径写入 `st_src_quarantine`，不污染设备宽表；多表语句被拒时
  自动拆成单表重发，单表仍失败则落死信（`--dead-letter`）。
- **配置**：默认读 `config/db_config.json` 的 `tdengine` 段，可用
  `JAC_TDENGINE_URL / USER / PASSWORD / TOKEN / DATABASE / TIMEOUT_MS` 覆盖。
- **依赖**：只有实时订阅需要 `paho-mqtt`；`--replay` 纯标准库即可跑。

### 6.1 启动脚本（推荐入口）

`run_mqtt_ingest.sh` 把「性能最优」的参数固化成默认值，所有参数都能用环境变量
覆盖，任何 Python 参数直接往后传（同名项以后传的为准）：

```bash
./poc_demo_data/run_mqtt_ingest.sh                    # 前台跑，Ctrl-C 退出（会先把队列写空）
./poc_demo_data/run_mqtt_ingest.sh -d                 # 后台跑（nohup + pid 文件）
./poc_demo_data/run_mqtt_ingest.sh status             # running pid=… / stopped
./poc_demo_data/run_mqtt_ingest.sh logs               # tail -f 日志文件
./poc_demo_data/run_mqtt_ingest.sh stop               # SIGTERM → 写空队列 → 落最后一段统计
./poc_demo_data/run_mqtt_ingest.sh restart

# 现场改参数：环境变量优先
MQTT_HOST=10.0.0.5 MQTT_TOPIC='YUCE/#' FLUSH_INTERVAL=1 ./poc_demo_data/run_mqtt_ingest.sh -d

# 回放验收
./poc_demo_data/run_mqtt_ingest.sh --replay poc_demo_data/real_data/real_data.txt --dry-run
```

默认值与取值理由：

| 环境变量 | 默认 | 为什么 |
| --- | --- | --- |
| `FLUSH_INTERVAL` | `2` | 攒批越久吞吐越高，但同 `(子表, ts)` 的合并窗口也越久；2 s 足够收齐一轮测点 |
| `MAX_ROWS_PER_FLUSH` | `20000` | 单次最多写 2 万行，积压时不会一次 flush 卡几十秒 |
| `QUEUE_SIZE` | `200000` | 收→写队列容量，5 万样本/秒的现场也能扛 4 s 尖峰 |
| `REPORT_INTERVAL` | `60` | 每分钟一段统计（车间/产线/设备/测点增量），写日志文件 |
| `REPORT_TOP` | `8` | 统计里最多列多少台设备（按样本数倒序，`0`=全列） |
| `TD_TIMEOUT` | `5` | 单条 SQL 5 s 超时（默认 30 s 会把写线程钉死） |
| `BREAKER_THRESHOLD` / `BREAKER_COOLDOWN` | `5` / `20` | 连不上 5 次即熔断 20 s，不再做无效重试 |
| `LOG_FILE` | `log/mqtt_to_tdengine.log` | 32 MB × 5 滚动，独立于 stdout |
| `GEN_DICT` | 自动探测 | 字典生成器位置（文件或目录），对应 Python 侧的 `JAC_GEN_DICT` |

脚本还会 `export PYTHONUNBUFFERED=1`、`MALLOC_ARENA_MAX=2`、best-effort
`ulimit -n 65535`，并在启动前检查 paho 是否安装、broker 端口是否连得通（不通只
告警，进程起来后仍会自动重连；`--replay` 模式跳过这两项）。

**部署只有 `poc_demo_data/` 也能跑。** 设备路由需要的常量（17 个工段白名单 /
6 个测点映射 / 11 列建表顺序 / 9 个 tag / 子表命名规则）在
`tools/gen_tdengine_dictionary.py` 里，脚本会按这个顺序找它：
`JAC_GEN_DICT` 环境变量 → `<仓库根>/tools/` → 脚本同级 → 当前目录 → 一层子目录。
都找不到时**回落到脚本内置的同一份快照**（启动日志会打一行 `⚠ 未找到 …，改用内置
快照`，不会退出）。回归测试会逐项比对内置快照与生成器，两边漂移直接红。想用仓库
里的最新口径：

```bash
GEN_DICT=/home/jac_admin/tools/gen_tdengine_dictionary.py ./run_mqtt_ingest.sh -d
# 或者把 tools/ 一起部署到 poc_demo_data/ 的同级目录
```

`dict/equipment_dictionary.json`（注册表：`physical_key → 子表名/tags`）与
`config/db_config.json`（TDengine 连接）是可选的：缺注册表时按命名规则现推并告警，
缺连接配置时用内置默认值。想跟演示库完全一致，就把 `tools/`、`dict/`、`config/`
跟 `poc_demo_data/` 一起部署。

### 6.2 为什么不会把订阅端堵死

MQTT 回调里**只做一次 `queue.put_nowait()`**，解析、建表、发 SQL 全在独立写线程：

```
paho 网络线程  --push()-->  queue(200k)  --写线程-->  解析/合并(≤2万行/次)  --REST-->  TDengine
   (永不阻塞)                (满则丢弃并计数)              (失败→熔断/拆分/死信)
```

- **回调不阻塞**：队列满时 `push()` 立刻返回 `False`，计入 `队满丢弃`，绝不
deadlock 在回调里（阻塞在这里会把压力反推给 broker，最终整条链路雪崩）。
- **单次写入有上限**：积压时每次只取 `--max-rows-per-flush` 行，写一批放一批，
积压期间内存与 CPU 都平稳。
- **熔断**：连接级失败（`code<0`，DNS/拒绝/超时）连续 `--breaker-threshold` 次后
打开熔断，冷却期内一个请求都不发、**缓冲不清空**；`code>0` 的 SQL 错误不算。
- **优雅退出**：`SIGTERM`/`Ctrl-C` → 停订阅 → 写空队列 → `flush()` → 打最后
一段统计，之后才退出；实测 36 万样本回放 4.5 s（约 8 万样本/秒）。

### 6.3 每分钟统计（写进日志文件）

每 `--report-interval`（默认 60 s）输出一段，同时进控制台与 `log/mqtt_to_tdengine.log`：

```
[2026-12-06 15:16:18] ── 最近 60 s ──
消费：消息 120000 / 样本 360000（零值 0）/ 坏值 0 | 队满丢弃 0
落库：行 60000 | SQL ok 6 fail 0 | 合并后丢弃行 0 | 隔离 5000
速率：26667.2 消息/s | 80001.5 样本/s | 13333.6 行/s
测点：转速 60000 / 电流 60000 / 温度 60000 / 振动 60000
车间：江淮涂装车间 360000
产线：前处理电泳(ED01) 180000 / 中涂烘房(HFZ01) 180000
设备：前处理电泳/超滤循环泵1 60000 / 前处理电泳/超滤循环泵2 60000 / 中涂烘房/排风机1 60000 …（共 6 项，仅列前 8）
耗时：flush 3 次，峰 534 ms | SQL 均 45.9 ms / 峰 126 ms | 积压 0 行（队列深度 0，峰值 75978）
累计：消息 120000 / 样本 360000 / 写入 60000 行 / 建表 1 张 / 熔断 0 次 | 覆盖 1 车间 / 2 产线 / 6 设备
```

口径：

- 所有数字都是**本窗口增量**，按次数倒序；`累计` 那一行才是启动至今的总量。
- **测点**：`温度/振动/…` 各多少个样本（`--report-top` 只截断设备，测点全列）。
- **车间**：`sourcePath` 第 1 段（`江淮涂装车间`）。
- **产线**：第 2 段工段名 + 工段码（`前处理电泳(ED01)`）——工段码就是产线码。
- **设备**：`工段/设备名`。挂工段是因为 `device_code` 不唯一（73 个码对应 100 个实例），
  只写设备名会把两条线上的同名设备混成一个。`--report-top N` 控制列几台（默认 8，`0` 全列）。
- 三级口径与测点**完全同源**（都在 `Ingestor._accept` 里、只对真正进缓冲的样本计数），
  所以「测点合计 == 产线合计 == 设备合计」；对不上就是有样本被隔离/丢弃了。
- 现场脏路径可能造出无数“设备”，三张统计表都有容量上限（车间 64 / 产线 256 / 设备 4096），
  超出后归到「（其他）」，不会把内存吃光。
- 隔离样本不计入设备统计（没有可落库的设备），但会在 `落库` 行的 `隔离 N` 里体现。

`--report-interval 0` 关闭分钟统计；`--stats-json` 让结束时多打一份 JSON（含
`workshop_counts` / `line_counts` / `device_counts` 三个字典）。日志用
`RotatingFileHandler` 写文件（默认 32 MB × 5），`--no-log-file` 关掉文件、
`--log-level DEBUG` 看逐条细节。

回归测试（不连 broker、不连库）：

```bash
python -m pytest tests/test_mqtt_ingest.py -q
```
