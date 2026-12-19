# -*- coding: utf-8 -*-
"""
device_alarm 包：设备指标阈值告警
==================================
L1 数据层：
  threshold_models.py  三张表 DDL 与初始化
  threshold_repo.py    规则/运行态/事件的参数化 CRUD
  metric_reader.py     InfluxDB 时序取值（复用 SeatDeviceQuery）
"""
