# TDengine taosAdapter 安全配置

本目录新增 `taosadapter.toml`，用于关闭 taosAdapter 的调试接口和通配符 CORS。

## 配置效果

配置挂载到容器 `/etc/taos/taosadapter.toml` 后：

| 配置项 | 效果 |
|---|---|
| `debug = false` | `/debug/pprof/` 返回 404，Go pprof 调试信息不再暴露 |
| `cors.allowAllOrigins = false` | 不再下发 `Access-Control-Allow-Origin: *`；带外部 Origin 的跨域请求会被拒绝 |
| `monitor.disable = true` | 关闭监控采集 |
| `prometheus.enable = false` | 关闭 Prometheus 协议插件 |

应用使用的 `POST /rest/sql` 和健康检查 `GET /-/ping` 不受影响。

## 部署方式

当前启动脚本没有改动，部署时需要把配置文件挂载进 TDengine 容器。例如在启动参数中增加：

```bash
-v /path/to/tdengine/taosadapter.toml:/etc/taos/taosadapter.toml:ro
```

修改后需要重建 TDengine 容器才能生效，宿主数据目录保持不变。

## 验证

```bash
# pprof 应返回 404
curl -s -o /dev/null -w '%{http_code}\n' http://10.120.35.182:6041/debug/pprof/

# 不应再出现通配符 CORS
curl -sI -H 'Origin: http://evil.example' http://10.120.35.182:6041/ \
  | grep -i access-control-allow-origin || echo 'no wildcard CORS'

# 业务接口仍需正常
curl -u root:taosdata -d 'show databases' http://10.120.35.182:6041/rest/sql

# 健康检查仍需正常
curl -s -o /dev/null -w '%{http_code}\n' http://10.120.35.182:6041/-/ping
```

## 说明

- 根路径 `/` 本身不提供业务页面，返回 404。
- 该版本的 taosAdapter 会始终注册 `/metrics`，`prometheus.enable = false` 不能关闭该端点；如要求 `/metrics` 也返回 404，需要由前置反向代理拦截或限制访问来源。
- 本次只新增配置文件和说明，不修改 `run_tdengine_data2.sh`，也不改变端口和 HTTPS 配置。
