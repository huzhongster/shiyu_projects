# -*- coding: utf-8 -*-
"""core —— 江淮 S800 multi-agent 服务的运行时内核。

模块清单（按装配顺序）：

    paths.py           项目路径与下载白名单的单一真相源（**必须最先导入**）
    app_runtime.py     运行期符号容器（替代 sys.modules["server"] 反查）
    config_manager.py  MySQL / InfluxDB / Neo4j 三数据源配置与连接工厂
    app_lifecycle.py   FastAPI 启停钩子 + 建表
    mysql_source.py    MES 事实库只读查询（白名单 + 超时 + 行数上限）
    ts_source.py       InfluxDB 时序取数（RFC3339 窗口 / 生产时段过滤）
    graph_source.py    Neo4j 追溯图谱只读查询（跳数上限 + 写语句拦截）
    samples.py         统计口径层（去重 / 生产日 / 生产时段 / 描述统计）
    llm_runtime.py     DeepSeek 实例 + 中间件
    usage_runtime.py   Token 用量采集中间件
    usage_store.py     用量落库
    skill_bridge.py    技能脚本调用桥（供工具层复用技能 CLI）
"""

__all__ = ["paths", "app_runtime", "config_manager", "app_lifecycle"]
