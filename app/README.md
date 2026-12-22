# SkillHub — 汽车制造全场景 Agent 技能市场

一个完整的三层全栈应用：**FastAPI 后端 + SQLite 数据库 + 原生 ES module 前端**。

- 55 个 Agent 技能从 `skills/` 目录自动扫描入库
- 邮箱密码注册登录，JWT 短时效访问令牌 + 服务端可撤销刷新令牌
- 技能安装 / 卸载按账号持久化，跨设备、跨刷新都不丢
- **安装即生效**：安装后把 `SKILL.md` / `skill.json` 物化到「生效目录」，Agent 运行时直接读
- **生效目录可自配**：界面上改路径、改物化方式（copy / symlink），改完自动把已装技能迁过去
- **技能详情页**：点卡片看说明书全文（零依赖 Markdown 渲染）、指标窗口、根因规则、文件清单
- 零第三方前端依赖，后端依赖收敛在 6 个包内

---

## 两个必须分清的概念

| | 安装记录（`installations` 表） | 生效目录（磁盘上的 `SKILL.md`） |
|---|---|---|
| 是什么 | 「谁订了哪个」的账本 | 运行时真正去读的文件 |
| 存在哪 | SQLite | `runtime/activation/<user_id>/` |
| 谁读它 | 市场前端 | Agent 运行时 |
| 卸载时 | 删掉那一行 | 删掉落地产物 + 刷新 `ACTIVE_SKILLS.json` |

只写账本的话，技能在界面上显示「已安装」，但 Agent 什么也读不到——**生效桥**补的就是这一步。
两者解耦的好处：生效目录被人手工删了，再点一次「安装」即可自愈（重新物化，不动账本）；
清理磁盘产物也不会误删安装记录。

---

## 快速开始

```bash
cd app/backend

# 1) 依赖（已装好，重装用这条）
"C:/Users/74755/.workbuddy/binaries/python/envs/skillhub/Scripts/python.exe" -m pip install \
  "fastapi>=0.115" "uvicorn[standard]>=0.32" "sqlalchemy>=2.0" "pydantic>=2.9" \
  "pydantic-settings>=2.6" "bcrypt>=4.2" "pyjwt>=2.10" "email-validator>=2.2" "httpx>=0.28"

# 2) 配置
cp .env.example .env        # 然后替换 JWT_SECRET：openssl rand -hex 32

# 3) 建表 + 导入技能 + 起服务
python scripts/dev.py            # 或 python scripts/dev.py --reload 开发热重载
```

打开 <http://127.0.0.1:8090>；API 文档在 <http://127.0.0.1:8090/api/docs>。

> 本机 python 用绝对路径：
> `C:/Users/74755/.workbuddy/binaries/python/envs/skillhub/Scripts/python.exe`

---

## 目录结构

```
app/
├── backend/
│   ├── app/
│   │   ├── core/         配置、日志、错误、安全、限流、数据库
│   │   ├── models/       ORM 模型（users / refresh_tokens / skills / installations / app_settings）
│   │   ├── schemas/      请求响应模型（边界校验都在这层）
│   │   ├── repositories/ 仓储层，只做数据存取
│   │   ├── services/     业务逻辑（market / activation / skill_detail）
│   │   ├── api/          路由 + 认证依赖（auth / skills / market / me）
│   │   ├── migrate.py    轻量迁移器
│   │   └── main.py       应用工厂：中间件、异常处理、静态资源
│   ├── migrations/       带版本号的 SQL 迁移（0003 引入 app_settings）
│   ├── scripts/          dev.py / smoke_api.py / smoke_e2e.py
│   ├── data/             SQLite 文件（已 gitignore）
│   └── .env.example      配置模板（只提交占位值）
├── frontend/
│   ├── index.html        页面骨架
│   └── assets/
│       ├── app.css       深色编辑风样式
│       ├── api.js        API 客户端（401 自动续期、指数退避重试）
│       └── app.js        界面控制器
└── .gitignore
```

---

## 架构决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 分层 | 控制器 → 服务 → 仓储 | 控制器不写业务逻辑、服务层不碰 HTTP 类型，仓储层可被单测替换 |
| 数据库 | SQLite + WAL | 单文件零运维；`sqlalchemy_url()` 把相对路径锚定到 backend 根，不受工作目录影响 |
| 迁移 | 自研版本化 SQL | 不需要跑 Alembic 运行时；DuckDB 之外零额外依赖 |
| 令牌 | 内存 access + HttpOnly Cookie refresh | access 短时效（15 min），refresh 只存 SHA-256 摘要、可撤销可轮换，XSS 拿不到 |
| 刷新轮换 | 用一次即作废 | 旧 refresh 重放直接 401，降低令牌泄漏窗口 |
| 前端 | 原生 ES module | 免构建链、免 node_modules，直接由后端托管 |
| 限流 | 进程内固定窗口 | 单实例够用；多实例需换 Redis（见遗留事项） |
| 生效配置存放 | 数据库覆盖 `.env` 默认值 | 运行时改路径不用重启、不用动环境变量；`app_settings` 为空时行为与未引入该表完全一致 |
| 落盘方式 | copy 优先，symlink 可选 | Windows 无开发者模式时 `os.symlink` 会失败，因此默认 copy 并在失败时自动降级 |

### 安装 → 生效 的完整链路

```
POST /skills/{slug}/install
  └─ MarketService.install()
       ├─ InstallationRepository.install()          ← 写账本（幂等）
       └─ ActivationService.activate()
            ├─ 校验 slug 与落盘路径（防目录穿越）
            ├─ 写 <root>/<uid>/<slug>/{SKILL.md, skill.json, manifest.json}
            └─ 刷新 <root>/<uid>/ACTIVE_SKILLS.json  ← 运行时先读这个索引
```

生效层失败**不会**回滚安装记录：响应里带一段 `activation: {ok: false, error: ...}` 告警，
前端弹 toast 提示「已安装，但写入生效目录失败」。理由是「账本已记、文件没落」属于可自愈状态，
不该升级成安装失败。同理，`DELETE`、`install-all`、清空全部也都走同一条链路。

### 路径安全

- slug 必须匹配 `^[a-z0-9][a-z0-9\-]{0,119}$`，从源头堵掉 `../` 注入
- 每个待写路径先 `resolve()`，再用 `relative_to(root)` 确认仍在生效根目录内
- 生效根目录拒绝三类值：磁盘根目录、技能源目录本身、技能源目录的下级
- 详情接口读文件前同样复核解析后的路径未逃出 `skills_root`

---

## API 一览

| 方法 | 路径 | 认证 | 说明 |
|---|---|---|---|
| GET | `/health` `/ready` | 否 | 存活 / 就绪（含技能数） |
| POST | `/api/v1/auth/register` | 否 | 注册，返回用户 + 令牌对 |
| POST | `/api/v1/auth/login` | 否 | 登录 |
| POST | `/api/v1/auth/refresh` | Cookie | 刷新；令牌轮换，旧令牌立即作废 |
| POST | `/api/v1/auth/logout` | Cookie | 撤销该用户全部活跃刷新令牌 |
| GET | `/api/v1/auth/me` | 是 | 当前用户 |
| GET | `/api/v1/skills` | 可选 | 列表；支持 `q` `category` `priority` `scope` `sort` `offset` `limit` |
| GET | `/api/v1/skills/stats` | 可选 | 汇总统计（含分类明细） |
| GET | `/api/v1/skills/{slug}` | 可选 | 单个技能 |
| GET | `/api/v1/skills/{slug}/detail` | 可选 | 技能详情：SKILL.md 全文 + 指标窗口 + 根因规则 + 文件清单 |
| GET | `/api/v1/skills/installed` | 是 | 我的已安装列表 |
| POST | `/api/v1/skills/{slug}/install` | 是 | 安装（幂等，同时物化到生效目录） |
| DELETE | `/api/v1/skills/{slug}/install` | 是 | 卸载（同时删掉落地产物） |
| POST | `/api/v1/skills/install-all` | 是 | 一键全装（一次 sync，不是 55 次单装） |
| DELETE | `/api/v1/skills/installed` | 是 | 清空已安装（同时清空生效目录） |
| GET | `/api/v1/me/activation` | 是 | 生效目录当前状态（只读，不写盘） |
| PUT | `/api/v1/me/activation` | 是 | 改生效目录 / 物化方式，并立即迁移已装技能 |
| POST | `/api/v1/me/activation/sync` | 是 | 按安装记录重建生效目录（修被手工删掉的产物） |
| DELETE | `/api/v1/me/activation` | 是 | 清空本人生效产物（**不动**安装记录） |

读接口是**可选认证**：匿名也能浏览，登录后会带上 `installed` 标记。
写接口全部强制认证，并叠加每用户写限流。

错误统一结构：

```json
{ "error": { "code": "NOT_INSTALLED", "message": "该技能尚未安装", "details": null } }
```

---

## 验证

```bash
cd app/backend

# 后端 API 契约（108 项断言）
python scripts/smoke_api.py

# 浏览器端到端（71 项断言，真实 Chrome 驱动）
python scripts/smoke_e2e.py
```

两个脚本都用标准库手写 CDP 客户端，**不依赖 Playwright / Selenium**。

- `smoke_api.py` 覆盖：技能列表/筛选/搜索、注册登录与令牌轮换、跨用户隔离、安装卸载幂等、
  生效目录全流程（物化落盘 → 索引 → 换目录迁移 → 拒绝危险路径 → 清空），
  以及**并发读写回归**：文件型 SQLite 必须用 `NullPool`，早期误用 `StaticPool`
  会让所有线程共用一条原生连接，并发时返回莫名 401/404 乃至段错误。
- `smoke_e2e.py` 覆盖：匿名浏览 → 弹登录框 → 注册 → 安装 → 刷新后会话恢复 →
  搜索/筛选 → 卸载 → 一键全装 → 清空 → 详情弹窗四个页签 → 生效面板改路径/同步/清空 →
  登出 → 控制台零报错。

> **本机批量操作偏慢是环境特性，不是缺陷**：55 个技能的安装/清空要 10s 量级。
> 实测原因是沙箱把每次文件删除转成一次 IPC 往返（约 40ms），165 个文件 + 55 个目录正好 ≈10s；
> 关掉宿主的安全删除开关或按子目录分批删都**不能**提速（实测均为 ~11s），
> 说明是单次删除成本而非调用次数。正常磁盘上这一步是 0.1s 量级。
> 两个测试脚本的批量断言因此按 90s 给足余量。

也可以直接看 OpenAPI：<http://127.0.0.1:8090/api/docs>

---

## 生产上线清单

- [ ] `JWT_SECRET` 换成 `openssl rand -hex 32` 生成的值（启动时会校验，弱密钥在生产直接拒绝启动）
- [ ] `ENVIRONMENT=production`、`DEBUG=false`、`DB_ECHO=false`
- [ ] `CORS_ORIGINS` 填真实域名，禁用通配符
- [ ] 前置反向代理并开启 HTTPS（后端会自动加 HSTS）
- [ ] 多实例部署时把限流换成 Redis 原子计数
- [ ] 数据库换 PostgreSQL 并配置连接池（`DATABASE_URL` 改一行即可）

---

## 已知遗留

1. **限流是进程内的**：多 worker / 多实例下每个进程独立计数，需换 Redis。
2. **刷新令牌表会增长**：登录时会 `purge_expired(user_id)` 清理，但没有全局定时清理任务。
3. **没有邮箱验证**：注册即生效，生产建议加验证邮件。
4. **技能目录只读单向同步**：`skills/` 是事实来源，库里被手工改过的行会在重启时被覆盖。
5. **没有向量/全文检索**：当前用 SQL `LIKE` 匹配，55 条规模足够；上千条应换 FTS 或外部搜索。
6. **生效目录是单机路径**：`ACTIVATION_ROOT` 指本机目录。多机部署时每台机器各读各的，
   需要共享存储，或把物化方式改成「从对象存储拉取」。
7. **生效清单不推送变更**：`ACTIVE_SKILLS.json` 变了不会通知 Agent，运行时需周期轮询该文件
   或调 `GET /me/activation`。
8. **详情接口整份读进内存**：`MAX_DOC_CHARS = 120000` 兜底，超大 SKILL.md 会被截断而不是流式返回。
9. **⚠️ 生效目录配置是全局的，不是每用户一份**：`app_settings` 是 `key` 单主键的键值表，
   所以 `activation_root` 只有一份，但写入它的 `PUT /me/activation` 是按用户鉴权的 ——
   任何已登录用户改路径都会影响**所有人**。
   当前设计逻辑是「一个部署一份根目录，每人在其下各占 `<uid>/` 子目录」（物化确实按用户隔离），
   路径危险值也有拦截（磁盘根、技能源目录及其下级），但**权限粒度不足**。
   真要放开多租户自助改路径，建议二选一：
   - 改成 `activation_root:<uid>` 形式的用户级键（表结构不用动，回落链：用户键 → 全局键 → `.env`）；
   - 或把写权限收归运维/管理员，界面只读展示。
