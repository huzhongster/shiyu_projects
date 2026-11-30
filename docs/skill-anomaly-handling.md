# 技能异常处置规范

> 适用：`skills/` 下全部 26 个 `fmg-mes-*` 技能。
> 目的：任何技能在发现数据异常时，都能给出**可执行**的处置结论，而不是只丢一份问题清单。

## 为什么需要它

技能的执行结果里「发现问题」很容易，「发现之后怎么办」才是现场要的答案。同一份口径必须
同时存在于两处，缺一不可：

| 位置 | 谁在读 | 形态 |
|---|---|---|
| `skills/<name>/scripts/<entry>.py triage` | 智能体（`run_mes_skill`） | 结构化 Markdown，可 `--issue` 过滤 |
| `skills/<name>/SKILL.md` 的 `## 异常处置` | 人（评审 / 交接班） | 同一份表格的文档版 |

`tests/test_skills_scripts.py` 会强制两边一致：脚本里的每个异常名都必须出现在 SKILL.md 里。

## 三级严重度（全项目统一）

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

只有这三档，不允许自造第四档。定不了级时按**高一级**处理。

## 每条异常的 6 个字段

```python
INCIDENTS = [
    ("异常",     # 现象短名，现场能一口叫出来的词
     "判定依据",  # 哪张表哪个字段 / 跑哪个子命令能看出来（要能复现）
     "严重度",    # 阻断 / 重要 / 提示
     "处置",      # 1) 2) 3) 可执行动作，含止损与根因两步
     "责任角色",  # 谁主责（不是"相关部门"）
     "时限"),     # 立即 / 24 小时内 / 记入周报
]
```

写不好的典型：`("数据异常", "看数据", "重要", "排查", "IT", "尽快")` —— 六个字段全部不可执行。

## 脚本里怎么用

```python
import skillkit as K

SKILL = "fmg-mes-xxx"
INCIDENTS = [...]

def main(argv=None):
    ...
    K.add_triage(sub, INCIDENTS, skill=SKILL)   # 注册 triage [--issue 关键词]
    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(SKILL, "...", [...])          # triage 行由 overview() 自动补
        return 0
    return args.func(args)
```

* `triage` **永远 exit 0**：查不到匹配条目时列出全部并提示可用关键词，不算失败
  （`run_skill` 里 exit≠0 会被判 `skill_failed`）。
* `skillkit.overview()` 会自动在子命令表末尾补上 `triage` 一行，脚本不用重复声明。
* 判定口径只要写进 `INCIDENTS`，`K.triage()` 会渲染出「三级判定 → 本技能异常清单 →
  处置原则 → 脚本失败怎么办」四段。

## 技术异常（脚本跑不动）

统一写在 `## 脚本失败怎么办`，26 份内容完全相同，源数据是 `skillkit.FAILURE_GUIDE`：

| 现象 | 退出码 | 判定 | 处置 |
|---|---|---|---|
| `无法连接数据库：pyodbc/pymssql 均不可用` | — | 环境缺驱动（**不是数据问题**） | `pip install -r requirements.txt`；再用 `curl '/health?deep=1'` 确认 `db.probe.ok=true` 后重跑，缺驱动时不要下任何数据结论 |
| 结果里出现 `MOCK-CODE-*` / 数值整齐等差 | 0 | 连到了 mock 库（`tools/sqlserver_mirror.py` 合成的假数据） | 只能验证链路与口径，**禁止**当过程能力/结论汇报；换真实 MES 数据源或导出真 CSV 重跑 |
| `错误：…未找到列` | 2 | CSV 列名不符 | 按提示里的真实列名重传 `--col` |
| 文件不存在 / 编码错误 | 2 | 路径或 GBK 编码 | 另存为 CSV UTF-8 |
| 字典中不存在表 X | 2 | 表名错或用弃用表 | `mes.py search 关键词` |
| 输出 0 行 | 0 | 时间窗内无数据 | 放宽窗口再验证链路 |
| 输出全 0 / 全 `-` | 0 | 该列没采集 | 按「数据缺失」处置，**不是 0 值** |
| 技能执行超时 | timeout | 样本过大 | `sql` + `TOP 1000` 抽样 |
| 技能以 1 退出 + Traceback | 1 | 脚本 bug | 留 stderr、用 `sql` 手工执行、报 IT |

## 新增 / 修改技能时

1. 在脚本里写 `INCIDENTS`（≥ 3 条，字段齐全，严重度只用三档）。
2. 在 SKILL.md 的 `## 环境与铁律` **之前**加 `## 异常处置（遇见数据异常怎么办）`，
   内容与脚本一致（可参考任一份现有 SKILL.md）。
3. 跑这三个检查：

```bash
python skills/_shared/check_skills.py --strict   # 契约 + 表名 + 缺章节
python skills/_shared/selftest.py                # 26 个技能冒烟 + triage
python -m pytest tests/test_skills_scripts.py -q # 文档/代码一致性
```
