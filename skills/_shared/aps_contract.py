#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
APS 中间产物契约 (L4 编排层 — 解耦核心)
=========================================
5 个 APS 技能 (需求预测→产能仿真→计划优化→风险校验→动态重排) 之间
**不直接互相 import**，仅通过标准化 JSON 产物通信，实现闭环但低耦合。

统一约定：
  - 存放目录：log/output/aps/
  - 命名规则：{stage}_{customer}_{YYYYMMDD}.json
  - 结构：{ "meta": {...}, "payload": {...} }
  - 下游技能读取上游 artifact 的「虚拟路径」(repo-root-relative，前导 /)。

每个 artifact 的 meta 记录 upstream_ref，形成可追溯的闭环链路：
  forecast → capacity_load → plan → risk → reschedule
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

# ── 阶段码 (与 5 个技能一一对应) ──
STAGE_FORECAST = "forecast"          # Skill1 中长期需求预测
STAGE_CAPACITY = "capacity_load"     # Skill2 产能负荷仿真
STAGE_PLAN = "plan"                  # Skill3 多约束计划优化
STAGE_RISK = "risk"                  # Skill4 计划冲突风险检测
STAGE_RESCHEDULE = "reschedule"      # Skill5 动态滚动重排
STAGE_MONITOR = "downtime_risk"      # Skill6 停线风险实时监控

VALID_STAGES = {
    STAGE_FORECAST,
    STAGE_CAPACITY,
    STAGE_PLAN,
    STAGE_RISK,
    STAGE_RESCHEDULE,
    STAGE_MONITOR,
}

# 闭环链路：每个阶段声明其直接上游 (用于校验 upstream_ref 完整性)
STAGE_UPSTREAM = {
    STAGE_FORECAST: [],
    STAGE_CAPACITY: [STAGE_FORECAST],
    STAGE_PLAN: [STAGE_CAPACITY],
    STAGE_RISK: [STAGE_PLAN],
    STAGE_RESCHEDULE: [STAGE_PLAN],
    STAGE_MONITOR: [],  # 监控哨兵，无上游依赖；产物供人工重排决策参考
}

# ── 产物根目录 (物理路径 & 虚拟路径) ──
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ARTIFACT_DIR = os.path.join(_PROJECT_ROOT, "log", "output", "aps")
# 虚拟路径前缀：repo-root-relative，供 agent 在下游步骤传递
_VIRTUAL_PREFIX = "/log/output/aps"


def _today() -> str:
    return datetime.now().strftime("%Y%m%d")


def artifact_filename(stage: str, customer: str, date: str | None = None) -> str:
    """构造标准 artifact 文件名：{stage}_{customer}_{YYYYMMDD}.json"""
    date = date or _today()
    return f"{stage}_{customer}_{date}.json"


def physical_path(stage: str, customer: str, date: str | None = None) -> str:
    """artifact 的物理绝对路径。"""
    return os.path.join(ARTIFACT_DIR, artifact_filename(stage, customer, date))


def virtual_path(stage: str, customer: str, date: str | None = None) -> str:
    """artifact 的虚拟路径 (repo-root-relative，前导 /)，用于跨步骤传递。"""
    return f"{_VIRTUAL_PREFIX}/{artifact_filename(stage, customer, date)}"


def _to_physical(path: str) -> str:
    """把虚拟路径 (/deepagent_plc/...) 归一化为物理绝对路径；物理路径原样返回。"""
    if not path:
        return path
    if path.startswith(_VIRTUAL_PREFIX):
        rel = path[len(_VIRTUAL_PREFIX) :].lstrip("/")
        return os.path.join(ARTIFACT_DIR, rel)
    # 兼容 /deepagent_plc/xxx 这类其它虚拟路径
    if path.startswith("/deepagent_plc/"):
        rel = path[len("/deepagent_plc/") :]
        return os.path.join(_PROJECT_ROOT, rel)
    return path


def write_artifact(
    stage: str,
    customer: str,
    payload: dict[str, Any],
    upstream_ref: list[str] | None = None,
    date: str | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> str:
    """写入一个 APS 中间产物，返回其虚拟路径 (供下游/客户端引用)。

    Args:
        stage: 阶段码 (见 VALID_STAGES)。
        customer: 客户标识 (APS_REGISTRY 的 key)。
        payload: 该阶段的业务数据。
        upstream_ref: 上游 artifact 的虚拟路径列表 (可追溯闭环链路)。
        date: 业务日期 YYYYMMDD，默认今天。
        extra_meta: 附加 meta 字段 (如算法参数、模型版本)。

    Returns:
        写入文件的虚拟路径字符串。
    """
    if stage not in VALID_STAGES:
        raise ValueError(f"未知阶段码 '{stage}'，合法值：{sorted(VALID_STAGES)}")

    meta: dict[str, Any] = {
        "customer": customer,
        "stage": stage,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "date": date or _today(),
        "upstream_ref": upstream_ref or [],
    }
    if extra_meta:
        meta.update(extra_meta)

    doc = {"meta": meta, "payload": payload}

    os.makedirs(ARTIFACT_DIR, exist_ok=True)
    phys = physical_path(stage, customer, date)
    with open(phys, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2, default=str)

    return virtual_path(stage, customer, date)


def read_artifact(path: str) -> dict[str, Any]:
    """读取一个 APS 中间产物 (接受虚拟路径或物理路径)，返回 {meta, payload}。"""
    phys = _to_physical(path)
    if not os.path.exists(phys):
        raise FileNotFoundError(f"APS 产物不存在：{path} (解析为 {phys})")
    with open(phys, "r", encoding="utf-8") as f:
        return json.load(f)


def read_payload(path: str) -> dict[str, Any]:
    """便捷读取：只取 payload 部分。"""
    return read_artifact(path).get("payload", {})


def load_upstream(stage: str, customer: str, date: str | None = None) -> dict[str, Any]:
    """按约定命名自动加载某阶段所有直接上游的 payload。

    Returns:
        dict: {upstream_stage: payload}，缺失的上游会抛 FileNotFoundError。
    """
    result: dict[str, Any] = {}
    for up in STAGE_UPSTREAM.get(stage, []):
        result[up] = read_payload(virtual_path(up, customer, date))
    return result
