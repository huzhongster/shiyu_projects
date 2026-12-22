# PMS-APQP 项目管理工作台

从静态原型 `20261003 项目管理工作台 (2).html` 与
`20261003 PMS-APQP对照任务清单-含状态管理.xlsx`（5 张工作表，权威数据源）
重建而来的**前后端一体全栈应用**。

- 后端：Python 3.13 + FastAPI + SQLAlchemy 2.0 + SQLite
- 前端：Vite 6 + React 18 + TypeScript + React Router 6
- 实时：SSE（Server-Sent Events）多端同步
- 认证：JWT 双令牌（短期 access + 服务端存储可吊销 refresh）

---

## 一、快速开始

### 1. 后端

```bash
cd backend
python -m venv ../.venv
../.venv/Scripts/python.exe -m pip install -r requirements.txt

# 生成开发环境配置（含随机 SECRET_KEY）
cp .env.example .env

# 导入 Excel 权威数据（幂等；加 --reset 先清空）
../.venv/Scripts/python.exe -m app.seed --reset

# 启动（默认端口 8710）
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8710
```

### 2. 前端（开发模式）

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173，/api 自动代理到 8710
```

### 3. 前端（生产构建，由后端托管）

```bash
cd frontend
npm run build        # 产出 dist/
```

后端启动时若检测到 `frontend/dist` 存在，会自动挂载：
`/` → SPA 首页，`/assets/*` → 静态资源，其余路径回落到 `index.html`
（支持 React Router 深链接直达）。

---

## 二、演示账号

| 账号 | 角色 | 口令 |
| --- | --- | --- |
| `fan.shuling` | PM 项目经理（范舒玲） | `Faurecia@2026` |
| `zhang.hao` | PSL 项目系统负责人 | `Faurecia@2026` |
| `li.wenbo` | PDL 产品设计负责人 | `Faurecia@2026` |
| `wang.jianguo` | PML 制造负责人 | `Faurecia@2026` |
| `chen.xiaofeng` | PPL 采购负责人 | `Faurecia@2026` |
| `zhao.yaqin` | PQL 质量负责人 | `Faurecia@2026` |
| `feng.dezhu` | PMC 评审委员 | `Faurecia@2026` |
| `admin` | ADMIN 系统管理员 | `Admin@2026` |

> 首次部署后请立即修改默认口令。

---

## 三、数据模型（SQLite）

种子数据来自 Excel，导入结果：

| 实体 | 数量 | 说明 |
| --- | --- | --- |
| `pms_phases` | 5 | Phase 1 / 2A / 2B / 3 / 4，映射 APQP 阶段与门评审 |
| `roles` | 6 | PM / PSL / PDL / PML / PPL / PQL |
| `team_members` | 16 | 含扩展团队、PMC 委员会、客户方代表 |
| `tasks` | 46 | PMS 任务清单主体 |
| `task_schedules` | 46 | 周次窗口与计划起止日期 |
| `deliverables` | 31 | 项目轨道 + 投产轨道交付物 |
| `gate_reviews` | 4 | GR2A / GR2B / GR3 / GR4 |
| `gate_decisions` | 6 | 评审委员会决策票 |
| `gate_actions` | 8 | 门评审行动项 / 遗留问题 |
| `meetings` | 15 | 项目 + 投产双轨会议 |
| `launch_tasks` | 28 | SOP 投产任务（W1–W36） |
| `users` | 8 | 可登录账号 |

其余支撑表：`refresh_tokens`、`commercial_milestones`、`project_phase_progress`、
`milestone_trackers`、`alert_items`、`invitations`、`task_history`、`evidences`、`audit_logs`。

### 状态推导规则（核心业务约束）

任务状态**不允许直接写入**，由两个业务字段推导：

```python
if evidence_uploaded and approved:  return "绿"
if evidence_uploaded:               return "黄"
if deviation:                       return "黄"
return "红"
```

`PATCH /tasks/{id}` 的字段白名单**不含 `status`**，直写会被拒。
「无证据却标记批复」返回 409 CONFLICT。

### 关键节点告警（每日自动扫描）

以项目**关键节点日期**为唯一依据，由 `app/services/alert_rules.py`（纯函数规则引擎，不碰
数据库、不读时钟，`today` 由调用方注入）+ `app/services/alert_service.py`（扫描编排、落库、
生命周期）实现，由 `app/realtime/broker.py` 旁的 `asyncio` 定时任务每日触发（**不引入
APScheduler 等第三方依赖**）。服务启动时先执行一次首扫，因此打开 `/alerts` 即可看到结果。

告警级别只用 `高 / 中 / 低`（历史数据里的「红 / 黄」已由启动迁移统一改写），并同时保留
`level` 与 `severity` 两个字段以兼容旧前端。列表排序按「级别优先、同级越超期越靠前」
（`sev_sort_order()` 在级别区间内累加**带符号**的 `days_delta`）。

14 条规则分 6 类（`GET /api/v1/alerts/rules` 返回完整目录）：

| 类型 | 规则 |
| --- | --- |
| 未完成 | `TASK_NO_SCHEDULE`、`MILESTONE_NOT_STARTED` |
| 已延期 | `TASK_OVERDUE`、`DELIVERABLE_OVERDUE`、`GATE_OVERDUE`、`GATE_ACTION_OVERDUE`、`MILESTONE_OVERDUE`、`LAUNCH_NODE_OVERDUE`、`PROJECT_KEYNODE` |
| 待批准 | `GATE_PENDING_DECISION` |
| 即将到期 | `TASK_DUE_SOON`、`GATE_DUE_SOON`、`MILESTONE_DUE_SOON`、`LAUNCH_NODE_DUE_SOON` |

关键不变量：

* **写库语义 = upsert（按 `(project_id, fingerprint)` 唯一）**。`fingerprint` 为
  `rule_code:source_type:source_ref`，因此重复扫描**幂等**（`created=0`）。
* 生命周期：本次未命中且仍处「未处理」的旧告警自动转「已解决」；已解决项若再次命中会
  **重新打开**；人工置为「已忽略」的行**只刷新最后出现时间，不被扫描覆盖**。
* 投产线（`launch`）的节点日期**只认 `MilestoneTracker.window_text` 中显式写出的 ISO 日期**，
  `W24`/`W36` 这类纯周号一律不参与日期推导（周号→日期在该项目中非线性，换算必然出错）。
* 互斥去重：如任务未完成时只报 `TASK_OVERDUE` 而不重复报 `DELIVERABLE_OVERDUE`。

---

## 四、API 一览

统一前缀 `/api/v1`，40 个业务端点（含 `/health`、`/ready`、`/docs` 共 54 条路由）。

| 模块 | 端点 |
| --- | --- |
| 认证 | `POST /auth/login`、`POST /auth/refresh`（轮换）、`POST /auth/logout`（吊销）、`GET /auth/me` |
| 项目 | `GET/PUT /project`、`/project/phases`、`/project/roles`、`/project/members`、`/project/milestones`、`/project/dashboard`、`/project/kpi` |
| 任务 | `GET /tasks/rules`、`GET /tasks`（六维筛选）、`/tasks/dispatch`、`/tasks/gantt`、`/tasks/due`、`GET /tasks/{id}`、`PATCH /tasks/{id}`、`POST /tasks/{id}/status`、`POST/DELETE /tasks/{id}/evidence` |
| 门评审 | `GET /gates`、`GET /gates/{code}`、`POST /gates/{id}/decisions`、`POST /gates/{id}/finalize`、`POST/PATCH/DELETE /gates/{id}/actions` |
| 投产 | `GET /launch/tasks`、`PATCH /launch/tasks/{id}`、`/launch/dispatch`、`/launch/gantt`、`/launch/deliverables` |
| 会议 | `GET /meetings`、`POST /meetings/invite/preview`、`POST /meetings/invite`、`GET /invitations` |
| 告警 | `GET /alerts`（级别/状态/线别/规则码/分页筛选）、`GET /alerts/summary`、`GET /alerts/rules`、`POST /alerts/scan`、`POST /alerts/{id}/ack` |
| 助手 | `POST /assistant/ask`、`GET /assistant/suggestions` |
| 实时 | `GET /events/stream`（SSE）、`GET /events/status` |

### 权限矩阵（RBAC）

角色 → 权限在 `app/api/deps.py` 的 `ROLE_PERMISSIONS` 中集中定义。
关键点：`task:write:any` 仅 PM / ADMIN 持有；其余角色只能改**自己口径**（`owner_role` 匹配）
的任务，越权返回 403。门评审决策需 `gate:decide`，收口需 `gate:manage`。

---

## 五、前端视图

| 路由 | 视图 | 说明 |
| --- | --- | --- |
| `/overview` | 项目概览 | 项目抬头、KPI、阶段进度、门里程碑、告警、本周到期 |
| `/tasks` | PMS 任务清单 | 六维筛选 + 详情弹窗（证据上传 / 状态流转 / 变更历史） |
| `/dispatch` | 任务派工 | 按责任人聚合，可展开任务明细 |
| `/gantt` | 项目甘特图 | 周次栅格，支持「按状态 / 按阶段」双着色，悬停查看明细 |
| `/launch` | 投产管理 | 28 项投产任务，清单 / 派工双标签页 |
| `/deliverables` | 交付物清单 | 项目 + 投产双轨，状态下拉直接更新 |
| `/gates` | 门评审 | 决策录入、行动项增删改、阻塞项校验、收口 |
| `/meetings` | 会议与邀请 | 会议清单 + 邀请范围预览 + 发送留痕 |
| `/organization` | 组织与角色 | 角色矩阵（可展开成员）+ 团队名册 |
| `/dashboard` | 实时看板 | SSE 事件流、责任人负荷、告警中心 |
| `/alerts` | 告警中心 | 关键节点每日自动扫描结果：KPI、四维筛选、人工确认（忽略 / 解决 / 恢复）、规则目录 |
| `/assistant` | AI 项目助手 | 自然语言问答 + 结构化结果表格 |

### 前端工程要点

- `src/api/client.ts`：类型化 fetch 封装。401 静默刷新后重试一次；GET 请求 5xx 指数退避（最多 3 次）；
  `ApiError.friendly` 提供中文友好提示。
- `src/hooks/useRealtime.ts`：SSE 订阅，指数退避重连（上限 15s），
  每 5s 检测令牌轮换并重建连接（因为 EventSource 无法携带请求头，令牌走查询参数）。
- `src/hooks/useAsync.ts`：统一 loading / error / reload 语义，含 `useDebounced` 搜索防抖。
- 令牌仅存内存，刷新页面通过 refresh token 静默恢复会话。
- `src/i18n/`：中英双语运行时（见下）。

### 中英双语（zh / en）

界面支持中文 / 英文实时切换，方案与 `ontology_project` 保持一致：**i18next + react-i18next
运行时切换 + 编译期字典**（字典直接打进 bundle，不发请求）。

* **默认中文**：`detectLocale()` 的顺序为 `?lang=` → `localStorage.appLanguage` → 旧键
  `app-language` → 默认 `zh`；**不做 navigator 语言推测**（避免国内英文系统被误切）。
  只有用户**显式**点选语言才会写 `localStorage`。
* **切换方式**：右上角 `中 / EN` 开关（`LanguageSwitcher`，testid `lang-switch` /
  `lang-zh` / `lang-en`），或深链 `?lang=en` / `?lang=zh`（便于分享与 E2E 固定语言）。
  切换即时生效（不刷新），并同步 `<html lang>`，供 CSS 微调（`html[lang='en']` 下
  字体、侧栏宽度、表格换行、按钮不断行）与无障碍朗读使用。
* **只翻译显示，不翻译线上值**：`绿/黄/红`、`必须项/关键项/普通项`、`待决策`、
  `未闭环/进行中/闭环`、`Go/Conditional Go/No-Go`、`未处理/已忽略/已解决` 等由后端
  定义的值在请求体、查询参数、`<option value>`、比较逻辑中**仍为中文**，只通过
  `useLabels()` / `enumLabel()` / `statusLabel()` 映射为显示文案。
* **业务数据双语化（后端按语言返回）**：中文原字段仍是唯一事实源，英文译文保存在
  `content_translations` 表（`entity + entity_id + field + locale` 键值结构，缺译文回退
  中文）。预置内容的译文目录在 `backend/app/i18n/content_en.py`，覆盖项目/阶段/角色/
  成员/任务/交付物/门评审/整改措施/会议/里程碑/进度/用户显示名等；`app` 启动时会幂等
  回填（也可手动执行 `python -m app.i18n.backfill`）。
* **接口语言协商**：前端每个请求继续携带 `Accept-Language` / `X-Locale` 头；后端
  `LocaleMiddleware` 解析语言（缺省 `zh`），Service 序列化时按语言返回当前语言文本。
  前端切换语言后 `useAsync` 会重新拉取数据，因此业务数据、看板、告警、助手结果都会
  即时跟随语言变化。**封闭枚举线值仍保持中文**（`绿/黄/红`、`必须项/关键项/普通项`、
  `待决策`、`未闭环/进行中/闭环`、`未处理/已忽略/已解决` 等），只通过 `useLabels()`
  映射为显示文案，查询参数 / `<option value>` / 状态机判断不受语言影响。
* **系统生成文本双语化**：告警标题/详情在扫描时同时生成中文与英文快照（`title_en` /
  `detail_en`），规则目录、任务状态规则说明、AI 助手的回答/建议/推荐问题/结果项、
  后端错误文案均通过 `backend/app/i18n/messages.py` 的 zh/en 模板生成；英文界面不再
  拼接中文错误详情，前端另有 CJK 兜底（若仍出现中文则回退通用英文提示）。
* **英文态编辑不串语言**：英文界面编辑预置任务的名称/描述、交付物、会议、门评审整改
  措施等字段时，写入英文译文槽，不覆盖中文原字段；中文界面编辑仍写中文原字段。
  用户新建/编辑的自由文本若只录入一种语言，另一语言界面回退显示已录入内容。
* **人名/专有名词**：预置人员、客户、工厂、项目均提供英文显示名（如 `范舒玲 → Shuling
  Fan`、`大众汽车（安徽）有限公司 → Volkswagen (Anhui) Co., Ltd.`），英文界面不出现汉字。
* **前端显示层兼容**：AI 助手推荐问题由后端按语言返回，`src/i18n/suggestions.ts` 保留
  作为旧中文原文的显示层兜底；任务历史中的状态/性质枚举由后端按语言返回，看板实时事件
  摘要只拼语言无关的编号/枚举/操作人。
* **加新文案的流程**：在 `src/i18n/locales/zh-CN/<页面>.ts` 加键 → `en-US/<页面>.ts`
  同步（en 字典以 `MessageSchema<typeof zh>` 约束，漏译会直接 `tsc` 报错）→ 页面用
  `const { t } = useTranslation()` + `t('<页面>.key')`。

---

## 六、测试

全部测试均为**独立的纯标准库脚本**（不使用 pytest 的 test_ 文件），统一使用「临时库 +
临时服务」运行，**绝不写演示库** `backend/data/faurecia_pms.db`。

这条红线有**强制护栏**：会写库的套件在动手前先问被测服务的 `/health` 要 `APP_ENV`，
只有 `APP_ENV=test`（`harness.TestServer` 起的临时服务）才放行；直连其它服务（含演示库）
一律拒跑并以退出码 `2` 退出，除非显式 `--allow-write` / `SMOKE_ALLOW_WRITE=1`。
（来历：曾经 `python smoke_test.py` 不带 `--auto` 直连 8710，把评审日为 `2026-11-23` 的
`GR3` 投成 6 票 Go 并归档，使它在 `2026-10-03` 就显示为「已关闭」。）

### 一键运行（推荐）

```bash
conda activate shiyu

cd backend  && python run_all.py     # 后端：冒烟 + 边界 + 告警扫描 + 双语（342 项）
cd frontend && python run_e2e.py     # 前端：UI 冒烟 + 角色权限 + 边界 + 助手 + 告警中心 + 中英双语（310 项）
```

两个 runner 都会从 `backend/tests/fixtures/canonical_seed.json` 夹具复制出一个临时
SQLite 库、拉起一个临时 uvicorn 子进程，跑完后自动清理；退出码 `0` 全过 / `1` 有失败。

### 用例矩阵（合计 652 项断言）

| 套件 | 脚本 | 断言 | 说明 |
| --- | --- | --- | --- |
| 后端冒烟 | `backend/smoke_test.py` | 59 | 健康探针、认证（401/轮换/吊销）、项目聚合、任务（状态流转、409/422/403）、门评审（6 票、阻塞项、收口）、投产（W1–W36）、看板/助手/邀请、SSE 双端同步、安全响应头 |
| 后端边界 | `backend/boundary_test.py` | 79 | 认证边界、分页/查询参数边界、字段长度与枚举边界、越权与权限边界、状态机非法迁移、并发/重复提交、SQLite 字段驱动 mock 插入异常数据、项目/会议边界 |
| 后端告警引擎 | `backend/alert_test.py` | 153 | 14 条规则的命中/级别/宽限期/互斥去重/排序权重、扫描服务的幂等与生命周期（命中→已解决→重新命中）、人工忽略不被覆盖、指纹唯一、与直接 SQL 交叉对账、HTTP 过滤/分页/枚举校验/RBAC/看板联动 |
| 后端双语 | `backend/i18n_test.py` | 51 | 语言头协商、业务译文回填、告警中英文快照、助手双语问答、英文错误无中文、英文态编辑不覆盖中文事实源 |
| 前端 UI 冒烟 | `frontend/e2e_ui_smoke.py` | 42 | 登录 → 概览 → 11 个视图逐个导航与数据渲染 → 任务详情写操作**并回查接口确认落库**（红→黄→复原）→ 筛选器正确性 → 门评审卡片 → SSE 实时指示灯 |
| 前端角色权限 | `frontend/e2e_role_smoke.py` | 15 | 以 PSL 账号登录，校验菜单可见性与关键按钮的 RBAC 收敛 |
| 前端边界 | `frontend/tests/e2e_boundary.py` | 26 | 登录表单边界、未知路由兜底、筛选空态、新增任务弹窗校验与重复 WBS 拒绝、全局无未捕获异常 |
| AI 助手问答 E2E | `frontend/tests/e2e_assistant.py` | 92 | 9 类意图识别、回答数字与**独立接口交叉对账**、格式与质量、接口边界（空/超长/越权/注入/emoji）、浏览器内逐个点击推荐问题 + 自定义提问 + 结构化结果面板 |
| 告警中心 E2E | `frontend/tests/e2e_alerts.py` | 80 | 自动扫描已生效（无需手动触发）、列表字段/取值域/排序/过滤与接口对账、规则目录 14 条、浏览器内 KPI 与表格渲染、级别徽章配色、人工确认（忽略/恢复）交互、概览告警卡片联动、无未捕获异常 |
| 中英双语 E2E | `frontend/tests/e2e_i18n.py` | 55 | 默认中文且不写本地存储、`中/EN` 开关切换（`<html lang>`、按钮文案、`.active` 态）、浏览器标题与页面名同步且无占位符、去掉 `?lang` 重载仍为英文、英文外壳导航与页面标题、顶栏用户名英文化、线上值仍为中文（`option[value="绿"]` 显示 `Status Green`）、英文态逐页无中文字符且关键业务数据为英文、助手英文问答、运行中切回中文数据即时恢复、无未捕获异常 |

### 单独运行某套件

```bash
# 后端：默认只允许打「临时测试服务」
cd backend
python smoke_test.py                     # 直连 8710 会被写保护拒绝（退出码 2）
python smoke_test.py --auto              # 自动起临时库 + 临时服务（推荐）
python smoke_test.py --allow-write       # 确需打真实服务时显式放行
python boundary_test.py                  # 自带临时库
python alert_test.py                     # 告警扫描引擎（临时库，可独立重跑）

# 前端：同样受写保护约束（以下三个套件会写库）
cd frontend
python e2e_ui_smoke.py            # 写库：任务红→黄→复原
python e2e_role_smoke.py          # 只读
python tests/e2e_boundary.py      # 写库：弹窗合法创建任务后删除
python tests/e2e_assistant.py     # 只读问答
python tests/e2e_alerts.py        # 写库：告警确认/恢复、触发扫描
python tests/e2e_i18n.py          # 只读：中英切换 / 深链 ?lang
```

> 前端各套件统一以 `?lang=zh` 作为入口 URL，将界面语言钉死为中文，避免上次运行残留的
> `localStorage.appLanguage` 影响断言；`tests/e2e_i18n.py` 在套件内部自行切换语言。

可用环境变量：`SMOKE_BASE`（后端地址，默认 `http://127.0.0.1:8710`）、`CDP_PORT`、
`SMOKE_USER` / `SMOKE_PASS`、`ROLE_USER` / `ROLE_PASS`、`CDP_CHROME`（浏览器可执行文件）、
`SMOKE_ALLOW_WRITE=1`（跳过写保护，仅应急用）。

### 夹具与演示库

```bash
cd backend
python -m tests.make_fixture      # 只读快照演示库 → 清洗测试噪声 → 写出夹具
```

* 夹具来源是演示库的**只读**快照；清洗会物理删除软删除行、清空运行痕迹（令牌/邀请/审计/
  任务历史）、把任务复位为「红」、把 GR3 复位为「进行中·待决策」，使全流程可重复回归。
* 清洗会**连同软删除任务的子行一起清理**（`task_schedules` / `evidences` / `task_history`）。
  否则孤儿 `task_schedules.task_id` 会与新建任务复用的 rowid 撞上 UNIQUE 约束，表现为
  「新增任务返回 500」。这是测试夹具的坑，不是产品缺陷。
* 演示库已执行双语迁移（新增 `content_translations` 表与 `alert_items.title_en/detail_en` 列）；
  测试套件仍只使用临时库，不写演示库。

退出码约定：`0` 全过 / `1` 有失败 / `2` 环境不具备（找不到浏览器或后端不可达）。

### 已知现状（已记录，非缺陷）

* `PATCH /api/v1/tasks/{id}` 只校验字段**白名单**，不校验 `priority` 枚举值（`P9` 会被接受）。
* 未匹配的路径会落到 `app/main.py` 的 SPA 兜底路由，返回 `200 text/html`（而不是 404）。
* 速率限制（600 次/60 秒）用例默认跳过，避免污染其他套件的时序。
* AI 助手的 `progress`（进度统计）意图回答未对关键数字加 Markdown 加粗，其余 8 类意图均加粗；
  助手 E2E 以「≥80% 意图加粗」为门槛并把具体缺口打印出来。
* 已处于「已忽略」的告警在后续扫描中只刷新 `last_seen_at`/`days_delta`（人工介入优先），
  不会刷新 `sort_order` 等内容字段，因此其列表位置停留在被忽略时的口径。
* 演示库为 SQLite **WAL** 模式，主文件 md5 在 checkpoint 前不变，不能用它判断「库有没有被写过」。
* `APP_ENV` 新增合法值 `test`（仅供 `harness.TestServer` 起的临时服务自报身份）；
  业务上等价于 `development`（`is_production` 只对 `production` 为真），
  是测试写保护「能否写库」的唯一判据。
* 门评审的关闭 **不校验 `review_date`**：`gate_service.finalize()` 只看「委员是否全部投票」
  + 「Go 时是否还有未闭环阻塞项」。`review_date` 是计划日，只被告警引擎（即将到期/已延期/
  待决策）消费，属有意设计，不是缺口。

---

## 七、配置项

`backend/.env`：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `APP_ENV` | `development` | `development` / `staging` / `production` / `test`；`test` 仅由测试夹具的临时服务使用，是写保护的判据。生产环境强制要求显式 SECRET_KEY 且禁止 CORS `*` |
| `SECRET_KEY` | 自动生成 | 生产环境必须 ≥32 字符 |
| `PORT` | `8710` | 服务端口 |
| `CORS_ORIGINS` | localhost:5173,8710 | 逗号分隔 |
| `ACCESS_TOKEN_TTL_MINUTES` | `30` | access token 有效期 |
| `REFRESH_TOKEN_TTL_DAYS` | `7` | refresh token 有效期 |
| `BCRYPT_ROUNDS` | `12` | 口令哈希强度 |
| `SOURCE_WORKBOOK` | 工作区根目录 xlsx | 种子数据源，已改为绝对路径解析 |

告警扫描（关键节点每日自动识别）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ALERT_SCAN_ENABLED` | `true` | 是否启用内置 asyncio 定时扫描（启动时先跑一次首扫） |
| `ALERT_SCAN_INTERVAL_HOURS` | `24` | 扫描间隔（1–168 小时） |
| `ALERT_SCAN_HOUR` | `2` | 每日首次扫描的目标小时（0–23，本地时区） |
| `ALERT_DUE_SOON_DAYS` | `3` | 「即将到期」判定窗口（0–90 天） |
| `ALERT_OVERDUE_GRACE_DAYS` | `0` | 超期宽限期（0–30 天，超期天数需严格超出该值才告警） |

除定时器外，持 `alert:scan` 权限的角色可在 `/alerts` 点击「立即扫描」或调用
`POST /api/v1/alerts/scan` 手动触发（扫描幂等，且不会覆盖人工「已忽略」）。

`frontend/.env`：

| 变量 | 说明 |
| --- | --- |
| `VITE_API_BASE_URL` | 留空则用同源；分离部署时填后端地址 |
| `VITE_API_PROXY_TARGET` | 开发服务器代理目标，默认 `http://127.0.0.1:8710` |

---

## 八、架构分层

```
backend/app/
├── api/            # 控制器层：路由 + 依赖注入 + 中间件
│   ├── v1/         # 按业务模块组织的路由（auth/project/tasks/gates/launch/misc）
│   ├── deps.py     # 权限矩阵、当前用户解析、require_permission 工厂
│   └── middleware.py  # 请求上下文 / 安全响应头 / 限流（顺序：Context→CORS→Headers→RateLimit）
├── services/       # 业务逻辑层：编排、校验、状态推导
├── repositories/   # 数据访问层：select + selectinload 避免 N+1
├── db/             # 模型与会话（WAL、foreign_keys=ON）
├── realtime/       # SSE 事件代理（心跳 15s，慢消费者丢弃最旧帧）
├── core/           # 配置 / 结构化 JSON 日志（含 request_id 与密钥脱敏）/ 类型化异常
└── seed.py         # 幂等 Excel 导入器
```

错误处理：`AppError` 基类派生 ValidationError(422) / Unauthorized(401) / Forbidden(403) /
NotFound(404) / Conflict(409) / RateLimit(429)，由全局处理器统一序列化为
`{"error": {"code", "message", "details"}}`。
