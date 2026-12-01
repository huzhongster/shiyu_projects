"""每章一个截图 spec 模块（ch01 … ch21、apx*）。

模块必须导出：

* ``CHAPTER`` —— 章号目录名，如 ``ch07``
* ``TITLE``   —— 章节标题（写进汇总表）
* ``ROLE``    —— 用哪个演示账号截图（``admin`` / ``planner`` / ``worker`` …）
* ``run(ctx)`` —— 用 :class:`capture.common.Capture` 走一遍界面并 ``ctx.shot(...)``

写 spec 的三条纪律：

1. 只描述界面上**真的存在**的操作：先跑一遍页面确认按钮文案，再写 spec。
2. 图片名用中文章节语言，读者看文件名就知道图里是什么。
3. 需要"干净数据"的章节配合 ``runner.py --reseed`` 重放，不要手工改库。
"""
