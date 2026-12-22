# -*- coding: utf-8 -*-
"""为 55 个 Agent 逐个生成 skill 目录（SKILL.md + skill.json + scripts + references + 示例数据）。"""

import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _rules_part1 import AGENTS_PART1
from _rules_part2 import AGENTS_PART2
from _rules_part3 import AGENTS_PART3

ROOT = r"D:\workbuddy_workplace\agent市场创建任务\skills"
TPL = r"D:\workbuddy_workplace\agent市场创建任务"

_RULES_ALL = AGENTS_PART1 + AGENTS_PART2 + AGENTS_PART3

# 从 Excel 抽取的原始明细表补全描述性字段（scene/capability/value/reuse/数据明细/来源/性质）
with open(os.path.join(TPL, "agents.json"), "r", encoding="utf-8") as _f:
    _XLS = {int(x["seq"]): x for x in json.load(_f)["agents"]}

ALL = []
for _a in _RULES_ALL:
    _x = _XLS.get(_a["seq"], {})
    _b = dict(_a)
    for _k in ("scene", "capability", "value", "reuse",
               "data_detail", "data_source", "data_nature"):
        _b[_k] = _x.get(_k, "")
    ALL.append(_b)

CAT_DESC = {
    "01-基础平台": "平台底座，全场景复用，已部署",
    "02-整车工艺": "整车厂标杆价值，工艺级护城河",
    "03-运营管理": "管理层日常高频使用，粘性最强",
    "04-项目管理": "合规刚需，Tier1/Tier2 付费意愿强",
    "05-座椅集群": "创始人 20 年根据地，焊接 Agent 复用",
    "06-电池集群": "市场最大增量 + 安全刚需",
    "07-底盘集群": "安全件合规刚需，Tier1 付费强",
    "08-压铸集群": "工艺 Know-how 变现最强",
    "09-座舱集群": "电子制造逻辑，进入 3C 跳板",
    "10-三电集群": "跟随新能源扩张",
    "11-长尾集群": "成熟后自然覆盖",
    "12-平台支撑": "覆盖 Tier2/3 下沉市场",
}


def skill_md(a, ds_env):
    """生成 SKILL.md —— 遵循 skill 规范：frontmatter + 触发条件 + 执行步骤 + 约束。"""
    m = a["metrics"]
    metric_rows = []
    for x in m:
        lim = []
        if x.get("lsl") is not None:
            lim.append("LSL=%s" % x["lsl"])
        if x.get("usl") is not None:
            lim.append("USL=%s" % x["usl"])
        if x.get("drift_window"):
            lim.append("漂移窗=%d" % x["drift_window"])
        metric_rows.append("| `%s` | %s | %s | %s | %.2f |" % (
            x["col"], x["label"], x.get("unit", "-"),
            " / ".join(lim) or "-", x.get("weight", 0.2)))

    cause_rows = []
    for i, rc in enumerate(a["root_causes"], 1):
        cond = rc["when"]
        cause_rows.append("| %d | %s | `%s %s %s` | %.2f |" % (
            i, rc["title"], cond["metric"], cond["op"], cond["value"],
            rc.get("confidence", 0.5)))

    refs = "\n".join("- %s" % r for r in a["refs"])
    acts = "\n".join("- **%s**：%s" % (k, " ".join(v)) for k, v in a["actions"].items())

    return """---
name: {slug}
description: >-
  {name}（{cat}，优先级 {priority}）。{cap0}
  当用户需要在汽车制造场景下做{scene0}相关的数据分析、异常诊断、根因定位与改善建议时使用；
  支持从 TDengine 时序数据库、MySQL 关系库或 CSV 文件读取数据。
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
agent_created: true
---

# {name}

## 一、这个 Agent 解决什么

| 项 | 内容 |
|---|---|
| 所属层级 | {cat} |
| 应用场景/工序 | {scene} |
| 核心能力 | {capability} |
| 关键价值 | {value} |
| 优先级 | {priority} |
| 复用性 | {reuse} |
| 数据性质 | {nature} |

**目标验收口径**：{acceptance}

## 二、什么时候用

出现以下任一情况时启用本 Agent：

1. 需要{scene0}的实时/离线数据分析；
2. 相关指标出现漂移、越限、趋势异常，需要定位根因；
3. 需要按工艺窗口判定工序是否受控，并给出可执行的改善动作；
4. 需要周期性输出该工序的诊断报告（班次/日/周）。

**不适用**：与{scene0}无关的通用数据分析；单纯的数据搬运与格式转换。

## 三、数据来源

本 Agent 支持三种数据源，通过 `scripts/datasource.py` 统一接入，**换数据源不改分析逻辑**：

| 数据源 | 说明 | 依赖 |
|---|---|---|
| TDengine | 时序库，走 REST SQL 接口（`/rest/sql`） | 仅标准库（urllib） |
| MySQL | 关系库，业务/检验/工单数据 | PyMySQL（未装则降级为 CSV） |
| CSV | 离线文件，兜底与单测基线 | 无 |

默认数据表：`{table}`

**本 Agent 声明的接入数据**：{data_detail}

**上游系统**：{data_source}

环境变量（或同目录 `datasource.json`）：

```
TDENGINE_URL=http://127.0.0.1:6041
TDENGINE_USER=root
TDENGINE_PASS=taosdata
TDENGINE_DB=factory

MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=
MYSQL_DB=mes

AGENT_DATASOURCE=csv
AGENT_CSV_ROOT=./data
```

## 四、执行步骤

1. **确认数据源**：读取 `datasource.json` 或环境变量，确定走 TDengine / MySQL / CSV。
   连接探测失败时，先跑 `python scripts/datasource.py` 自检。
2. **取数**：按 `rules.json` 里声明的 `metrics` 列名拉取数据；
   建议带时间窗（班次/日），单次样本量不低于漂移窗口的 3 倍。
3. **跑分析**：执行 `python scripts/run.py --table {table} --out out/`，
   引擎会依次完成 指标统计 → 阈值判定 → 根因分层 → 健康评分 → 报告渲染。
4. **读报告**：产出 `out/<agent>_<时间戳>.md` 与 `.json`。
   Markdown 面向人，JSON 面向下游 Agent / 看板。
5. **给动作**：按报告里的 `recommended_actions` 与 `root_causes[].action` 落地，
   高风险项必须走人工确认（参照决策验证 Agent 的门槛规则）。

## 五、指标与工艺窗口

| 列名 | 指标 | 单位 | 控制限 | 权重 |
|---|---|---|---|---|
{metric_rows}

> 控制限为行业通用工艺窗口，**现场实测后必须按 FMEA / 控制计划覆盖**，
> 不要直接把示例值当验收依据。

## 六、根因规则

| # | 根因 | 机器条件 | 置信度 |
|---|---|---|---|
{cause_rows}

规则的机器可执行定义在 `rules.json` 的 `root_causes` 字段，
可在不改代码的前提下增删规则、调整阈值。

## 七、健康分与分级

健康分 = 100 − Σ(命中信号权重 × 100)，下限 0，分四档：

| 分级 | 分数区间 | 处置基调 |
|---|---|---|
| 健康 | ≥ 90 | 按常规点检执行 |
| 关注 | 75 – 89 | 加密采样，观察一个班次 |
| 预警 | 60 – 74 | 输出改善清单，指定责任人与验证节点 |
| 严重 | < 60 | 停线排查 / 隔离批次 / 升级决策 |

各分级的建议动作在 `rules.json` 的 `actions` 字段。

{acts}

## 八、领域参考

{refs}

更完整的工艺背景、判据出处与常见误区见 `references/domain.md`。

## 九、目录结构

```
{slug}/
├── SKILL.md              # 本文件
├── skill.json            # 机器可读元数据（供平台编排/市场解析）
├── rules.json            # 指标控制限 + 根因规则 + 分级动作
├── datasource.json       # 数据源配置样例（csv/tdengine/mysql 三种）
├── scripts/
│   ├── datasource.py     # 三数据源适配层（纯标准库）
│   ├── run.py            # 分析引擎 + CLI 入口
│   └── gen_sample.py     # 生成示例 CSV，用于离线自测
├── references/
│   └── domain.md         # 领域知识：工艺窗口、判据、常见误区
└── data/
    └── {table}.csv       # 示例数据（可直接跑通）
```

## 十、快速开始

```bash
cd {slug}
python scripts/gen_sample.py                 # 生成示例 CSV
python scripts/run.py --table {table} --out out/
# 换 TDengine：
#   set AGENT_DATASOURCE=tdengine && set TDENGINE_URL=http://127.0.0.1:6041
# 换 MySQL：
#   set AGENT_DATASOURCE=mysql
python scripts/run.py --table {table} --out out/
```

## 十一、约束

- **不做数据源写入**：本 Agent 只读，写回由平台侧统一负责。
- **不擅自放宽判废线**：控制限变更必须走控制计划变更流程并留痕。
- **安全相关特性零容忍**：涉及安全件/内短路/析锂等特性时，
  命中即拦截，不允许"观察一个班次"。
- **报告必须留痕**：每次诊断报告落盘归档，作为合规证据链的一部分。
- **危险动作需人工确认**：停线、报废、召回复等动作只出建议，不自动执行。
""".format(
        slug=a["slug"], name=a["name"], cat=a["cat"], priority=a["priority"],
        scene=a["scene"], scene0=a["scene"].split("/")[0],
        capability=a["capability"], cap0=a["capability"].split("，")[0],
        value=a["value"], reuse=a["reuse"], nature=a["data_nature"],
        acceptance=a["acceptance"], table=a["table"],
        data_detail=a["data_detail"], data_source=a["data_source"],
        metric_rows="\n".join(metric_rows),
        cause_rows="\n".join(cause_rows),
        refs=refs, acts=acts,
    )


def domain_md(a):
    m_rows = "\n".join(
        "| `%s` | %s | %s | %s |" % (
            x["col"], x["label"], x.get("unit", "-"),
            " / ".join([s for s in [
                "LSL=%s" % x["lsl"] if x.get("lsl") is not None else "",
                "USL=%s" % x["usl"] if x.get("usl") is not None else ""] if s]) or "-")
        for x in a["metrics"])
    return """# {name} · 领域参考

## 1. 工艺背景

本 Agent 面向 **{scene}** 场景，核心能力是：{capability}。

{refs}

## 2. 关键指标与工艺窗口

| 列名 | 指标 | 单位 | 控制限 |
|---|---|---|---|
{m_rows}

> 上述控制限为行业通用参考值。落地时必须按现场 FMEA / 控制计划 / 客户特殊要求覆盖，
> 并在 `rules.json` 中同步更新。

## 3. 判据出处与口径

- **控制限来源**：工艺规范 + 控制计划 + 历史受控数据（建议取 ≥ 3 个月 P0.1/P99.9 分位）。
- **漂移判据**：前后窗口均值相对偏移。窗口长度按工序节拍定，一般取 20-30 个样本。
- **Cpk 判据**：`Cpk = min(USL-μ, μ-LSL) / (3σ)`；≥ 1.33 受控，1.0-1.33 关注，< 1.0 不可接受。
- **离群判据**：3σ 法，用于识别报警暴增、参数跳变等突发型异常。

## 4. 常见误区

1. **拿单点极值当趋势**：单点越限多为噪声，趋势判定至少需要漂移窗口 2 倍以上的样本。
2. **忽略换型基线**：换型/换批后必须重建基线，否则旧基线会把正常波动判成漂移。
3. **混用多台设备数据**：不同设备的工艺窗口不同，混算会互相稀释异常信号。
4. **只看均值不看方差**：均值受控但标准差扩大的过程同样不受控，Cpk 会先暴露问题。
5. **跳过人工确认直接执行**：涉及安全件、停线、报废的判定必须有人工确认环节。

## 5. 数据接入要点

- **TDengine**：表结构建议 `(ts TIMESTAMP, <测点列...> NOSIGNED)`，
  超级表按 `<线体>_<工位>_<设备>` 建 tag，便于按维度下钻。
- **MySQL**：业务/检验/工单类数据建议建视图把多表拉平，避免在 Agent 侧做复杂 JOIN。
- **CSV**：首行为表头，列名与 `rules.json` 的 `metrics[].col` 严格一致；
  时间列用 `YYYY-MM-DD HH:MM:SS`，便于做区间过滤。

## 6. 验收与留痕

- 验收口径：{acceptance}
- 每次诊断报告落盘归档（Markdown + JSON），作为合规证据链的一部分。
- 关键参数变更（控制限、阈值）必须记录变更人、时间与依据。
""".format(
        name=a["name"], scene=a["scene"], capability=a["capability"],
        refs="\n".join("- %s" % r for r in a["refs"]),
        m_rows=m_rows, acceptance=a["acceptance"])


def skill_json(a):
    return {
        "name": a["slug"],
        "displayName": a["name"],
        "version": "1.0.0",
        "category": a["cat"],
        "categoryDesc": CAT_DESC.get(a["cat"], ""),
        "priority": a["priority"],
        "sequence": a["seq"],
        "scene": a["scene"],
        "capability": a["capability"],
        "value": a["value"],
        "reuse": a["reuse"],
        "dataNature": a["data_nature"],
        "dataDetail": a["data_detail"],
        "upstreamSystems": a["data_source"],
        "defaultTable": a["table"],
        "dataSources": ["tdengine", "mysql", "csv"],
        "entrypoint": "scripts/run.py",
        "analyzer": "scripts/run.py",
        "connectivity": "scripts/datasource.py",
        "metrics": [
            {"col": m["col"], "label": m["label"], "unit": m.get("unit", ""),
             "lsl": m.get("lsl"), "usl": m.get("usl"),
             "weight": m.get("weight", 0.2),
             "driftWindow": m.get("drift_window"),
             "driftTol": m.get("drift_tol")}
            for m in a["metrics"]
        ],
        "rootCauseCount": len(a["root_causes"]),
        "acceptance": a["acceptance"],
        "language": "zh-CN",
        "agentCreated": True,
    }


def datasource_json():
    return {
        "type": "csv",
        "root": "./data",
        "_alternatives": {
            "tdengine": {
                "type": "tdengine",
                "url": "http://127.0.0.1:6041",
                "user": "root",
                "password": "taosdata",
                "db": "factory"
            },
            "mysql": {
                "type": "mysql",
                "host": "127.0.0.1",
                "port": 3306,
                "user": "root",
                "password": "",
                "db": "mes"
            }
        }
    }


HEADER = '''# -*- coding: utf-8 -*-
"""由 gen_sample.py 生成，仅用于离线自测。可安全删除。"""
'''


def gen_sample_py(a):
    """生成示例数据脚本：按 rules.json 的列与限值造受控数据 + 注入一处异常。"""
    return HEADER + '''
import csv
import json
import os
import random
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)

with open(os.path.join(SKILL_DIR, "rules.json"), "r", encoding="utf-8") as f:
    RULES = json.load(f)

TABLE = RULES["table"]
N = 120
random.seed(20261003)

cols = ["ts"] + [m["col"] for m in RULES["metrics"]]
rows = []
base = dt.datetime.now() - dt.timedelta(minutes=N)

for i in range(N):
    rec = {"ts": (base + dt.timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")}
    for m in RULES["metrics"]:
        lo, hi = m.get("lsl"), m.get("usl")
        if lo is None and hi is None:
            val = random.uniform(50, 100)
        elif lo is None:
            val = random.uniform(hi * 0.7, hi * 0.95)
        elif hi is None:
            val = random.uniform(lo * 1.05, lo * 1.3)
        else:
            val = random.uniform(lo + (hi - lo) * 0.35, lo + (hi - lo) * 0.65)
        rec[m["col"]] = round(val, 3)
    rows.append(rec)

# 在尾部注入一处漂移/越限，让根因规则能够命中
inj = RULES["metrics"][0]
for i in range(N - 12, N):
    v = rows[i][inj["col"]]
    rows[i][inj["col"]] = round(v * 1.18, 3)

out_dir = os.path.join(SKILL_DIR, "data")
os.makedirs(out_dir, exist_ok=True)
out = os.path.join(out_dir, TABLE + ".csv")
with open(out, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols)
    w.writeheader()
    w.writerows(rows)

print("已生成示例数据：%s（%d 行，%d 列）" % (out, len(rows), len(cols)))
'''


def rules_json(a):
    return {
        "agent": a["name"],
        "slug": a["slug"],
        "category": a["cat"],
        "priority": a["priority"],
        "table": a["table"],
        "metrics": a["metrics"],
        "root_causes": a["root_causes"],
        "actions": a["actions"],
        "acceptance": a["acceptance"],
    }


def build():
    if os.path.exists(ROOT):
        shutil.rmtree(ROOT)
    os.makedirs(ROOT, exist_ok=True)
    ds_src = os.path.join(TPL, "_datasource_template.py")
    eng_src = os.path.join(TPL, "_engine_template.py")

    made = []
    for a in ALL:
        d = os.path.join(ROOT, a["cat"], a["slug"])
        os.makedirs(os.path.join(d, "scripts"), exist_ok=True)
        os.makedirs(os.path.join(d, "references"), exist_ok=True)
        os.makedirs(os.path.join(d, "data"), exist_ok=True)

        def w(rel, text, enc="utf-8"):
            p = os.path.join(d, rel)
            with open(p, "w", encoding=enc) as f:
                f.write(text)

        w("SKILL.md", skill_md(a, None))
        w("skill.json", json.dumps(skill_json(a), ensure_ascii=False, indent=2))
        w("rules.json", json.dumps(rules_json(a), ensure_ascii=False, indent=2))
        w("datasource.json", json.dumps(datasource_json(), ensure_ascii=False, indent=2))
        w("references/domain.md", domain_md(a))
        shutil.copyfile(ds_src, os.path.join(d, "scripts", "datasource.py"))
        shutil.copyfile(eng_src, os.path.join(d, "scripts", "run.py"))
        w("scripts/gen_sample.py", gen_sample_py(a))
        made.append(d)

    # 类别 README
    for cat in sorted(CAT_DESC):
        items = [a for a in ALL if a["cat"] == cat]
        if not items:
            continue
        lines = ["# %s" % cat, "",
                 "> %s" % CAT_DESC[cat], "",
                 "| 序号 | Agent | 优先级 | 场景 | 数据表 |",
                 "|---|---|---|---|---|"]
        for a in items:
            lines.append("| %d | %s | %s | %s | `%s` |" % (
                a["seq"], a["name"], a["priority"], a["scene"], a["table"]))
        lines += ["", "## 快速开始", "",
                  "```bash",
                  "cd <agent>/",
                  "python scripts/gen_sample.py",
                  "python scripts/run.py --table <table> --out out/",
                  "```"]
        with open(os.path.join(ROOT, cat, "README.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    return made


if __name__ == "__main__":
    made = build()
    print("已生成 %d 个 skill" % len(made))
    for d in made[:3]:
        print("  ", d)
