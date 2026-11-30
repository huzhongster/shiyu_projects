# -*- coding: utf-8 -*-
"""core — 跨模块公共层（路径、配置、运行期、LLM、取数、产物、用量）。

与 deepagent_plc/core 同构，逐模块对应：

    paths.py             路径与下载白名单常量
    config_manager.py    MySQL 连接配置与工厂
    app_runtime.py       运行期符号解析器（组合根共享槽位）
    app_lifecycle.py     建表初始化与生命周期注册
    llm_runtime.py       LLM 配置、ChatOpenAI 实例、模型侧中间件
    skill_bridge.py      技能层桥接（skills/*/scripts 子进程 + JSON）
    ts_source.py         时序取数 seam（唯一 Flux 出口）
    samples.py           样本管线（冻结裁剪 / 去重 / 长读数 cap）
    artifacts.py         工具输出解析、产物收集、工作区指令
    attachments.py       会话附件索引（上传 / 归属 / 清理）
    pdf.py               报告 PDF 转换引擎探测与降级
    usage_runtime.py     token 用量采集与收尾
    usage_tracker.py     请求级用量上下文与中间件
    usage_store.py       用量明细与日聚合 DAO
    ai_efficiency.py     AI 人效价值计算
"""
