# -*- coding: utf-8 -*-
"""
P2 解析器自动化编排（Orchestrator）
=====================================
将感知 → 复用判定 → 代码生成 → 沙箱验证 → 技能固化 → 注册，串成一条
端到端流水线，作为数据源注册冷路径的核心入口。

    profile_asset → registry.resolve → [复用] 直接返回
                                       ↓ 未命中
                       generate_parser_code → validate_generated_code
                                       ↓ 失败 & 重试
                                  带反馈重新生成
                                       ↓ 通过
                  materialize_parser_skill → registry.register

对结构化资产，走 onboard_structured_asset 旁路：直接按资产类型固化调用型 Skill。
"""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass, field

from parsers.asset_profiler import profile_asset, AssetProfile
from parsers.code_generator import generate_parser_code
from parsers.code_sandbox import validate_generated_code, ValidationResult
from parsers.skill_materializer import (
    build_skill_name,
    materialize_parser_skill,
    materialize_structured_skill,
    MaterializedSkill,
)
from parsers.parser_skill_registry import (
    ParserSkillRecord,
    get_parser_skill_registry,
)

logger = logging.getLogger("deepagent_plc.parsers.orchestrator")


@dataclass
class OnboardResult:
    """注册接入结果。"""
    success: bool
    reused: bool = False
    skill_name: str = ""
    skill_dir: str = ""
    fingerprint: str = ""
    attempts: int = 0
    reason: str = ""
    metrics: dict = field(default_factory=dict)
    validation: ValidationResult | None = None


def _extract_field_names(records: list[dict] | None) -> list[str]:
    """从验证样例记录中归纳字段名（用于 SKILL.md 输出表）。"""
    if not records:
        return ["timestamp", "level", "message"]
    keys: list[str] = []
    for r in records[:20]:
        for k in r.keys():
            if k not in keys:
                keys.append(k)
    return keys or ["timestamp", "level", "message"]


def onboard_raw_asset(
    *,
    tenant_id: str,
    source_id: str,
    path: str,
    business_domain: str = "",
    file_glob: str = "*.log",
    recursive: bool = False,
    max_retries: int = 3,
    llm=None,
    overwrite: bool = False,
) -> OnboardResult:
    """接入一个 raw 文件/目录数据源，自动生成并固化解析技能。

    Args:
        tenant_id: 租户 ID
        source_id: 数据源 ID
        path: 文件或目录路径
        business_domain: 业务域（用于命名/描述）
        file_glob: 目录模式下文件匹配
        recursive: 目录是否递归
        max_retries: 代码生成最大重试次数（带反馈）
        llm: 可注入 LLM（测试用）
        overwrite: 强制重新生成（忽略复用）

    Returns:
        OnboardResult
    """
    registry = get_parser_skill_registry()

    # ① 感知
    try:
        profile: AssetProfile = profile_asset(path, file_glob=file_glob, recursive=recursive)
    except (FileNotFoundError, NotADirectoryError) as exc:
        logger.error("P2 资产感知失败 | path=%s error=%s", path, exc)
        return OnboardResult(success=False, reason=f"感知失败: {exc}")

    logger.info(
        "P2 资产感知完成 | path=%s 类型=%s 文件数=%d 行数=%d 编码=%s fingerprint=%s",
        profile.root_path, profile.asset_kind, profile.file_count,
        profile.line_count_estimate, profile.encoding_guess, profile.fingerprint[:32],
    )

    # ② 复用判定
    if not overwrite:
        hit = registry.resolve(tenant_id, profile.root_path, profile.fingerprint)
        if hit:
            logger.info(
                "P2 复用已有解析技能 | tenant=%s skill=%s fingerprint=%s",
                tenant_id, hit.skill_name, hit.fingerprint[:32],
            )
            return OnboardResult(
                success=True,
                reused=True,
                skill_name=hit.skill_name,
                skill_dir=hit.skill_dir,
                fingerprint=hit.fingerprint,
                reason="复用已有解析技能",
            )

    # 选定验证用样本文件（目录取第一个，文件取自身）
    sample_file = profile.sample_files[0] if profile.sample_files else profile.root_path
    sample_line_count = max(len(profile.sample_lines), 1)

    # ③④ 生成 + 验证（带反馈重试）
    feedback: str | None = None
    last_validation: ValidationResult | None = None
    final_code = ""

    for attempt in range(1, max_retries + 1):
        logger.info("P2 生成+验证 第 %d/%d 次尝试", attempt, max_retries)
        gen = generate_parser_code(profile, retry_feedback=feedback, llm=llm)
        if not gen.code.strip():
            logger.warning("LLM 未返回任何代码，准备重试")
            feedback = "上一轮未返回任何代码，请输出完整脚本。"
            continue

        validation = validate_generated_code(
            gen.code,
            sample_path=sample_file,
            sample_line_count=sample_line_count,
            entrypoint="parse_file",
        )
        last_validation = validation

        if validation.passed:
            final_code = gen.code
            logger.info("P2 解析代码验证通过（第 %d/%d 次尝试）", attempt, max_retries)
            break

        # 组装反馈用于下一轮
        feedback = validation.reason
        if validation.stderr:
            feedback += f"\nstderr:\n{validation.stderr[:1000]}"
        logger.warning("P2 第 %d 次验证失败 | reason=%s", attempt, validation.reason)

    if not final_code:
        return OnboardResult(
            success=False,
            attempts=max_retries,
            reason=(last_validation.reason if last_validation else "代码生成失败"),
            validation=last_validation,
        )

    # ⑤ 固化技能
    skill_name = build_skill_name(tenant_id, business_domain, source_id)
    field_names = _extract_field_names(last_validation.records if last_validation else None)

    skill: MaterializedSkill = materialize_parser_skill(
        skill_name=skill_name,
        parser_code=final_code,
        tenant_id=tenant_id,
        business_domain=business_domain,
        source_dir=profile.root_path,
        fingerprint=profile.fingerprint,
        sample_fields=field_names,
        file_patterns=profile.file_name_patterns,
        encoding=profile.encoding_guess,
        overwrite=overwrite,
    )

    # ⑥ 注册
    registry.register(ParserSkillRecord(
        tenant_id=tenant_id,
        source_id=source_id,
        skill_name=skill.skill_name,
        skill_dir=skill.skill_dir,
        fingerprint=profile.fingerprint,
        source_path=profile.root_path,
        business_domain=business_domain,
        encoding=profile.encoding_guess,
        created_at=datetime.datetime.now().isoformat(timespec="seconds"),
    ))

    return OnboardResult(
        success=True,
        reused=False,
        skill_name=skill.skill_name,
        skill_dir=skill.skill_dir,
        fingerprint=profile.fingerprint,
        attempts=attempt,
        reason="生成并固化解析技能成功",
        metrics=(last_validation.metrics if last_validation else {}),
        validation=last_validation,
    )


def onboard_structured_asset(
    *,
    tenant_id: str,
    source_id: str,
    source_type: str,
    schema_summary: str = "（待发现）",
    overwrite: bool = False,
) -> OnboardResult:
    """接入结构化资产（DB/API/Mongo），固化调用型 Skill（无需生成解析代码）。"""
    from parsers.skill_materializer import _slugify  # 复用 slug 规则

    skill_name = f"query-{_slugify(tenant_id)}-{_slugify(source_id)}"
    skill = materialize_structured_skill(
        skill_name=skill_name,
        tenant_id=tenant_id,
        source_type=source_type,
        source_id=source_id,
        schema_summary=schema_summary,
        overwrite=overwrite,
    )
    return OnboardResult(
        success=True,
        reused=skill.reused,
        skill_name=skill.skill_name,
        skill_dir=skill.skill_dir,
        reason="结构化资产调用型技能已就绪",
    )


# 结构化资产类型集合（其余按 raw 处理）
_STRUCTURED_TYPES = {"mysql", "postgresql", "mongodb", "api", "opcua"}


def onboard_data_source(
    *,
    tenant_id: str,
    source_id: str,
    source_type: str,
    path: str = "",
    business_domain: str = "",
    file_glob: str = "*.log",
    recursive: bool = False,
    schema_summary: str = "（待发现）",
    llm=None,
    overwrite: bool = False,
) -> OnboardResult:
    """统一接入入口：按 source_type 分流 raw / 结构化资产。"""
    if source_type in _STRUCTURED_TYPES:
        return onboard_structured_asset(
            tenant_id=tenant_id,
            source_id=source_id,
            source_type=source_type,
            schema_summary=schema_summary,
            overwrite=overwrite,
        )
    # file 或其它视为 raw
    return onboard_raw_asset(
        tenant_id=tenant_id,
        source_id=source_id,
        path=path,
        business_domain=business_domain,
        file_glob=file_glob,
        recursive=recursive,
        llm=llm,
        overwrite=overwrite,
    )
