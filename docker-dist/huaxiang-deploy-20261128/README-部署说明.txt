华翔 · 峰梅 MES 数据智能体 —— 离线交付包
生成时间：2026-11-28 16:04:43

一、把这个目录整个拷到目标虚机（例如 /root/huaxiang-mes-agent）
二、目标机执行：
      cd /root/huaxiang-mes-agent
      chmod +x ./*.sh
      ./remote_start_service.sh
三、浏览器访问 http://<虚机IP>:8080/

常见参数：
      HOST_PORT=9000 ./remote_start_service.sh     # 换端口
      DB_PROFILE=production ./remote_start_service.sh   # 连生产库（默认 local）
      ./remote_start_service.sh --load-only        # 只导入镜像
      ./remote_start_service.sh --start-only       # 只启动

数据库环境切换：
  config/db_config.json 里的 profiles 块存了 local / production 两套 server+port，
  用标记位切换，不用改文件：
      DB_PROFILE=production ./remote_start_service.sh
  启动完成会打印「生效数据库：profile=… server=…」，或随时查 /health 的 db 段。

注意：
  * 镜像为 linux/amd64，目标机需 x86_64 + 已安装 Docker 20.10+；
  * ⚠️ 本镜像已内置 config/db_config.json、llm_config.json、notify_config.json，
    里面有真实数据库口令和 LLM api-key；镜像 tar.gz 不加密，任何人拿到都能读出，
    请走内网 / 加密介质流转，勿上传公网网盘或代码仓库；
  * 目标机上的 config/ 以只读卷挂载，会覆盖镜像内的同名文件，改配置只需改这里再重启；
  * 数据库（SQL Server）不在容器内，虚机需能访问 config/db_config.json 里的地址。
