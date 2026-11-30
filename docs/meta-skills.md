# 元技能（Meta-Skills）：现有技能覆盖不了时的兜底链路

> 一句话：**领域技能是「已经固化的口径」，元技能是「没有现成口径时，把口径现做出来的工具链」。**
> 两层都只读，任何一层坏掉都只能报「工具问题」，不许报成「没有数据」。

---

## 1. 为什么需要这一层

在引入元技能之前，遇到下面这类问题只有一个结局 —— 模型凭记忆编 SQL：

| 现象 | 根因 |
|---|---|
| 新表 / 新字段没人写过技能 | `skills/` 是白名单，没覆盖就问不出来 |
| 「按班组统计压装力」这种本地化问法 | 词表里没有对应关键词，检索不到 |
| 编出来的 SQL 列名是错的，报错后改口说「没有数据」 | 没有字典校验，也没有把「工具问题」和「数据结论」分开 |
| 每次都要人手写 pandas 分析 | 没有「按 CSV 元信息生成分析代码」的能力 |

元技能把这条链路拆成 **4 个可独立验证的小工具 + 1 个共享内核**：

```
                 ┌──────────────────────────────┐
   问句 ────────► │ ① fmg-mes-sql-forge          │  问句 → 表/列 → 只读 SQL
                 │    （字典校验，禁编列名）      │
                 └──────────────┬───────────────┘
                                ▼
                 ┌──────────────────────────────┐
                 │ ② fmg-mes-db-read            │  执行 / 抽样 / 逐列画像
                 │    （只读守卫 + 降级）         │
                 └──────────────┬───────────────┘
                                ▼
                 ┌──────────────────────────────┐
                 │ ③ fmg-mes-csv-export         │  CSV + .meta.json + manifest
                 │    （UTF-8 BOM，可校验）       │
                 └──────────────┬───────────────┘
                                ▼
                 ┌──────────────────────────────┐
                 │ ④ fmg-mes-analysis-codegen   │  按列元信息生成并执行分析脚本
                 │    （只依赖标准库，可读可改）   │
                 └──────────────────────────────┘

   共享内核：skills/_shared/dbkit.py（连接 / 守卫 / 字典 / 落盘 / 降级措辞）
```

四个技能都**不互相 import 脚本**，只通过「文件 + 元信息」交接：上游产出 CSV 和
`.meta.json`，下游读它们。这样任何一段都可以单独跑、单独测、单独替换。

---

## 2. 工具入口：什么时候用哪个

| 场景 | 调用 |
|---|---|
| 不确定有没有现成技能/子代理覆盖 | `find_capability(need="...")` |
| 已确认某元技能适用，想手动分步跑 | `run_meta_skill(skill="fmg-mes-sql-forge", argv=["catalog"])` |
| 一次性要「表 → CSV → 分析结论」 | `run_meta_pipeline(question="...", group="ProgramCode")` |
| 问题落在已知领域（涂胶、拧紧、OEE…） | **不要用元技能**，直接用领域技能 / 领域子代理 |

### 判定顺序（子代理与主代理都必须遵守）

```
问题进来
  │
  ├─ 命中已知领域技能？ ──是──► run_mes_skill（领域口径优先，元技能只做补充）
  │
  ├─ 命中已知领域子代理？ ─是──► 派子代理
  │
  └─ 都不命中 ──► find_capability 复核
                    │
                    ├─ 有高分候选 ──► 先按候选口径走
                    └─ 覆盖不足 ────► run_meta_pipeline / 派 mes-general-analyst
```

`find_capability` 的分数只说明「词面像」，最高分 < 6 时会**显式打印
「判定：覆盖不足」**，并给出 `run_meta_pipeline` 的具体调用串 —— 目的就是不给
模型「硬套一个沾边技能」的机会。

---

## 3. 四条硬约束

1. **只读**：只允许单条 `SELECT` / `WITH`；`INSERT/UPDATE/DELETE/MERGE/EXEC/DDL`
   一律拒绝。守卫有两份实现（`skills/_shared/dbkit.guard` 与
   `subagents/core/sql_guard.validate_sql`），`tests/test_meta_skills.py` 用同一批
   样本做**一致性断言**，防止两个入口判定不同。
2. **先字典后 SQL**：表名、列名只能来自 `skills/fmg-mes-dict/assets/data_dict.json`
   （153 表 / 2862 列）。未知表直接拒绝，未知列直接报错并列出真实列名。
3. **限值不许猜**：`--lsl / --usl` 必须由调用方给出（工艺卡/图纸）。没给就没有
   Cpk，绝不套用「别处的限值」。
4. **落盘位置固定**：生成的 CSV 只能落在 `data/exports/<stamp>-<tag>/`，生成的
   分析脚本只能落在 `log/output/codegen-<stamp>/analyze.py`。两者都在
   `core/paths.py::DOWNLOAD_ROOTS` 内（可经 `/download` 下发），且都被
   `.gitignore` 排除。

---

## 4. 降级：工具问题 ≠ 数据问题

所有失败路径统一走 `dbkit.degraded()` 的措辞：

```
## 数据库不可用（工具问题，不是数据问题）
- 原因：缺少 pymssql 驱动
- 处置：pip install -r requirements.txt，或确认 `curl '/health?deep=1'` 里
        `db.probe.ok=true` 后重跑
- 注意：在驱动/连接恢复前，不得据此下任何数据结论。
```

规则：**驱动缺失、连接失败、路径错误、脚本异常退出，一律 exit 0 但明确标注
「工具问题」**；只有真的查到 0 行才可以写「无数据」，且必须带上时间窗与过滤条件。

快速判环境：

```bash
curl -s 'http://127.0.0.1:8021/health?deep=1' | python -m json.tool
```

---

## 5. 常用命令速查

```bash
# ① SQL 锻造
python skills/fmg-mes-sql-forge/scripts/sql_forge.py catalog
python skills/fmg-mes-sql-forge/scripts/sql_forge.py from-question "涂胶胶宽分布偏大"
python skills/fmg-mes-sql-forge/scripts/sql_forge.py metric histogram \
    --table Pack_GlueData --col GlueWidth --from 2026-10-01 --to 2026-11-24
python skills/fmg-mes-sql-forge/scripts/sql_forge.py lint --sql "SELECT ..."

# ② 只读取数
python skills/fmg-mes-db-read/scripts/db_read.py probe
python skills/fmg-mes-db-read/scripts/db_read.py sample --table Pack_GlueData --n 20
python skills/fmg-mes-db-read/scripts/db_read.py profile --table Pack_GlueData --col GlueWidth

# ③ 落 CSV
python skills/fmg-mes-csv-export/scripts/csv_export.py export \
    --table Pack_GlueData --where "GlueWidth IS NOT NULL" --max-rows 800 --tag glue-cpk
python skills/fmg-mes-csv-export/scripts/csv_export.py verify \
    --csv data/exports/20261124-141522-glue-cpk/Pack_GlueData.csv
python skills/fmg-mes-csv-export/scripts/csv_export.py list

# ④ 生成并执行分析
python skills/fmg-mes-analysis-codegen/scripts/codegen.py plan \
    --csv data/exports/20261124-141522-glue-cpk/Pack_GlueData.csv
python skills/fmg-mes-analysis-codegen/scripts/codegen.py run \
    --csv data/exports/20261124-141522-glue-cpk/Pack_GlueData.csv \
    --metric all --group ProgramCode --col GlueWidth --lsl 3.8 --usl 4.2
```

每个脚本都支持 `triage` 子命令，输出「数据异常怎么处置」的三档清单
（阻断 / 重要 / 提示 + 责任人 + 时限）。

---

## 6. 列类型判定规则（决定「这一列能不能算均值」）

`codegen` 不看列名凭感觉，按 **字典声明类型 + 实测数据** 判定：

| 判定 | 条件 | 处理 |
|---|---|---|
| `numeric` | 值 95% 以上可转数字 | 进描述统计 / 直方图 / Cpk |
| `categorical` | 整型且 distinct ≤ 30（如 `ProgramCode`） | 当分组编码，不当量值 |
| `id` | 列名末段是 `Id` / `No` / `Barcode` / `Serial`… 且近乎唯一 | 剔除，算均值无意义 |
| `datetime` | 字典类型是 date/datetime 或值可解析为时间 | 只用于时间窗与趋势 |
| 剔除 | 全空列 / 常量列 | 显式列出剔除清单 |

> 陷阱：`GlueWidth` 里有 `id` 三个字母，朴素子串判断会把它误判成标识列。
> 所以判定按 **驼峰分词后的整词**（`Glue`+`Width`）做，不是 `in` 判断。

---

## 7. 自检与回归

```bash
python skills/_shared/check_skills.py --strict   # 32 个技能（30 可执行 + 2 纯指引），0 错误
python skills/_shared/selftest.py                # 每个可执行技能真跑一次
python -m subagents.cli validate                 # 37 个子代理，0 问题
python -m pytest tests/test_meta_skills.py subagents/tests/test_meta_tools.py -q
```

回归要覆盖的四个契约：

1. 两套只读守卫对同一批 SQL 判定一致；
2. CSV + `.meta.json` 可往返校验（行数、sha256、UTF-8 BOM）；
3. 落盘白名单拒绝穿越（`--out ../../evil.csv` 必须失败）；
4. 降级措辞含「工具问题，不是数据问题」且带可执行 SQL。

---

## 8. 加第 5 个元技能时怎么接

1. 在 `skills/` 下建目录：`SKILL.md`（frontmatter 必须有 `name` / `description`
   ≥40 字 / `entry` / `agent_created: true`）+ `scripts/xxx.py`；
2. 脚本只 import 标准库 + `skills/_shared/dbkit.py`（禁止 `pymssql/pandas` 直连）；
3. 输出统一用 `dbkit.markdown()` / `dbkit.sql_fence()` / `dbkit.degraded()`；
4. 在 `subagents/tools/meta_tools.py` 的 `META_SKILLS` 里登记；
5. 在 `skills/_shared/selftest.py` 的 `SMOKE_CASES` 补一条**离线可跑**的子命令；
6. 跑 `check_skills.py --strict` 与 `subagents.cli validate`，再补一条测试。

未登记进 `META_SKILLS` 的技能，子代理调用时会被白名单直接拒绝 —— 这是刻意的：
领域口径归主代理，元技能只负责「把口径做出来」。
