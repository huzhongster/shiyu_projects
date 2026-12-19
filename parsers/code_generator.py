# -*- coding: utf-8 -*-
"""
解析代码生成（CodeGen）
========================
P2 路线的生成阶段。基于 AssetProfile 的样本与结构特征，调用 LLM 生成
完整可执行的 Python 解析脚本（实现 parse_file / parse_directory 契约）。

设计要点：
  - 独立构造 LLM 客户端（不依赖 server 运行态），便于在注册冷路径调用
  - 支持重试反馈：将沙箱失败原因/错误样本回灌给 LLM 重新生成
  - 输出清洗：剥离 markdown 代码围栏，仅保留纯 Python 源码
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from prompts import load_prompt

logger = logging.getLogger("deepagent_plc.parsers.codegen")

_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "llm_config.json"


@dataclass
class CodeGenResult:
    """代码生成结果。"""
    code: str
    raw_response: str = ""


def _load_llm_config() -> dict:
    cfg: dict = {}
    if _CONFIG_PATH.exists():
        try:
            cfg = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            logger.warning("llm_config.json 解析失败")

    # 环境变量覆盖（Docker/云部署无需改动镜像内配置文件）
    _env_overrides = {
        "model": "LLM_MODEL",
        "base_url": "LLM_BASE_URL",
        "api_key": "LLM_API_KEY",
        "temperature": "LLM_TEMPERATURE",
        "max_tokens": "LLM_MAX_TOKENS",
    }
    for _key, _env in _env_overrides.items():
        _val = os.environ.get(_env)
        if not _val:
            continue
        if _key in ("temperature", "max_tokens"):
            try:
                cfg[_key] = float(_val) if _key == "temperature" else int(_val)
            except ValueError:
                logger.warning("LLM 环境变量 %s 值非法，忽略: %s", _env, _val)
        else:
            cfg[_key] = _val
    return cfg


def _build_llm():
    """构造一个低温度 ChatOpenAI 用于代码生成。"""
    from langchain_openai import ChatOpenAI

    cfg = _load_llm_config()
    return ChatOpenAI(  # type: ignore[call-arg]
        model=cfg.get("model", "claude-sonnet-4-5"),
        api_key=cfg.get("api_key", "sk-placeholder"),
        base_url=cfg.get("base_url", "https://api.deepseek.com/v1"),
        temperature=0.0,  # 代码生成需要确定性
        max_tokens=cfg.get("max_tokens", 4096),
        extra_body={"thinking": {"type": "disabled"}},
    )


def _strip_code_fences(text: str) -> str:
    """剥离 markdown 代码围栏，返回纯 Python 源码。"""
    text = text.strip()
    # ```python ... ```  或  ``` ... ```
    fence = re.match(r"^```[a-zA-Z]*\n(.*)\n```$", text, re.DOTALL)
    if fence:
        return fence.group(1).strip()
    # 去掉零散的起止围栏
    text = re.sub(r"^```[a-zA-Z]*\n", "", text)
    text = re.sub(r"\n```$", "", text)
    return text.strip()


def _build_user_message(profile, retry_feedback: str | None = None) -> str:
    """组装传给 LLM 的输入信息（资产特征 + 样本 + 可选重试反馈）。"""
    samples = "\n".join(f"  {ln}" for ln in profile.sample_lines[:60])
    patterns = ", ".join(profile.file_name_patterns) or "未识别"

    msg = f"""## 资产信息

- 资产类型: {profile.asset_kind}
- 路径: {profile.root_path}
- 文件数: {profile.file_count}
- 编码提示: {profile.encoding_guess}
- 文件命名规律: {patterns}
- 估算行数: {profile.line_count_estimate}

## 分层抽样日志样本（共 {len(profile.sample_lines)} 行）

```
{samples}
```

请生成满足契约的完整 Python 解析脚本。"""

    if retry_feedback:
        msg += f"""

## 上一次生成的代码验证失败，请修正

失败原因 / 错误信息：
{retry_feedback}

请针对上述失败原因修正代码后重新输出完整脚本。"""
    return msg


def generate_parser_code(
    profile,
    retry_feedback: str | None = None,
    llm=None,
) -> CodeGenResult:
    """调用 LLM 生成解析代码。

    Args:
        profile: AssetProfile（来自 asset_profiler）
        retry_feedback: 上一轮验证失败信息（用于带反馈重试）
        llm: 可注入的 LLM 实例（测试时可传 mock）

    Returns:
        CodeGenResult（code 为清洗后的纯 Python 源码）
    """
    system_prompt = load_prompt("code_generator_prompt.md")
    user_message = _build_user_message(profile, retry_feedback)

    logger.info(
        "LLM 代码生成开始 | 资产=%s 文件数=%d 样本行=%d 反馈=%s",
        profile.asset_kind, profile.file_count,
        len(profile.sample_lines),
        "是" if retry_feedback else "否",
    )
    logger.debug("  system_prompt 长度=%d chars, user_message 长度=%d chars",
                len(system_prompt), len(user_message))

    import time
    t0 = time.monotonic()
    client = llm or _build_llm()
    response = client.invoke([
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ])
    elapsed = time.monotonic() - t0

    raw = response.content if hasattr(response, "content") else str(response)
    code = _strip_code_fences(raw)

    logger.info(
        "LLM 代码生成完成 | 耗时=%.1fs 原始响应=%d chars 清洗后代码=%d chars (%d 行)",
        elapsed, len(raw), len(code), code.count('\n') + 1,
    )
    return CodeGenResult(code=code, raw_response=raw)
