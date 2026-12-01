"""语义层（编译期输入）。

这里的内容只在跑 ``python -m tools.build_schema_card`` 时被读取，
运行期一律读 ``app/ai/schema_card.json``（编译产物），不再碰 YAML。

* ``tables.yaml``  —— 可问数表白名单、中文名、别名、字段标签、枚举中文、单位
* ``joins.yaml``   —— 表之间怎么关联（含「一对多会翻倍」的提示）
* ``metrics.yaml`` —— 指标口径与统计约定（计数口径、时间列、注意事项）
* ``patch.py``     —— 生成器用的语义/标签修正规则

改了这些文件必须重新生成卡片，否则 CI 的 ``--check`` 会红。
"""
