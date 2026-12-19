#!/bin/bash
# 停线风险监控服务启动脚本（先停止旧进程，再重启服务）
# 用法: bash start_monitor.sh

# 项目目录：定位到脚本所在目录（宿主机与容器内均适用）
cd "$(dirname "$(readlink -f "$0")")"

# 1) 停止已有服务（如存在）
echo "=== 停止旧服务 ==="
if pgrep -f "python server.py" > /dev/null 2>&1; then
    pkill -f "python server.py"
    # 等待旧进程退出、端口释放（最多等 10 秒）
    for i in $(seq 1 10); do
        if ! pgrep -f "python server.py" > /dev/null 2>&1; then
            break
        fi
        sleep 1
    done
    echo "旧服务已停止"
else
    echo "未发现运行中的服务"
fi
echo ""

# 2) 设置环境变量

# 对外公网基础 URL：产物下载/预览链接的 host 固定用公网地址，
# 避免经反向代理/本机转发时链接变成 http://127.0.0.1:8000 导致浏览器不可达
export PUBLIC_BASE_URL="${PUBLIC_BASE_URL:-http://121.196.159.135:8000}"

export SCM_MONITOR_ENABLED=1 
export QUALITY_MONITOR_ENABLED=1
export METRIC_THRESHOLD_MONITOR_ENABLED=1
export DOWNTIME_MONITOR_ENABLED=1
export SMTP_PASSWORD="${SMTP_PASSWORD:-your_smtp_auth_code}"



# 3) 启动新服务
echo "=== 停线监控服务启动 ==="
echo "SMTP 收件人: 747552283@qq.com"
echo "调度间隔: ${DOWNTIME_MONITOR_INTERVAL_SEC:-60}s"
echo ""

# Python 解释器：宿主机用 conda shiyu 环境，容器内（无该路径）回退到系统 python
PYTHON_BIN="${PYTHON_BIN:-/root/anaconda3/envs/shiyu/bin/python}"
if [ ! -x "$PYTHON_BIN" ]; then
    PYTHON_BIN="python"
fi

if [ "${RUN_IN_FOREGROUND:-0}" = "1" ]; then
    # 容器模式：前台运行，保持 PID 1 存活
    echo "前台启动服务（容器模式）: $PYTHON_BIN"
    exec "$PYTHON_BIN" server.py
else
    # 宿主机模式：后台运行
    nohup "$PYTHON_BIN" server.py 1>out.server 2>err.server &
    echo "服务已启动，PID: $!"
fi
