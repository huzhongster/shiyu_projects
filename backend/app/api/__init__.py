"""HTTP 接口层（控制器）。

约定：控制器只做三件事 —— 取上下文、校验权限、调用服务方法。
业务规则一律留在 :mod:`app.services`，数据访问一律留在 :mod:`app.repositories`。
"""
