# 截图流水线说明

> 教程里的 **76 张截图全部由本目录的脚本自动生成**，没有一张是手工 P 的。
> 一句话原理：**一章一个 Python 文件 → Playwright 真开浏览器真点 → 注入红框 → 截图落盘**。
> 好处：界面改一次，重跑一遍截图就跟上了，不用担心图文不一致。

---

## 一、它由什么组成

| 文件 | 作用 |
|---|---|
| `runner.py` | 入口。发现章节、开浏览器、跑 spec、汇总成败 |
| `common.py` | `Capture` 类：导航、点击、填表、标注、截图、自检 |
| `specs/ch01.py` … `ch21.py` | 每章一个脚本，写「点哪里、截哪张」 |
| `verify_images.py` | 事后抽查：尺寸、体积、红框像素占比 |
| `probe.py` | 探针：打印某页面的按钮/字段/表头原文，**写脚本前先用它** |
| `_peek.py` | 打开抽屉/弹窗，打印里面的字段和按钮 |

---

## 二、前置：先起两个服务

截图脚本**不会**帮你起服务。两个终端，一个都别少。

### 终端 1：教学后端（`:8031` → `tutorial.db`）

```bash
cd /root/blacklake_project/backend
APP_DATABASE_URL="sqlite+aiosqlite:////root/blacklake_project/backend/tutorial.db" \
APP_RATE_LIMIT_USER=100000 APP_RATE_LIMIT_TENANT=1000000 \
APP_RATE_LIMIT_LOGIN=1000 APP_RATE_LIMIT_EXPORT=1000 \
APP_DB_ECHO=false \
python -m uvicorn app.main:app --host 0.0.0.0 --port 8031
```

> ⚠️ **限流参数必须带上**。截图时会短时间发几十个请求，用默认限流会撞 HTTP 429，
> 页面变成 `共 0 条`，截图全废 —— 而且报错看不出来，非常费时间。

健康检查：`curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8031/api/health`
返回 `401` 就算活着（接口要鉴权，401 是正常的）。

### 终端 2：教学前端（`:5200`，租户 F002）

```bash
cd /root/blacklake_project/web
VITE_DEMO_TENANT=F002 \
VITE_DEMO_FACTORY_NAME=教学工厂 \
VITE_DEV_API_TARGET=http://127.0.0.1:8031 \
node node_modules/vite/bin/vite.js --config vite.tutorial.config.ts
```

> 📌 **说明**：`vite.tutorial.config.ts` 用了独立的 `cacheDir`（`.vite-tutorial`），
> 才能和主开发实例（`:5199`）同时存在而互不干扰。

---

## 三、怎么跑

```bash
cd /root/blacklake_project

python tutorial/capture/runner.py --list          # 看有哪些章
python tutorial/capture/runner.py --all           # 全量重截（约 10~15 分钟）
python tutorial/capture/runner.py --only ch07     # 只重截第 7 章
python tutorial/capture/runner.py --only ch18 ch19
python tutorial/capture/runner.py --all --reseed  # 先把教学库重铺再截（图最稳定）
python tutorial/capture/runner.py --only ch21 --headed   # 带界面，调试用
```

| 参数 | 作用 |
|---|---|
| `--list` | 只列章号和标题，不截图 |
| `--only CH…` | 只跑指定章 |
| `--all` | 跑全部 |
| `--reseed` | 截图前执行 `python -m tools.seed_tutorial_tenant --in-place` |
| `--headed` | 显示浏览器窗口（看它到底点了什么） |
| `--keep-images` | 不清空旧图（默认清空该章目录，防旧图冒充新图） |
| `--no-check` | 跳过开跑前的后端/前端健康检查 |

环境变量（一般不用改）：

| 变量 | 默认值 |
|---|---|
| `TUTORIAL_BASE_URL` | `http://127.0.0.1:5200` |
| `TUTORIAL_API_URL` | `http://127.0.0.1:8031` |

---

## 四、产物与命名

```
tutorial/images/
  ch01/01_登录后第一眼.png
  ch01/02_……
  ch07/03_新建工单表单.png
  apx_a/01_……
```

规则：

- 目录 = `CHAPTER` 值（`chNN` / `apx_x`）；
- 文件名 = `NN_<截图名>.png`，`NN` 是该章内自增序号，自动加；
- 截图名里的 `/` 会被替换成 `_`（否则会被当路径）；
- 统一 **1440×900**、`deviceScaleFactor=1`、`zh-CN`、`Asia/Shanghai`；
- 每张图落盘后立即校验：PNG 头合法、体积 ≥ 5 KB，否则**直接抛错**。

> ⚠️ **设计原则**：**失败即抛错，绝不产出旧图**。教程里错一张图，比缺一张图危害大得多。
> 所以 `runner.py` 任何一步失败都会让整章失败并以非 0 退出。

---

## 五、新增一章（写 spec）

### 5.1 骨架

```python
"""第 22 章 标题（涉及页面：XX-01）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch22"        # 目录名
TITLE = "标题"           # 打印用
ROLE = "admin"          # 起始角色：admin/planner/worker/keeper/qc/finance

def run(ctx: Capture) -> None:
    ctx.goto("/wo/WO-01")
    ctx.shot(
        "工单列表与状态页签",
        highlight=["待生产", "新建工单"],     # 要圈的元素（给界面原文或 CSS）
        labels=["先看状态", "建单入口"],      # 徽标文字，缺省 ①②③
    )
```

### 5.2 常用方法

| 调用 | 作用 |
|---|---|
| `ctx.goto('/wo/WO-01')` | 打开页面并等待 |
| `ctx.as_role('worker')` | 切换登录角色（重新登录，带缓存清理） |
| `ctx.click('新建工单')` | 点按钮（给界面原文或选择器） |
| `ctx.fill('计划数量', '500')` | 按字段标签填值 |
| `ctx.select('产品', 'P001 金属外壳（T2.0×200）')` | 按字段标签选下拉 |
| `ctx.wait_text('新建生产工单')` | 等文字出现，超时抛错 |
| `ctx.js('() => document.title')` | 执行 JS（**必须是函数表达式字符串**） |
| `ctx.shot('名字', highlight=…, labels=…)` | 标注 + 截图 |
| `ctx.shot('长列表', full_page=True)` | 整页长图 |

`shot()` 的可选参数：`highlight`（单个/多个）、`labels`、`full_page`、`badge=False`（不画序号徽标）。

### 5.3 三个必须知道的坑

**① `locator()` 里一个「词」会被当成可见文字，不是 CSS 选择器。**

```python
ctx.shot('任务列表', highlight='thead')     # ❌ 报「找不到可见文字：thead」
ctx.shot('任务列表', highlight='table:has(thead)')   # ✅ 明确给 CSS
```

判断规则：字符串里出现空格、`#`、`.`、`>`、`:`、`[` 之类的选择器特征才按 CSS 解析，
否则按界面文案匹配。**宁可写清楚 CSS，也别赌。**

**② 抽屉/弹窗的关闭按钮文字是 `×`，不是「关闭」。**

```python
ctx.click('关闭抽屉')                       # ❌ 找不到
ctx.click('button[aria-label="关闭抽屉"]')   # ✅
```

**③ 不要用带 `?` 或 `#` 的 URL 传状态。**
端口转发会把 `#` 后面的内容百分号编码，路由直接失效。需要改地址就用 `ctx.js` 设
`window.location.hash`。

### 5.4 写之前先探针

**不要凭记忆写选择器。** 先跑探针拿界面原文：

```bash
python tutorial/capture/probe.py /inv/INV-02 --role keeper   # 按钮、字段、表头、首行
python tutorial/capture/_peek.py /inv/INV-02 新建入库单        # 抽屉/弹窗里的字段
```

输出的按钮名、字段名、表头就是产品此刻渲染的**原文**，直接抄进 spec，截图和正文就都对得上。

---

## 六、校验截图

```bash
python tutorial/capture/verify_images.py
```

它做三件事：

1. 读 PNG 头确认尺寸是 **1440×900**；
2. 体积 **> 5 KB**（太小说明是白屏/纯色）；
3. 抽样统计**红色标注像素占比 > 0.05%**（说明红框真的画上去了）。

全绿输出：`共 76 张，异常 0 张`。

> 📌 **为什么不用「看图」验收**：自动化环境里没法逐张用眼睛看。用像素统计 + DOM 探针
> 双重校验，能在没有视觉反馈的情况下拿到可靠的证据。

---

## 七、常见失败

| 报错 | 原因 | 怎么办 |
|---|---|---|
| `找不到可见文字：xxx` | 界面文案变了，或把 CSS 当成文字传了 | 用 `probe.py` 拿原文；或写成 CSS |
| `选择器没匹配到元素` | 页面结构改了 | 同上，重新探针 |
| `图片太小…疑似白屏` | 页面没渲染（限流 429 / 接口连不上） | 检查两个服务；确认限流参数开着 |
| 整章失败但单步手动能过 | 上一步的动作还没落定 | 给 `click(..., settle=1200)` 加点等待 |
| 图里出现 `dev-mock` 面板 | 开发态面板没隐藏 | 已由 `HIDE_CSS` 处理，若仍出现说明类名变了 |

---

## 八、红线

1. **只能碰 `tutorial.db`（F002）**。`:8030` / `dev.db` / F001 是团队共用演示库，禁止写入。
2. `--reseed` 只作用于教学库，**不要**对 `dev.db` 执行任何 seed 脚本。
3. 不要为了让截图好看去 P 图、改选中态、造不存在的数据 —— 教程必须反映真实界面。
4. 不要删 `images/` 下已交付的图；重截用 `--only`，脚本会自己清空对应章目录。

---

## 九、和正文的关系

| 谁 | 负责什么 |
|---|---|
| `specs/chNN.py` | 图**怎么来**（点哪里、圈什么） |
| `chapters/NN_xxx.md` | 图**说明什么**（三段式：做什么 / 点哪里 / 看到什么） |
| `check.py` | 两者是否对得上（图缺没缺、链接死没死、结构全不全） |

界面改了 → 改 spec → 重截 → 对照更新正文 → `check.py` 过一遍 → 交付。
