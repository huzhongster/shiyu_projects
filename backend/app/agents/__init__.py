"""Agent 市场运行时（AI 原生能力层）。

目录职责：

=================================  ==========================================
``capability``                     探测 ``deepagents`` 是否可用（**绝不抛异常**）
``registry``                      6 个 Agent 的静态定义（卡片元数据 + 路由键）
``context``                        Agent 运行上下文（会话 / 租户 / 权限 / 会话线程）
``prompts/``                       系统提示词（``.md``，带 ``{{占位符}}``）
``subagents/``                     子代理定义（``SubAgent`` TypedDict，只有三段文本）
``skills/<name>/SKILL.md``         技能文档（渐进式披露，由 SDK 侧扫描与索引）
``tools/``                         工具实现（进程内调用服务层，**不给 shell**）
``runtime/``                       图构建、模型适配、事件流与执行器
=================================  ==========================================

设计红线（与参考工程 ``deepagent_plc`` 的差异）：

1. **不注册任何 shell / 代码执行工具**。我们的 Agent 跑在多租户单进程里，
   ``tenant_id`` 与权限在 ``ContextVar`` 上；子进程拿不到上下文，且命令注入
   是真实风险。技能里的脚本要被执行时，由 :mod:`app.agents.tools` 以**受控
   的 Python 函数**形式注册，入参与出参都过服务层校验。
2. **写操作走 HITL**。派工、下发、关闭工单这类动作在 ``interrupt_on`` 里声明，
   由人在前端点确认后才继续，绝不让模型直接落库。
3. **降级要静音**。``deepagents`` 或大模型没装/没配时，``/agents/status``
   返回 ``available=false`` 与原因，页面显示引导文案；**不允许 import 期崩溃**。
"""

from __future__ import annotations

from pathlib import Path

#: ``app/agents`` 目录绝对路径 —— 技能库与提示词库的根，也是
#: ``FilesystemBackend(root_dir=..., virtual_mode=True)`` 的根。
AGENTS_DIR: Path = Path(__file__).resolve().parent

__all__ = ["AGENTS_DIR", "capability", "context", "registry", "runtime"]

