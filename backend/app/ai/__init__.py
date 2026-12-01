"""AI 智能问数（NL2SQL）语义层。

模块划分：

* :mod:`app.ai.schema_card` —— 卡片数据结构与基线加载
* :mod:`app.ai.card_assembler` —— 基线 + 行业包 + 租户差量的三层装配
* :mod:`app.ai.router` —— 表级召回（把 128 张表收敛到 3~6 张）
* :mod:`app.ai.prompt` —— 分段渲染提示词，静态段在前以命中前缀缓存
* :mod:`app.ai.sql_guard` —— sqlglot AST 校验、租户注入与 ``cf_*`` 虚拟列重写

设计约束（勿改）：

1. **基线卡片只在编译期生成**（``tools/build_schema_card.py``），
   绝不在请求路径、应用启动或定时任务里跑 —— 生成要扫全表做 ``SELECT DISTINCT`` 采样；
2. **绝不为每个租户落一份完整卡片**，只存差量（``term_alias`` / ``custom_field`` /
   ``tenant_feature`` / ``config_override``），运行期在内存里装配；
3. 卡片版本必须进入语义缓存 key，否则改了别名仍会返回旧 SQL。
"""

from __future__ import annotations

__all__ = ["__version__"]

#: 卡片结构版本。字段结构变化时 +1，会让所有租户装配缓存自动失效。
__version__ = "1.0.0"
