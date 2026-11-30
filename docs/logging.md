# 日志说明

## 文件位置

- 目录：`log/`（Docker 已把 `./log` 挂到 `/app/log`）
- 文件名：`YYYYMMDD.log`，例如 `log/20261127.log`
- 按**日志记录时间**的本地日期切换，跨天自动创建新文件
- 每条日志写完立即 `flush`，可直接 `tail -f log/20261127.log` 观察异常

## 日志格式

```text
2026-11-27 16:30:12 | INFO    | pid=1234 | mes.http | core/logging_setup.py:180 | __call__ | HTTP POST /chat/stream -> 200 | 1234.5ms | 2048 bytes | client=127.0.0.1 | len=120 | rid=ab12cd34
```

字段：

| 字段 | 说明 |
|---|---|
| `asctime` | 本地时间戳（秒级） |
| `levelname` | INFO / WARNING / ERROR / CRITICAL |
| `pid` | 进程号 |
| `name` | logger 名称，如 `mes.server`、`mes.http`、`mes.api` |
| `filename:lineno` | 实际打日志的代码文件和行号 |
| `funcName` | 实际函数名 |
| `message` | 日志正文；异常时后面跟完整 traceback |

## 会记录什么

- **启动过程**：进程启动、日志系统、服务/路径配置、路由数量、技能清单、主代理装配、
  数据库配置（不含口令）、SQLite 服务库、调度器、SPA 挂载、Uvicorn 监听。
- **数据库**：
  - SQL Server 连接开始/成功/失败、driver（pyodbc/pymssql）、server/database/user、
    timeout、连接耗时；
  - 每条只读 SQL 的开始、结束、返回行数、列数、是否截断、耗时、SQL 预览；
  - SQL 被守卫拒绝、未配置数据库、SQL 被禁用、CSV 导出路径/字节数；
  - `/health?deep=1` 的数据库连通性探测结果；
  - SQLite 服务库路径、表数/索引数、WAL、busy_timeout。
- **技能执行**：技能名、脚本、参数预览、超时、退出码、耗时、stderr 尾部。
- **接口调用**：每个 HTTP 请求的方法、路径、脱敏 query、状态码、耗时、响应字节、客户端、`X-Request-Id`。
- **异常**：
  - 未捕获异常（全局异常处理器）带完整 traceback；
  - 业务 `ApiError` / 参数校验 / HTTP 异常按状态码记录 WARNING/ERROR；
  - 现有 `except ... logger.warning(...)` 通过 `ExceptionContextFilter` 自动补当前异常堆栈；
  - 线程/进程/asyncio 未处理异常由全局钩子记录。

## 不记录什么

- **不记录请求体**（用户问题、SQL、上传内容）；
- query 中 `token/password/api_key/key/secret/authorization` 等参数值打码为 `***`；
- `httpx` 的 INFO 请求日志被压到 WARNING，避免完整 URL 中的 token 泄露。

## 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `MES_LOG_LEVEL` | `INFO` | 日志级别 |
| `MES_LOG_DIR` | `log` | 日志目录（相对项目根） |

## 常见排查

```bash
# 实时看接口与异常
tail -f log/$(date +%Y%m%d).log

# 只看错误及堆栈
grep -n -A 30 'ERROR\|CRITICAL' log/$(date +%Y%m%d).log

# 看某个请求（响应头 X-Request-Id 里的值）
grep 'rid=ab12cd34' log/$(date +%Y%m%d).log
```
