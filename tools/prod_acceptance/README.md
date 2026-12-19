# 生产环境 / GaussDB 独立接口验收（v1.1）

这套工具用于把接口实测结果整理成 `docs/12.2.3.2_T04 测试报告模板.md` 可用的报告片段和完整报告草稿。它不导入被测项目代码，不读取项目 `.env.prod`，不需要 pytest，也不使用 MySQL 驱动。测试范围与用例映射见 `docs/准入测试/T04_测试计划.md`。

## 1. 能做什么

- 通过真实 HTTPS 接口检查环境、认证边界、SPC 能力指数、IQC 统计口径、分页与错误包络、输入安全、传输响应头、数据脱敏、资源控制策略和只读性能。
- 通过 GaussDB 只读连接核对 schema、关键列、只读权限，以及最近样本中的数据不变量（含审计/会话/资源配额新增表）。
- 输出 `result.json`、`cases.csv`、`evidence.json`、`report-fragments.md` 和 `report-draft.md`；`report-fragments.md` 严格按 T04 §6（6.1–6.5）/§7（7.1–7.4）表头与章节生成，`report-draft.md` 按 T04 §1–§10 生成草稿。
- 把“通过、失败、阻塞、不适用、未交付”分开统计，所有统计和 Markdown 均包含不适用/阻塞/未交付项。
- 支持可选 `telemetry`（CPU/内存/稳定性指标）和 `external_findings`（漏洞扫描/渗透测试证据）输入；未提供时明确标注“未采集/以外部报告为准”，不编造数据。

它不替代漏洞扫描、渗透测试、压力测试或完整回归；不在真实生产执行整改、派单、存证上链、评分重算等不可回滚操作。

## 2. 运行条件与认证限制

- Python 3.10+，报告、HTTP 和并发只使用标准库。
- 数据库核对额外需要 GaussDB 厂商提供的 `psycopg2`。不要用 `psycopg2-binary` 或 `pymysql` 替代；缺驱动时数据库用例会阻塞。
- 认证：当前版本仅支持预签发 Bearer Token 兼容 provider（`auth.mode=bearer`）。系统正式认证已改为 HttpOnly Cookie + 设备私钥签名，**Cookie/设备签名登录适配按项目决定暂缓**；工具已抽取 `AuthProvider` 接口，后续新增 provider 时不用改用例主体。认证不兼容导致的 401/阻塞将如实记录，不会伪造通过。
- 生产目标提供 HTTPS 地址和短期、专用的只读 Token；不同角色各用一个 Token（至少 `quality` 与 `admin`；RES-001 需要 admin Token 读取只读资源状态/配额接口）。
- 数据库核对使用只有 `SELECT` 权限的账号。工具检查归档表上的 INSERT/UPDATE/DELETE 权限，发现写权限就拒绝执行数据库核对。
- Token、数据库口令只通过环境变量提供，配置 JSON 中只写变量名。默认不会自动加载项目配置，避免指向错误实例。

## 3. 配置

复制 `config.example.json`，按实际目标修改。最少需要：

1. `target.base_url`、`target.expected_app_env`。生产 `kind=production`；`expected_app_env` 与 `/health` 的 `env` 一致；生产禁止 `verify_tls=false`，非 HTTPS 需显式 `allow_insecure_transport=true`。
2. `auth.mode` 固定为 `bearer`；`auth.tokens` 为角色到环境变量名的映射；`auth.default_roles` 为默认选择顺序。
3. `gaussdb`：只接受 `dialect: gaussdb`；`host_env`/`user_env`/`password_env` 指向环境变量；`database`、`archive_schema`/`mes_schema`、`server_marker`、`statement_timeout_ms`。
4. `cases.spc_points`、`cases.smoke_endpoints`（API-002 白名单：`/api/v1/overview/kpi`、`/api/v1/alarm/list`、`/api/v1/iqc/stats`）、`cases.leak_probe_endpoints`（SEC-003 白名单，默认同上加 `/api/v1/auth/me`）。
5. `auth.tokens` 可选 `auditor`（AUD-001 需要 auditor 角色 Token 读取 `/api/v1/audit/verify` 与 `/audit/logs`）。
6. `report`：可选报告元数据（系统名称/版本、文档编号、环境描述、阈值、人员安排、建议、关联文件），用于 `report-draft.md` 与 `report-fragments.md`。
7. `telemetry.path` / `external_findings.path`：相对配置文件目录或绝对路径；也可用命令行 `--telemetry` / `--external-findings` 覆盖。telemetry 支持 `cpuAvgPct`、`memAvgPct` 及 `cases.<ID>.levels.<并发>` 嵌套字段；external_findings 支持 `{"findings":[{"id","type","level","status","fix"}]}` 或数组。

性能测试默认关闭。生产开启必须同时满足 `perf.enabled=true` 和 `perf.allowed_on_production=true`，并且显式使用 `--profile perf`；生产 `max_concurrency` 不超过 10。性能请求携带登录 Token，认证中间件可能为每个请求更新会话 `last_seen_at`，因此不是零写入；必须控制请求量并在获批时间窗执行。写入测试只允许 `target.kind=preprod` 且 `writes.enabled=true`，配置加载阶段就会拒绝生产写入。

## 4. 执行

从项目根目录执行：

```bash
# 只列用例（含分类、T04 章节、C02 项），不发请求
python3 tools/prod_acceptance/run.py --config /path/to/prod.json --list

# 只确认目标环境和 GaussDB，不执行用例
python3 tools/prod_acceptance/run.py --config /path/to/prod.json --preflight-only

# 生产只读验收
python3 tools/prod_acceptance/run.py --config /path/to/prod.json --profile readonly

# 只跑某几条（重复 ID 自动去重）
python3 tools/prod_acceptance/run.py --config /path/to/prod.json \
  --profile readonly --case ENV-001 --case FUNC-001

# 性能基线（确认时间窗、并发和请求量后，可附加 telemetry）
python3 tools/prod_acceptance/run.py --config /path/to/prod.json \
  --profile perf --telemetry /path/to/telemetry.json

# 同版本 GaussDB 预生产执行写入链路
python3 tools/prod_acceptance/run.py --config /path/to/preprod.json --profile preprod-write
```

建议顺序：`--list` → `--preflight-only` → 单条只读用例 → 全量只读。不要在未经确认的时间窗直接运行性能档位。

退出码：

- `0`：没有失败和阻塞。可能仍含“未交付”或“不适用”。
- `1`：存在断言失败。
- `2`：配置、目标或前置条件阻塞，或存在阻塞用例。
- `3`：安全边界拒绝执行或安全闸门中止。

## 5. 用例

| 编号 | 分类 | 内容 | 档位 |
|---|---|---|---|
| ENV-001 | 功能 | 生产标识、版本、深度健康、GaussDB 类型/schema/只读账号 | 只读/预生产写入 |
| DB-001 | 功能 | 核心及审计/会话/资源表、关键列、状态范围、RPN/评分范围与样本不变量 | 只读/预生产写入 |
| AUTH-001 | 安全 | 无效身份拒绝、角色来源、请求头伪造、非管理员结论脱敏 | 只读/预生产写入 |
| AUTH-002 | 安全 | 权限矩阵与敏感接口隔离、管理员接口脱敏、口令状态字段 | 只读 |
| AUTH-003 | 安全 | 图形验证码服务端生成、PNG/有效期/长度、响应不含答案 | 预生产写入 |
| FUNC-001 | 功能 | 从 SPC 曲线独立复算 Cpk/Ppk 与保守索引 | 只读 |
| FUNC-002 | 功能 | IQC 合格率分母与分桶自洽 | 只读 |
| FUNC-003 | 功能 | 供应商评分卡分数范围、等级→风险映射、脱敏 | 只读 |
| FUNC-004 | 功能 | 设备健康度分数范围/趋势结构与 PdM 总览 | 只读 |
| FUNC-005 | 功能 | 知识库包结构、PFMEA 统计一致性、列表脱敏 | 只读 |
| FUNC-006 | 功能 | 整改列表分页与巡检总览关键统计 | 只读 |
| API-001 | 功能 | 报警分页元信息、跨页唯一性、非法 page_size | 只读 |
| API-002 | 功能 | 核心只读接口统一包络、trace_id 与非空数据冒烟 | 只读 |
| SEC-001 | 安全 | 特殊字符查询不 500/不泄漏 SQL/堆栈，下载路径穿越拦截 | 只读 |
| SEC-002 | 安全 | HTTPS/HSTS、安全响应头、认证缓存控制、匿名 401 错误形态 | 只读 |
| SEC-003 | 安全 | 响应敏感字段/令牌原值/SQL 与堆栈标记泄露扫描 | 只读 |
| SEC-004 | 安全 | CORS 跨源策略与未授权 Origin 隔离 | 只读 |
| SEC-005 | 安全 | 文件/附件只按 ID 访问、路径穿越与不存在资源防护 | 只读 |
| AUD-001 | 安全 | 审计日志哈希链完整性与 auditor 独立访问权限 | 只读/预生产写入 |
| RES-001 | 安全 | 会话策略、全局并发会话/连接上限、账号最小/最大配额只读核对 | 只读 |
| NYI-001 | 功能 | 控制限接口返回 501 时单列为未交付 | 只读 |
| PERF-001 | 性能 | 固定只读接口的响应时间、P95、TPS、错误率与熔断 | 性能 |
| WRITE-001 | 功能 | 整改工单创建、分派、反馈、验证、关闭、终态保护 | 预生产写入 |
| WRITE-002 | 功能 | FMEA 创建、RPN、版本递增、旧版本冲突、软删与恢复 | 预生产写入 |

生产只读档位不执行登录、注册、口令错误、账号锁定等主动提交认证数据的操作；当前认证适配暂缓，目标返回 401 时按阻塞/失败记录。登录/验证码/设备激活流程需在认证适配完成后或隔离环境单独验证。

## 5.1 计算口径

独立复算不导入业务算法代码。当前固定口径：Cpk 用移动极差除以 `d2=1.128`，Ppk 用样本标准差，最终索引取两者较小值；IQC 合格率分母为“合格 + 不合格”；设备健康分为 `0.60×余量分 + 0.25×趋势分 + 0.15×窗口分`；供应商等级到风险为 `A/B→低、C→中、D/E→高`，一票否决强制高风险；FMEA RPN = S×O×D。业务规则调整时需同步修改用例和口径说明。

## 6. 生产安全设计

- 发请求前由 `safety.py` 在同一把锁内完成档位、HTTP 方法、用例端点白名单和请求预算检查与计数；只读档位只放行 GET/HEAD，预检只允许 `GET /health`。
- 不跟随重定向，不自动重试非幂等请求，限制响应体大小和每轮/每用例请求数；配置加载阶段拒绝生产写入、生产性能未双重确认、生产 `verify_tls=false`、`auth.mode` 非 `bearer`、非法数值范围。
- 只读档位不执行业务写入；但 Token 鉴权成功后，服务端可能更新会话 `last_seen_at`。这是登录态心跳，不是业务数据变更。
- 数据库连接使用只读事务，SQL 只放行单条 SELECT/WITH，并在预检阶段检查账号写权限；查询只取最近 100 行样本，设置语句超时，不在生产做全表扫描。
- 不注册用户、不猜口令、不读取验证码、不访问其他用户的真实数据。会话/附件归属类越权检查应在预生产用合成数据做。
- 证据只记录状态、计数、字段名和脱敏值；报告生成前再次清除 Token、Cookie、Set-Cookie、`X-JAC-*` 签名/Nonce、设备私钥、验证码、OTP、JWT、DSN、API Key 等字段。

只读模式下，工具无法写入“金丝雀”记录证明应用连接与核对连接是同一个 GaussDB 实例，也无法仅凭 `/health` 独立证明应用当前使用 GaussDB 而不是 MySQL；报告会记录该限制。

## 7. 报告

每次运行在 `prod_acceptance_reports/<runId>/` 下生成：

- `result.json`：schemaVersion 1.1、运行元数据、分类汇总、每个用例的检查项和证据。
- `cases.csv`：按模板列名导出的执行明细（UTF-8 BOM），扩展 `分类/T04章节/缺陷等级/优先级`。
- `evidence.json`：脱敏后的证据与指标。
- `report-fragments.md`：可粘贴到 T04 §6–§7 的片段，始终输出 6.1–6.5、7.1–7.4 章节及标准表头。
- `report-draft.md`：按 T04 §1–§10 生成的完整报告草稿，§1–§5/§8–§10 由 `report` 配置元数据填充并保留人工确认项。

自动生成的缺陷是候选记录，编号形如 `CAND-FUNC-001`（多失败断言为 `CAND-FUNC-001-2`），等级为建议值，必须由测试人员确认后再登记正式缺陷。第 7 章只写可复核的事实，不自动给出“系统整体通过”的结论；存在阻塞、不适用或未交付项时会明确说明。

## 8. 自测

```bash
python3 -m unittest tools.prod_acceptance.selftest.test_acceptance -v
```

自测使用本地假服务和假 Token，不访问外网或数据库，覆盖只读套件（含 AUTH-002、FUNC-003~006、SEC-002~005、AUD-001、RES-001、API-002）、AUTH-003 验证码约束、T04 章节/表头、skip 统计、性能 telemetry/外部证据、配置校验、请求预算原子性、报告脱敏、环境不匹配中止、性能档位、写入档位、生产写入拦截和 SQL 闸门。
