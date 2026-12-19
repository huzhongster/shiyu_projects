# -*- coding: utf-8 -*-
"""tools.security —— 准入测试 4.1 / 4.3 / 4.4 / 4.7 安全测试脚本包。

子命令脚本：

* ``scan_vuln.py``     4.1 漏洞扫描（SAST / SCA / 配置与密钥扫描）
* ``api_security.py``  4.3 交互式应用安全检查（全接口流量回放 + 注入/越权探测）
* ``pentest.py``       4.4 渗透测试（PTES 七阶段）
* ``pii_check.py``     4.7 个人信息保护静态 + 接口检查
* ``pii_web.mjs``      4.7 水印 / 复制 / 打印 / 截屏限制的前端浏览器验证
"""
