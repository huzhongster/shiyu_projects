#!/bin/bash
# DeepAgent PLC — 宿主机 nohup 启动 Web API + 前端站点（远程浏览器可直接访问）
# 用法: bash start_web.sh
#
#   前端站点  http://<公网IP>:8001/        （宿主机 nginx → 本机 8000 后端，/dev/ 前缀剥掉后转发）
#   Web API   http://<公网IP>:8000/health  （直连；http://<公网IP>:8000/docs 为接口文档）

cd "$(dirname "$(readlink -f "$0")")" || exit 1
mkdir -p log

PYTHON_BIN="${PYTHON_BIN:-/root/anaconda3/envs/shiyu/bin/python}"
if [ ! -x "$PYTHON_BIN" ]; then
    PYTHON_BIN="python"
fi

# 1) 停止本项目的旧服务（只匹配本目录下的 server.py，避免误杀其它项目）
if [ -f log/web_api.pid ] && kill -0 "$(cat log/web_api.pid)" 2>/dev/null; then
    kill "$(cat log/web_api.pid)" && echo "旧 Web API 已停止 (PID $(cat log/web_api.pid))"
    sleep 2
fi

# 2) 环境变量（.env 里是 docker 服务名，宿主机裸跑需换成 127.0.0.1）
export PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-http://121.196.159.135:8000}"
export PLC_DB_HOST="${PLC_DB_HOST:-127.0.0.1}"
export PLC_DB_PORT="${PLC_DB_PORT:-3306}"
export PLC_DB_USER="${PLC_DB_USER:-root}"
export PLC_DB_PASSWORD="${PLC_DB_PASSWORD:-123456}"
export PLC_DB_NAME="${PLC_DB_NAME:-testdb}"
export INFLUXDB_URL="${INFLUXDB_URL:-http://127.0.0.1:8086}"
export TD_HOST="${TD_HOST:-127.0.0.1}"
export TD_PORT="${TD_PORT:-6041}"
if [ -z "${INFLUXDB_TOKEN:-}" ] && [ -f /opt/influxdb/config/influx-configs ]; then
    export INFLUXDB_TOKEN="$(sed -n 's/^[[:space:]]*token[[:space:]]*=[[:space:]]*"\(.*\)"/\1/p' /opt/influxdb/config/influx-configs | head -1)"
fi
# 已签发 token 继续有效（与早先部署保持一致）
export JWT_SECRET="${JWT_SECRET:-change_me_jwt_secret}"

# 3) nohup 后台启动 Web API（监听 0.0.0.0:8000）
nohup "$PYTHON_BIN" server.py >>log/web_api.log 2>&1 &
API_PID=$!
echo "$API_PID" > log/web_api.pid
echo "Web API 启动中，PID: $API_PID，日志: log/web_api.log"

# 4) 等待健康检查通过
for i in $(seq 1 90); do
    if curl -sf -o /dev/null http://127.0.0.1:8000/health; then
        echo "Web API 就绪: http://121.196.159.135:8000/health"
        break
    fi
    if ! kill -0 "$API_PID" 2>/dev/null; then
        echo "Web API 启动失败，最近日志："
        tail -40 log/web_api.log
        exit 1
    fi
    sleep 2
done

# 5) 前端：宿主机 nginx (8001) 提供已构建站点，并反代 /dev/ → 127.0.0.1:8000
if ! nginx -t >/dev/null 2>&1; then
    echo "nginx 配置有误："
    nginx -t
    exit 1
fi
if [ -f /run/nginx.pid ] && kill -0 "$(cat /run/nginx.pid)" 2>/dev/null; then
    nginx -s reload && echo "nginx 已重载"
else
    nginx && echo "nginx 已启动"
fi

echo ""
echo "前端站点: http://121.196.159.135:8001/"
echo "Web API : http://121.196.159.135:8000/health  |  /docs"
