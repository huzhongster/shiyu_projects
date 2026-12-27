# -*- coding: utf-8 -*-
"""core —— 江淮 S800 multi-agent 服务的运行时内核。

模块清单（按装配顺序）：

    paths.py           项目路径与下载白名单的单一真相源（**必须最先导入**）
    app_runtime.py     运行期符号容器（替代 sys.modules["server"] 反查）
    config_manager.py  MySQL / 归档 MySQL / TDengine / Neo4j 配置与连接工厂
    app_lifecycle.py   FastAPI 启停钩子 + 建表
    cache.py           进程内 TTL 缓存（``@ttl_cache``）
    chat_runtime.py    Agent 运行期原语（对话链路单一真相源）
    llm_runtime.py     DeepSeek 实例 + 中间件
    skill_bridge.py    技能发现与技能脚本调用桥（供工具层复用技能 CLI）
    tool_guard.py      工具调用预算与重复调用熔断中间件
    text_sanitize.py   清除模型正文里泄漏的原生工具调用标记
    locale.py          请求级语言上下文（中 / 英）
    doc_parse.py       附件解析（PDF / Word / Excel / 图片 → 文本 + 表格）
    attachment_runtime.py  附件落盘、校验、寻址与清理
    mm_runtime.py      图片多模态理解运行时
    scheduler.py       巡检后台调度器（APScheduler 3.x）
    api_errors.py      业务错误码与用户可读提示
"""

__all__ = ["paths", "app_runtime", "config_manager", "app_lifecycle"]
