#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备文档管理 — 配置加载模块

从 config/device_doc_config.json 加载配置，提供单例 DeviceDocConfig，
自动解析路径（相对于项目根目录），并创建必要的目录。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# 项目根目录 (deepagent_plc/)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CONFIG_DIR = _PROJECT_ROOT / "config"


class DeviceDocConfig:
    """设备文档 RAG 知识库配置单例"""

    _instance: "DeviceDocConfig | None" = None

    def __init__(self, config_path: str | Path | None = None):
        if config_path is None:
            config_path = _CONFIG_DIR / "device_doc_config.json"
        self._config_path = Path(config_path)
        self._data: dict = {}
        self._load()

    @classmethod
    def get_instance(cls) -> "DeviceDocConfig":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _load(self):
        if self._config_path.exists():
            with open(self._config_path, "r", encoding="utf-8") as f:
                self._data = json.load(f)
            logger.info("设备文档配置加载成功: %s", self._config_path)
        else:
            logger.warning("设备文档配置文件不存在: %s，使用默认值", self._config_path)
            self._data = {}

    # ── 路径属性（绝对路径）──

    @property
    def DOC_STORAGE_DIR(self) -> Path:
        p = self._data.get("doc_storage_dir", "data/documents")
        return (_PROJECT_ROOT / p).resolve()

    @property
    def WHOOSH_INDEX_DIR(self) -> Path:
        p = self._data.get("whoosh_index_dir", "data/documents/whoosh_index")
        return (_PROJECT_ROOT / p).resolve()

    @property
    def VECTOR_DB_DIR(self) -> Path:
        p = self._data.get("vector_db_dir", "data/documents")
        return (_PROJECT_ROOT / p).resolve()

    @property
    def VECTOR_DB_PATH(self) -> Path:
        return self.VECTOR_DB_DIR / "vectors.db"

    @property
    def PPOCR_MODEL_DIR(self) -> Path:
        p = self._data.get("ppocr_model_dir", "static/ppocr-v5")
        return (_PROJECT_ROOT / p).resolve()

    @property
    def EMBEDDING_MODEL(self) -> str:
        return self._data.get("embedding_model", "default")

    @property
    def EMBEDDING_DIM(self) -> int:
        return int(self._data.get("embedding_dim", 4096))

    @property
    def SUPPORTED_FORMATS(self) -> list[str]:
        return self._data.get("supported_formats", [".pdf", ".txt", ".docx", ".xlsx"])

    @property
    def CHUNK_SIZE(self) -> int:
        return int(self._data.get("chunk_size", 3000))

    @property
    def CHUNK_OVERLAP(self) -> int:
        return int(self._data.get("chunk_overlap", 300))

    @property
    def SUMMARY_MAX_WORKERS(self) -> int:
        return int(self._data.get("summary_max_workers", 50))

    @property
    def SUMMARY_PROMPT_TEMPLATE(self) -> str:
        return self._data.get("summary_prompt_template", "")

    # ── 便捷方法 ──

    def ensure_directories(self):
        """确保所有需要的目录存在"""
        dirs = [
            self.DOC_STORAGE_DIR,
            self.DOC_STORAGE_DIR / "pages",
            self.WHOOSH_INDEX_DIR,
            self.VECTOR_DB_DIR,
        ]
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)
            logger.debug("目录已就绪: %s", d)

    def __repr__(self) -> str:
        return (
            f"DeviceDocConfig(\n"
            f"  doc_storage={self.DOC_STORAGE_DIR}\n"
            f"  whoosh_index={self.WHOOSH_INDEX_DIR}\n"
            f"  vector_db={self.VECTOR_DB_PATH}\n"
            f"  ppocr_model={self.PPOCR_MODEL_DIR}\n"
            f"  embedding_dim={self.EMBEDDING_DIM}\n"
            f"  chunk_size={self.CHUNK_SIZE}\n"
            f")"
        )


# 模块级便捷引用
device_doc_config = DeviceDocConfig.get_instance()
