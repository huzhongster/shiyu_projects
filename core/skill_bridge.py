# -*- coding: utf-8 -*-
"""core.skill_bridge —— 技能发现与技能脚本调用桥。

``skills/`` 目录下每个子目录是一个技能：

    skills/
      _shared/                ← 公共库（jac_*.py），**不是**技能，无 SKILL.md
      jac-mysql-skill/
        SKILL.md              ← YAML frontmatter + 口径说明 + 命令示例
        scripts/main.py       ← 可执行 CLI（统一 --json 输出）

本模块做两件事：

1. **发现**：扫描 ``skills/*/SKILL.md``，解析 frontmatter，产出 ``{name, description,
   has_script, entry}`` 清单。注意主 Agent 的技能渐进披露由
   ``deepagents`` 的 ``SkillsMiddleware`` 负责（它读的是同一批文件），本模块只是给
   ``run_skill`` 工具和 ``/health`` 用的**轻量索引**，不参与提示词拼装。
2. **执行**：以子进程方式运行技能脚本，解析其 ``--json`` 输出。用子进程而不是
   import，是因为技能脚本本身是给人和 Agent 双用的 CLI，必须能独立跑通；
   走子进程才能保证"Agent 能做的 == 人能做的"。

错误一律转成结构化信封（``ok=false`` + ``kind`` + ``hint``），**不向上抛裸异常**：
工具返回值是喂给模型的输入，栈回溯对模型没有信息量，只会浪费 token。
"""
from __future__ import annotations

import json
import logging
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.paths import PROJECT_ROOT, SKILL_BASE_DIR

logger = logging.getLogger("jac_s800.skill_bridge")

# 与 skills/_shared/check_skills.py 保持一致的排除清单
EXCLUDED_DIRS = {"_shared", "__pycache__", "log", "logs", "node_modules", ".git"}
SKILL_FILE = "SKILL.md"
DEFAULT_TIMEOUT = 180
_MAX_OUTPUT_CHARS = 20_000


@dataclass
class SkillInfo:
    """一个技能的静态信息。"""

    name: str
    description: str
    path: Path
    entry: Path | None = None
    allowed_tools: list[str] = field(default_factory=list)
    frontmatter_error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "dir": str(self.path.relative_to(PROJECT_ROOT)) if self.path.is_relative_to(PROJECT_ROOT) else str(self.path),
            "entry": str(self.entry.relative_to(PROJECT_ROOT)) if self.entry and self.entry.is_relative_to(PROJECT_ROOT) else (str(self.entry) if self.entry else ""),
            "allowed_tools": self.allowed_tools,
            "frontmatter_error": self.frontmatter_error,
        }


# ── frontmatter 解析 ──
_FM_RE = None


def _frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    """解析 SKILL.md 的 YAML frontmatter，返回 ``(meta, error)``。"""
    global _FM_RE
    if _FM_RE is None:
        import re

        _FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:  # noqa: BLE001
        return {}, f"读取失败: {e}"

    m = _FM_RE.match(text)
    if not m:
        return {}, "缺少 YAML frontmatter（文件必须以 --- 开头）"
    try:
        import yaml

        meta = yaml.safe_load(m.group(1)) or {}
    except Exception as e:  # noqa: BLE001
        return {}, f"frontmatter 解析失败: {e}"
    if not isinstance(meta, dict):
        return {}, "frontmatter 不是映射结构"
    return meta, ""


def _find_entry(skill_dir: Path) -> Path | None:
    """定位技能的主脚本（约定优先，其次"目录里只有一个 .py"）。"""
    for cand in (
        skill_dir / "scripts" / "main.py",
        skill_dir / "main.py",
        skill_dir / "scripts" / "query.py",
    ):
        if cand.is_file():
            return cand
    for sub in (skill_dir / "scripts", skill_dir):
        if not sub.is_dir():
            continue
        pys = sorted(p for p in sub.glob("*.py") if p.name != "__init__.py")
        if len(pys) == 1:
            return pys[0]
    return None


def discover_skills() -> list[SkillInfo]:
    """扫描 ``skills/`` 目录，返回全部技能信息（按名称排序）。"""
    out: list[SkillInfo] = []
    if not SKILL_BASE_DIR.is_dir():
        logger.warning("技能目录不存在：%s", SKILL_BASE_DIR)
        return out

    for d in sorted(SKILL_BASE_DIR.iterdir()):
        if not d.is_dir() or d.name in EXCLUDED_DIRS or d.name.startswith("."):
            continue
        md = d / SKILL_FILE
        if not md.is_file():
            continue
        meta, err = _frontmatter(md)
        allowed_raw = meta.get("allowed-tools") or ""
        allowed = allowed_raw.split() if isinstance(allowed_raw, str) else list(allowed_raw or [])
        out.append(
            SkillInfo(
                name=str(meta.get("name") or d.name),
                description=str(meta.get("description") or ""),
                path=d,
                entry=_find_entry(d),
                allowed_tools=[str(a) for a in allowed],
                frontmatter_error=err,
            )
        )
    return out


# 进程内索引（技能是开发期产物，运行期不变；改了技能需重启服务）
_INDEX: list[SkillInfo] | None = None


def skill_index(*, refresh: bool = False) -> list[SkillInfo]:
    """技能索引单例。"""
    global _INDEX
    if _INDEX is None or refresh:
        _INDEX = discover_skills()
        logger.info("技能索引已加载 | n=%d | %s", len(_INDEX), [s.name for s in _INDEX])
    return _INDEX


def get_skill(name: str) -> SkillInfo | None:
    """按名称取技能。"""
    for s in skill_index():
        if s.name == name:
            return s
    return None


def list_skills() -> list[dict[str, Any]]:
    """技能清单（供工具与 /health 使用）。"""
    return [s.as_dict() for s in skill_index()]


# ── 脚本执行 ──
def _envelope(**kw: Any) -> dict[str, Any]:
    return kw


def _looks_like_json(text: str) -> bool:
    t = text.lstrip()
    return t.startswith("{") or t.startswith("[")


def run_script(
    skill: str,
    args: str | list[str] | None = None,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    force_json: bool = True,
) -> dict[str, Any]:
    """运行技能脚本并返回信封结果。

    Args:
        skill: 技能目录名（如 ``jac-mysql-skill``）。
        args: 传给脚本的参数（字符串会按 shell 规则切分）。
        timeout: 超时秒数。
        force_json: 是否自动追加 ``--json``（脚本不认识该参数时会自动重试）。
    """
    info = get_skill(skill)
    if info is None:
        return _envelope(
            ok=False, kind="unknown_skill",
            error=f"未找到技能 '{skill}'",
            hint=f"可用技能：{', '.join(s.name for s in skill_index()) or '（空）'}",
        )
    if info.entry is None:
        return _envelope(
            ok=False, kind="no_script",
            error=f"技能 '{skill}' 没有可执行脚本",
            hint=f"该技能仅供 read_file 阅读口径（{SKILL_FILE}），不含 CLI。",
        )

    if isinstance(args, str):
        try:
            argv = shlex.split(args)
        except ValueError as e:  # 引号不配对
            return _envelope(ok=False, kind="bad_input", error=f"参数切分失败: {e}")
    elif args is None:
        argv = []
    else:
        argv = [str(a) for a in args]

    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    # 让脚本无论被谁调用都能定位项目根与公共库
    env.setdefault("JAC_PROJECT_ROOT", str(PROJECT_ROOT))
    env["PATH"] = f"{Path(sys.executable).resolve().parent}{os.pathsep}{env.get('PATH', '')}"

    def _invoke(extra: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            [sys.executable, str(info.entry), *argv, *extra],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )

    payload_extra = ["--json"] if force_json and "--json" not in argv else []
    try:
        proc = _invoke(payload_extra)
        # 脚本不支持 --json 时 argparse 会以 exit 2 报 unrecognized arguments
        if force_json and payload_extra and proc.returncode == 2 and "unrecognized arguments" in (proc.stderr or ""):
            proc = _invoke([])
    except subprocess.TimeoutExpired:
        return _envelope(
            ok=False, kind="timeout",
            error=f"技能 '{skill}' 执行超时（>{timeout}s）",
            hint="缩小时间范围或减少数据量后重试。",
        )
    except OSError as e:  # 解释器缺失等
        return _envelope(ok=False, kind="exec_error", error=f"无法启动脚本: {e}")

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    base = {
        "skill": skill,
        "entry": str(info.entry.relative_to(PROJECT_ROOT)) if info.entry.is_relative_to(PROJECT_ROOT) else str(info.entry),
        "exit_code": proc.returncode,
    }

    if stdout and _looks_like_json(stdout):
        try:
            parsed = json.loads(stdout)
            if isinstance(parsed, dict):
                return {**base, **parsed, "ok": bool(parsed.get("ok", proc.returncode == 0))}
            return {**base, "ok": proc.returncode == 0, "data": parsed}
        except json.JSONDecodeError:
            pass  # 落到文本分支

    if proc.returncode != 0:
        return _envelope(
            **base, ok=False, kind="skill_failed",
            error=(stderr or stdout or "脚本无输出")[:_MAX_OUTPUT_CHARS],
            hint="该技能执行失败；请检查参数或改用其它工具取数。",
        )

    text = stdout[:_MAX_OUTPUT_CHARS]
    if len(stdout) > _MAX_OUTPUT_CHARS:
        text += f"\n…（输出已截断，原长 {len(stdout)} 字符）"
    return {**base, "ok": True, "text": text, "stderr": stderr[:2000] if stderr else ""}


__all__ = [
    "EXCLUDED_DIRS",
    "SkillInfo",
    "discover_skills",
    "get_skill",
    "list_skills",
    "run_script",
    "skill_index",
]
