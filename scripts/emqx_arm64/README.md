# EMQX ARM64 离线部署 + MQTT 数据采集套件

面向**麒麟 V10 (aarch64)** / 任意 Linux 的 EMQX 一键交付脚本，包含：

| 脚本 | 作用 |
| --- | --- |
| `01_pull_emqx_arm64.sh` | 从 `docker.1panel.live` 拉取 arm64 镜像（**实时进度**），校验架构，导出并压缩成 `dist/emqx-<版本>-arm64.tar.gz` + `.sha256` |
| `02_start_emqx.sh` | 加载离线包（如未加载）、启动 / 停止 / 重启 / 查看 EMQX 容器 |
| `mqtt_dump_consumer.py` | 订阅全部 topic，**打印每条消息**并写入 `.jsonl` + `.log` 文件 |
| `03_start_consumer.sh` | 后台常驻启动消费者（nohup + PID + 日志），支持 stop / status / tail |

---

## 快速开始（3 步）

```bash
cd scripts/emqx_arm64

# 1) 拉镜像 + 压缩成离线包（生成 dist/emqx-6.3.3-arm64.tar.gz）
./01_pull_emqx_arm64.sh

# 2) 启动 EMQX
./02_start_emqx.sh up

# 3) 后台启动消费者，把收到的所有消息打印并落盘
./03_start_consumer.sh start
```

查看实时数据：

```bash
./03_start_consumer.sh tail              # 跟踪消费者输出
./03_start_consumer.sh status            # 进程 + 落盘文件 + 最近统计
tail -f runtime/mqtt_dump/*.log          # 人读日志
```

停止：

```bash
./03_start_consumer.sh stop
./02_start_emqx.sh down
```

---

## 麒麟 ARM 离线部署流程

目标机（无外网）只需 `01` 产出的压缩包：

```bash
# 在能上网的机器上
./01_pull_emqx_arm64.sh                    # 产出 dist/emqx-6.3.3-arm64.tar.gz

# 拷到麒麟 ARM 机器
scp dist/emqx-6.3.3-arm64.tar.gz* user@kylin-host:/opt/emqx_deploy/

# 在麒麟上（与本目录脚本一起拷过去）
gunzip -c emqx-6.3.3-arm64.tar.gz | docker load     # 或直接执行 ./02_start_emqx.sh up（会自动加载）
./02_start_emqx.sh up
./03_start_consumer.sh start
```

校验压缩包完整性：

```bash
sha256sum -c emqx-6.3.3-arm64.tar.gz.sha256
```

---

## 01_pull_emqx_arm64.sh

```bash
./01_pull_emqx_arm64.sh --help
./01_pull_emqx_arm64.sh --version 6.3.3            # 指定版本（默认 6.3.3，是当前支持 arm64 的最新版）
./01_pull_emqx_arm64.sh --resolve-only             # 只打印各镜像源的 arm64 digest，不拉取
./01_pull_emqx_arm64.sh --registry docker.m.daocloud.io   # 换镜像源
./01_pull_emqx_arm64.sh --force                    # 本地已有镜像时强制重拉
./01_pull_emqx_arm64.sh --no-progress              # 关闭实时进度条（适合写 CI 日志）
```

要点：

- **实时进度**：脚本在非交互环境下自动用 `script -qec` 伪造 TTY，让 `docker pull` 的分层进度条正常输出；重试/失败会逐层显示。
- **镜像源**：默认 `docker.1panel.live`，失败自动回退 `docker.m.daocloud.io`、`docker.1ms.run`。
- **架构坑**：`docker pull --platform linux/arm64` 在本网络下会抓到 4KB 的 attestation 空壳（`Architecture=""`）。脚本改为先 `docker manifest inspect --verbose` 解析出真正的 `linux/arm64` digest，再**按 digest 拉取**，最后 `docker tag` 成 `emqx/emqx:6.3.3-arm64`。
- **产出**：`dist/emqx-6.3.3-arm64.tar.gz`（约 143MB）、`.sha256`。默认删除中间 `.tar`，`--keep-tar` 可保留。

---

## 02_start_emqx.sh

```bash
./02_start_emqx.sh up                 # 启动（缺镜像自动从 dist/ 加载）
./02_start_emqx.sh status             # 容器 / 端口 / 镜像架构 / 节点
./02_start_emqx.sh logs               # 看日志（--follow 持续跟踪）
./02_start_emqx.sh verify             # MQTT 收发回环自检
./02_start_emqx.sh restart
./02_start_emqx.sh down               # 停止并删容器（保留数据卷）
./02_start_emqx.sh down --purge       # 连数据卷一起删
```

常用参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--name` | `emqx` | 容器名（数据卷前缀默认跟随它） |
| `--mqtt-port` | `1883` | 宿主机 MQTT 端口 |
| `--dash-port` | `18083` | 宿主机 Dashboard 端口 |
| `--arch` | `auto` | 目标镜像架构；x86 上用 qemu 试跑 arm64 时写 `arm64` |
| `--bind-dir` | 空 | 用宿主机目录替代命名卷做持久化 |
| `--wait` | `90` | 就绪等待秒数（0=不等） |
| `--tar` | 自动找 | 指定离线包路径 |

启动后：

- MQTT：`mqtt://<服务器IP>:1883`
- Dashboard：`http://<服务器IP>:18083`，默认 `admin / public`（首次登录强制改密）
- 容器带 `--restart unless-stopped`，服务器重启后自动拉起

> 就绪判断不只看端口：脚本会在端口开放后再做一次 MQTT `CONNECT` + `SUBACK` 握手，避免 qemu / 慢盘下"端口通了但 ERTS 还没起完"的误判。

---

## mqtt_dump_consumer.py

订阅全部 topic，把每条消息**打印到控制台**，同时写入两个文件：

| 文件 | 内容 |
| --- | --- |
| `runtime/mqtt_dump/<时间戳>.jsonl` | 一行一条 JSON：`ts/ts_epoch/seq/topic/qos/retain/dup/size/utf8/truncated/payload`，可直接入库或喂给分析脚本 |
| `runtime/mqtt_dump/<时间戳>.log` | 人读格式，JSON 载荷自动缩进，非文本载荷转 base64 |

直接运行：

```bash
/root/anaconda3/envs/shiyu/bin/python mqtt_dump_consumer.py -H 127.0.0.1 -p 1883
```

常用参数：

```bash
-t, --topic          订阅主题，可重复，默认 #（全部）
-q, --qos            订阅 QoS，默认 0
-o, --out-file       固定输出文件名（不加时间戳）
-d, --out-dir        落盘目录，默认 ./runtime/mqtt_dump
-n, --max-messages   收满 N 条退出（默认 0=常驻）
--duration           运行 N 秒后退出
--merge              jsonl 与 log 合并成一个文件
--compact            不缩进 JSON
--max-payload        单条载荷最大保存字节（默认 1MB，超出截断并标记）
--stats-interval     统计打印间隔秒数（默认 30）
--mqtt-v311          强制 MQTT 3.1.1（默认 MQTT 5）
-u / -P              用户名 / 密码
--no-color           关闭 ANSI 颜色
```

### 关于 `#` 被拒绝

EMQX 6.x 默认 `acl.conf` 里有：

```erlang
{deny, all, subscribe, ["$SYS/#", {eq, "#"}, {eq, "+/#"}]}.
```

即**拒绝订阅字面量 `#` 和 `+/#`**（其它主题都放行）。消费者遇到这种情况会自动降级补订：

```
#  →  +/#  →  +  →  +/+/#
```

其中 `+`（单层主题）与 `+/+/#`（两层及以上）合起来可覆盖全部业务主题，所以**无需改 EMQX 配置也能收全量数据**。

若你希望直接用 `#`，可在 EMQX 关闭 authorization 或把该客户端加入 ACL 白名单。

---

## 03_start_consumer.sh

```bash
./03_start_consumer.sh start                     # 后台启动
./03_start_consumer.sh start -t 'foam_line/#'    # 只订阅某类主题
./03_start_consumer.sh start -H 10.0.0.5 -u user -P pass
./03_start_consumer.sh start -n 100              # 收满 100 条自动退出
./03_start_consumer.sh start -f                  # 前台运行（直接看实时输出）
./03_start_consumer.sh status
./03_start_consumer.sh tail
./03_start_consumer.sh stop
./03_start_consumer.sh restart
./03_start_consumer.sh list                      # 历史落盘文件
./03_start_consumer.sh --install                 # 缺 paho-mqtt 时自动 pip 安装
```

运行时文件：

```
runtime/consumer.pid     进程号
runtime/consumer.out     nohup 捕获的 stdout/stderr（含周期统计）
runtime/mqtt_dump/       数据落盘
```

Python 解释器自动探测顺序：`/root/anaconda3/envs/shiyu/bin/python` → `python3` → `python`，选第一个能 `import paho.mqtt` 的。

---

## 常见问题

**1. `docker manifest inspect` 报 context deadline exceeded**
Docker Hub 直连不通，属正常现象。脚本已默认走镜像加速源；如需换源用 `--registry`。

**2. 拉下来只有 4KB / `Architecture` 为空**
抓到了 attestation 空壳，脚本会自动按 digest 重拉并二次校验（架构不符或体积 < 10MB 直接报错退出）。

**3. 消费者起来了但一条消息都没有**
先确认生产者真的在发：

```bash
./03_start_consumer.sh status                       # 看订阅是否被拒绝
docker logs --tail 50 emqx                          # 看 broker 侧
```

再确认 topic 通配符对得上（`foam_line/#` 匹配 `foam_line/HK1/pouring`）。

**4. 18083 打不开**
检查宿主机防火墙 / 云安全组是否放行；容器内端口固定是 `1883` / `18083`，只映射宿主机侧可改。

**5. `emqx ctl` 报 `no vm.*.args config file found`**
旧版 EMQX 4.x 的 CLI 差异，仅影响 `02_start_emqx.sh status` 里的节点信息展示，不影响功能。
