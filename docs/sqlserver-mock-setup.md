# SQL Server 2022 Mock Database

`tools/sqlserver_mirror.py` parses `HSMES_FengMei_SH_MP` from the HTML dictionary, generates SQL Server DDL and deterministic mock inserts, and can execute them in a SQL Server 2022 Docker container.

## Validate and Generate

```bash
python3 tools/sqlserver_mirror.py --check
python3 -m unittest discover -s tests -p 'test_sqlserver_mirror.py'
python3 tools/sqlserver_mirror.py --emit-sql --seed 20261123 --as-of 2026-11-23T00:00:00Z
```

The dictionary contains 92 `dbo` tables and 1,869 columns. The default mock profile inserts 5 rows into configuration/dimension-like tables and 50 rows into event-like tables. With the current dictionary that is 2,395 rows. Fix both `--seed` and `--as-of` to reproduce the same dataset.

## Execute in Docker

The default container name is `mssql-linux`. The container must run `mcr.microsoft.com/mssql/server:2022-latest`, and its `MSSQL_SA_PASSWORD` environment variable must be available to `docker exec`.

```bash
python3 tools/sqlserver_mirror.py --execute --seed 20261123 --as-of 2026-11-23T00:00:00Z
```

Execution refuses to alter an existing target database. `--resume-empty` is only for an empty partial build: it refuses if any rows exist or if objects are outside the dictionary. It does not drop or truncate objects. `--archive-existing` renames the populated database to `HSMES_FengMei_SH_MP_archived_<UTC stamp>` (and moves its physical `.mdf`/`.ldf` aside) so a fresh build can reuse the canonical database name without losing data.

Keep SQL Server credentials out of command history, source files, generated SQL, and logs. A password pasted into a chat or terminal transcript should be rotated. For a local-only development container, bind SQL Server to `127.0.0.1` rather than all host interfaces.

## 200× Analytics Dataset

The scale factor multiplies the default profile (5 dimension / 50 event rows) by `N`.

| profile | dimension rows | event rows | total rows |
| --- | --- | --- | --- |
| default (`--scale 1`) | 5 | 50 | 2,395 |
| `--scale 200` | 1,000 | 10,000 | 479,000 |

The 200× total is exact: 49 configuration/dimension tables × 1,000 + 43 event/log tables × 10,000.

```bash
# offline: measure the script before touching the container (~135 MB, ~45 s to generate)
time python3 tools/sqlserver_mirror.py --emit-sql-file /tmp/seed_200x.sql \
    --scale 200 --seed 20261123 --as-of 2026-11-23T00:00:00Z --analytics-indexes

# load: keeps the previous dataset aside, then builds 479,000 rows (~4 min in Docker)
time python3 tools/sqlserver_mirror.py --execute --scale 200 --seed 20261123 \
    --as-of 2026-11-23T00:00:00Z --analytics-indexes --archive-existing

# verify structure, volume, key uniqueness, the business window and a few text2sql queries
python3 tools/verify_sqlserver_dataset.py --scale 200 --as-of 2026-11-23T00:00:00Z
```

### Flags that matter at this volume

| flag | effect |
| --- | --- |
| `--scale N` | dimension rows = 5N, event rows = 50N (conflicts with the explicit row counts) |
| `--days N` | width of the business-time window ending at `--as-of` (default 30) |
| `--batch-rows N` | rows per multi-row `INSERT` (default 500, max 1000); smaller values lower the peak transaction size |
| `--analytics-indexes` | adds a nonclustered index per table on its first date column and first join key, then `UPDATE STATISTICS` |
| `--emit-sql-file PATH` | streams the script to disk instead of stdout (stdout is unusable at ~135 MB) |
| `--archive-existing` | renames the existing database (and its files) aside before a fresh build |

### What the generator keeps realistic

* Every event row is planned once (`RowPlan`): start/end time, outcome, work order, battery pack, station,
  equipment, operator, route step, AGV and trolley come from shared key pools, so `*Code`/`*No` columns join
  across tables instead of being unrelated random strings.
* `StartTime`/`EndTime`/`CycleSeconds` agree for every row, and all timestamps fall inside the window.
* `NGCount`, `AttemptNo`, `ProducedQty` and `Status`/`Result` follow the row outcome (80 % ok / 15 % NG / 5 % retry).
* Categorical integers use a small code space, identifiers keep a unique numeric tail even in short columns,
  and measurements (voltage, torque, glue weight, temperature…) stay inside plausible ranges.
* Generated text is ASCII-only on purpose: `sqlcmd` reads redirected input as ANSI, so CJK literals would
  need `-f 65001`. Table and column *descriptions* still carry the dictionary's Chinese text.

### Verifying a load

`tools/verify_sqlserver_dataset.py` prints one `[PASS]`/`[FAIL]` line per check and exits non-zero on failure:

```
[PASS] tables (92 vs dictionary 92)
[PASS] columns (1869)
[PASS] primary keys (64)
[PASS] total rows (479000 vs planned 479000)
[PASS] row counts per table (all match)
[PASS] primary key uniqueness (64 tables) (no duplicates)
[PASS] datetime values inside the window (91 columns) (all inside)
[PASS] text2sql: daily output and NG events (5 result rows)
[PASS] DBCC CHECKDB (no errors reported)
```

Use `--skip-checkdb` for a quick pass and `--scale`/`--as-of`/`--days` to match the load you are verifying.

## 业务画像数据集（`tools/line_mock.py`）

`sqlserver_mirror.py` 造的是「结构压测数据」：行数对得上、类型对得上、但是随机值。
看板、质量 SPC、直通率这些页面要的是**业务上讲得通**的数据，所以另有一条生成链：

```bash
python -m tools.line_mock --plan-only --days 3     # 只跑排产仿真，看计划是否合理
python -m tools.line_mock --emit-sql               # 生成脚本到 tmp/line_seed.sql，不碰库
python -m tools.line_mock --reset --execute        # 清空整库 + 全量重灌（约 10 分钟）
python -m tools.line_mock --top-up --hours 6 --execute   # 只补最近 6 小时，模拟增量
python -m tools.verify_line_dataset                # 14 项业务体检
```

| 模块 | 职责 |
| --- | --- |
| `tools/line_model.py` | 冻结 dataclass + `conf/mock_line_config.json` 加载、班次日历、`DAY_ANCHOR_HOUR=8` |
| `tools/line_planner.py` | 排产仿真：工单 → 电池包 → 模组 → 电芯，过站顺序、停机、报废、返修 |
| `tools/line_rows.py` | 把计划铺成 92 张表的行，列名一律以数据字典为准 |
| `tools/line_mock.py` | 拼 SQL、分批送入容器、`--reset/--top-up/--verify` 编排 |
| `tools/reset_mssql_data.py` | 清库（白名单校验库名，`TRUNCATE` 失败退化成 `DELETE`） |
| `tools/verify_line_dataset.py` | 灌完后的业务体检，任何一项不达标返回码 1 |

生成的业务画像：

* 4 个工位 `C0200A`（上料合拼）/`C0700A`（涂胶焊接）/`C1100A`（装配拧紧）/
  `P0170A`（测试下线）—— 与 `docs/02_数据采集清单.md` 里「通用（4 工位统一）」
  的取值一致；一条包装线、3 个机型（`F51` 45% / `F64` 35% / `C64` 20%）混流；
* 时间窗默认回溯 **2 个月**，两班制排产（白班 08:00–20:00 / 夜班 20:00–次日 08:00，
  `DAY_ANCHOR_HOUR=8`）；每月 25 日盘点只开白班（`08:00–12:00 / 12:45–17:00 /
  17:45–20:00`，630 分钟 ≈ 52 包），当晚不排夜班；
* 单包约 2 小时走完全流程，工序时间单调、`CycleSeconds` 与 `DATEDIFF` 一致；
* 测试类表（容量/DCR/EOL/气密/绝缘/软刷）按 1%~15% 出 NG，`Pack_TestOCV` 没有结果列，
  判定只体现在 `OCVResultA/B` 的电压值上；
* 报废件不进后续工站，返修件会在 `ReworkStatus/ReworkId` 上留痕；
* 白班 08:00 起算，`break_minutes` 里有 12:00–12:45 / 17:00–17:45 / 23:30–00:00 /
  04:00–04:30 四段停歇——**撞上停歇时「最新下线」停在停歇开始前是正确行为**，
  `verify_line_dataset` 的「数据新鲜度」因此按 90 分钟判（停歇 45 + 重灌 10 + 余量）。
  要班中也让 `/live` 不 stale，灌完补一条增量（44 s）：

  ```bash
  python -m tools.line_mock --top-up --hours 2 --execute
  ```

### 灌完之后：质量页要的规格限（别漏这步）

重灌只做「业务数据」，**不会**碰 `conf/spec_limits.json`。如果那个账本是空的，
`/api/v1/quality/*` 会全部返回 0：规格 0 条、覆盖率 0%、能力看板空白、SPC 没判据——
页面不报错，只是没数。灌完数据补上：

```bash
python tools/seed_spec_limits.py            # 14 条关键特性 + 逐条算 Cpk 写快照
python tools/seed_spec_limits.py --dry-run  # 只看要写什么
```

它走 `PUT /api/v1/quality/specifications/{table}/{column}`（服务端自己写账本 +
追加 `conf/spec_limits_history.jsonl`，revision 逐条递增，所以**后端必须先起来**），
再对每条 `POST /api/v1/quality/capability`（`persist=true`）写能力快照。幂等，
可以反复跑。

限值不能拍脑袋——`line_planner` 给的扭矩是 `N(9.4, 0.35)`，账本写 `10~20 N·m`
就会得出「全部超差」的荒谬结论（这个坑历史上真踩过）。现在的口径是：

* 有工艺卡口径的用工艺卡（扭矩 6~11 N·m、焊接速度 95±10 mm/s、涂胶宽度 12±2 mm）；
* 没有的按实测 3σ 落限，让 Cpk 落在 1.0~1.8（和全线 97.9% 合格率自洽）；
* 只配**数值列**：`Pack_BlockIntoBoxData` 的 `BBlockForce/BBlockStroke/InBoxSpeed`
  在源库是 `varchar`，配了也不进 `numeric_columns` 覆盖率，脚本里有 `RETIRED` 负责清掉。

改完规格别忘了**重算能力**（旧快照用的是旧限值）：`seed_spec_limits.py` 每次都会
重算；只改了某一条时，`POST /api/v1/quality/capability` 单独补那一条即可。

### 四个必须知道的坑

1. **容器时钟是 UTC，宿主机是 CST**：`dashboard_service` 用 `GETDATE()` 取「现在」，
   `live_service` 用 `SELECT GETDATE()` 判 stale。生成侧一律以**库内时钟**为锚点
   （`db_now()` / `--as-of db`），否则数据会整体偏 8 小时、看板立刻判 stale。
2. **一批表有 `id` 列但没有主键**（`Print_*`、`Module_*`、`Factory_*`）：不显式赋值就是整表 0，
   `template_id` 这种关联也就接不上；`RowBuilder` 会按 `IdAllocator` 补号。
3. **`Print_LabelAsset.content` 是 `varbinary(max)`**：写字符串会报 `Msg 257`，
   生成侧给的是图片字节，`_literal()` 输出 `0x…`。
4. **`--top-up` 的删和插必须用同一个分片列**：一开始只按「声明的主键」删，
   27 张 pk-less 表就变成「一行没删、整窗重插」，行数从 140 万涨到 225 万。
   现在统一走 `line_mock.shard_column()`（有主键用主键，没有就用 `Id`/`id`），
   体检第 3 项也从「主键唯一」扩成「ID 唯一」，能直接抓出这种重复。

列名写错不会报错，只会被静默丢掉——所以 `build_rows()` 会统计「字典里没有的列」，
`--emit-sql` 时打印「列名检查：全部命中数据字典 ✅」；`tests/test_line_rows.py` 里
也有一条同名断言把它卡成红灯。

## Scope Notes

The generated DDL preserves documented SQL types, lengths, precision/scale, nullability, primary keys, identity flags, defaults, and table/column descriptions. The HTML does not define the complete foreign-key, index, trigger, or collation metadata, so those are not inferred. Mock values are synthetic and should not be treated as production-quality relational fixtures.

To verify a populated database, check for 92 user tables, 1,869 columns, 64 primary-key constraints, 1,961 descriptions, 2,395 rows, no empty tables, and no date/datetime values outside the selected 30-day UTC window. `DBCC CHECKDB` is also recommended after initial provisioning.