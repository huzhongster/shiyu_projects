#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Database config for analysis skills.
数据库连接统一由 core.config_manager 管理（消除重复 DB_CONFIG）。
"""
import sys
import os

# 确保项目根目录在 sys.path 中，以便导入 core.config_manager
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from core.config_manager import get_connection


VISION_STATIONS = [
    ("V11-基准拍照", "V12-偏移拍照"),
    ("V21-基准拍照", "V22-偏移拍照"),
    ("V31-基准拍照", "V32-偏移拍照"),
    ("V41-基准拍照", "V42-偏移拍照"),
    ("V51-基准拍照", "V52-偏移拍照"),
    ("V61-基准拍照", "V62-偏移拍照"),
    ("V71-基准拍照", "V72-偏移拍照"),
    ("V81-基准拍照", "V82-偏移拍照"),
    ("A11-基准拍照", "A12-偏移拍照"),
]

SCAN_STATIONS = ["S11-扫码工站", "S12-扫码工站"]
