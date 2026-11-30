# -*- coding: utf-8 -*-
"""技能（Skill）发现与执行桥。

技能是「纯文本 SOP + 可选 CLI 脚本」的组合：

* ``skills/<name>/SKILL.md`` —— YAML frontmatter（``name`` / ``description`` /
  ``entry``）+ 正文 SOP；
* ``skills/<name>/scripts/*.py`` —— 可选，纯标准库、输出 markdown 到 stdout。

本模块职责：
1. 扫描并解析技能清单（``discover_skills``）；
2. 生成给系统提示词用的精简目录（``skill_index``）；
3. 以子进程方式执行技能脚本（``run_skill``），把所有失败模式**收敛成结构化
   envelope**，绝不向上抛异常 —— 模型看到的是「技能执行失败：原因」，而不是
   一次 500。

``run_skill`` 的返回永远包含 ``ok`` 与 ``kind``；前端/测试按 ``kind`` 分支即可：

==================  ====================================================
kind                含义
==================  ====================================================
``ok``              脚本以 0 退出
``unknown_skill``   技能名不存在
``no_script``       技能声明了 entry 但文件不存在
``guidance_only``   技能没有脚本（纯 SOP），只能按文档指导模型，不能执行
``bad_input``       参数非法（非字符串、含 NUL 等）
``timeout``         超过 ``timeout_s``
``exec_error``      子进程无法启动（解释器/权限问题）
``skill_failed``    脚本以非 0 退出
==================  ====================================================
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import paths

logger = logging.getLogger("mes.skill")

__all__ = [
    "Skill",
    "discover_skills",
    "skill_index",
    "get_skill",
    "run_skill",
    "SKILL_TIMEOUT_S",
]

#: 单个技能脚本的默认超时（秒）。MES 字典生成大 SQL 也就几百毫秒。
SKILL_TIMEOUT_S = 60
_MAX_OUTPUT = 60_000

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass
class Skill:
    name: str
    description: str
    directory: Path
    entry: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def skill_md(self) -> Path:
        return self.directory / "SKILL.md"

    @property
    def script_path(self) -> Path | None:
        if not self.entry:
            return None
        candidate = (self.directory / self.entry).resolve()
        try:
            candidate.relative_to(self.directory.resolve())
        except ValueError:
            return None  # entry 越界，按无脚本处理
        return candidate

    @property
    def has_script(self) -> bool:
        path = self.script_path
        return path is not None and path.is_file()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "directory": str(self.directory.relative_to(paths.PROJECT_ROOT))
            if self.directory.is_relative_to(paths.PROJECT_ROOT)
            else str(self.directory),
            "entry": self.entry,
            "has_script": self.has_script,
        }


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    block, body = match.group(1), text[match.end():]
    meta: dict[str, Any] = {}
    key: str | None = None
    for raw in block.splitlines():
        if not raw.strip():
            continue
        if raw[:1] in " \t" and key:
            # 折叠续行（description 常写成多行）
            joiner = "" if meta[key].endswith("\n") else " "
            meta[key] = f"{meta[key]}{joiner}{raw.strip()}"
            continue
        if ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        key = key.strip()
        value = value.strip()
        if value[:1] in {'"', "'"} and value[-1:] == value[:1] and len(value) > 1:
            value = value[1:-1]
        if value.lower() in {"true", "false"}:
            meta[key] = value.lower() == "true"
        else:
            meta[key] = value
    return meta, body


def _guess_entry(directory: Path, name: str) -> str:
    """无 ``entry`` 声明时的兜底：``scripts/<name 短名>.py`` 或唯一脚本。"""
    scripts = directory / "scripts"
    if not scripts.is_dir():
        return ""
    short = name.split("-")[-1]
    for candidate in (f"{short}.py", "main.py", "cli.py"):
        if (scripts / candidate).is_file():
            return f"scripts/{candidate}"
    found = sorted(p.name for p in scripts.glob("*.py") if not p.name.startswith("_"))
    return f"scripts/{found[0]}" if len(found) == 1 else ""


def discover_skills(base_dir: Path | None = None) -> list[Skill]:
    """扫描技能目录，按名称排序返回。解析失败的目录直接跳过（不中断服务）。"""
    root = Path(base_dir or paths.SKILL_BASE_DIR)
    if not root.is_dir():
        return []
    skills: list[Skill] = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.name.startswith(("_", ".")):
            continue
        skill_md = directory / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            meta, _ = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
        except OSError:
            continue
        name = str(meta.get("name") or directory.name).strip()
        entry = str(meta.get("entry") or "").strip() or _guess_entry(directory, name)
        skills.append(
            Skill(
                name=name,
                description=" ".join(str(meta.get("description") or "").split()),
                directory=directory,
                entry=entry,
                meta=meta,
            )
        )
    return skills


_CACHE: dict[str, Any] = {"key": None, "skills": []}


def _skills() -> list[Skill]:
    root = paths.SKILL_BASE_DIR
    try:
        stamp = (root.stat().st_mtime_ns, sum(p.stat().st_mtime_ns for p in root.glob("*/SKILL.md")))
    except OSError:
        stamp = None
    if _CACHE["key"] != stamp:
        _CACHE["skills"] = discover_skills()
        _CACHE["key"] = stamp
    return _CACHE["skills"]


def get_skill(name: str) -> Skill | None:
    target = (name or "").strip().lower()
    for skill in _skills():
        if skill.name.lower() == target:
            return skill
    # 容忍省略 ``fmg-mes-`` 前缀的写法
    for skill in _skills():
        if skill.name.lower().endswith(f"-{target}"):
            return skill
    return None


def skill_index(*, with_script_flag: bool = True) -> str:
    """系统提示词里的技能目录（一行一个，控制 token）。"""
    lines = []
    for skill in _skills():
        flag = " [可执行]" if skill.has_script else ""
        suffix = flag if with_script_flag else ""
        lines.append(f"- `{skill.name}`{suffix}：{skill.description}")
    return "\n".join(lines)


def _coerce_args(args: Iterable[Any] | str | None) -> list[str]:
    if args is None:
        return []
    if isinstance(args, str):
        return [args]
    result = []
    for item in args:
        if isinstance(item, (list, tuple)):
            result.extend(str(x) for x in item)
        else:
            result.append(str(item))
    return result


def _guidance_text(skill: "Skill", limit: int = 14_000) -> str:
    """取出 SKILL.md 的正文（去掉 YAML frontmatter）供纯 SOP 技能下发。

    纯文档技能没有脚本，唯一可交付物就是这段 SOP。截断到 ``limit`` 字符，
    避免一次把 20 KB 的文档灌进上下文。
    """
    try:
        text = skill.skill_md.read_text(encoding="utf-8")
    except OSError:
        return ""
    match = _FRONTMATTER_RE.match(text)
    body = text[match.end():] if match else text
    body = body.strip()
    if len(body) <= limit:
        return body
    return body[:limit] + f"\n\n…（SOP 已截断，完整内容见 skills/{skill.name}/SKILL.md）"


def _envelope(kind: str, skill: Any = None, **extra: Any) -> dict[str, Any]:
    payload = {
        "ok": kind == "ok",
        "kind": kind,
        "skill": getattr(skill, "name", skill) if skill is not None else None,
        "args": extra.pop("args", []),
        "returncode": extra.pop("returncode", None),
        "stdout": extra.pop("stdout", ""),
        "stderr": extra.pop("stderr", ""),
        "duration_ms": extra.pop("duration_ms", 0),
        "message": extra.pop("message", ""),
    }
    payload.update(extra)
    return payload


def run_skill(
    skill_name: str,
    args: Iterable[Any] | str | None = None,
    *,
    timeout_s: int = SKILL_TIMEOUT_S,
    cwd: Path | None = None,
    stdin_text: str | None = None,
) -> dict[str, Any]:
    """执行技能脚本，返回结构化 envelope（见模块 docstring）。

    ``stdin_text`` 会原文写进子进程标准输入 —— 部分技能（如
    ``fmg-mes-sql-review``）既接受文件也接受 stdin。
    """
    argv = _coerce_args(args)
    if any("\x00" in item for item in argv):
        logger.warning("技能执行失败 | name=%s | reason=参数含 NUL", skill_name)
        return _envelope("bad_input", skill_name, args=argv, message="参数中含 NUL 字符")

    skill = get_skill(skill_name)
    if skill is None:
        logger.warning("技能不存在 | name=%s", skill_name)
        return _envelope(
            "unknown_skill", skill_name, args=argv,
            message=f"未知技能：{skill_name}",
            available=[s.name for s in _skills()],
        )
    if not skill.has_script:
        logger.info("技能无脚本 | name=%s | entry=%s", skill.name, skill.entry)
        return _envelope(
            "no_script" if skill.entry else "guidance_only",
            skill, args=argv,
            guidance=_guidance_text(skill),
            message=(
                f"技能 {skill.name} 声明的入口不存在：{skill.entry}"
                if skill.entry else
                f"技能 {skill.name} 是纯文档型技能，SOP 已随 guidance 返回，请严格按其步骤作答"
            ),
        )

    script = skill.script_path
    assert script is not None
    if not _SAFE_NAME_RE.match(skill.name):
        return _envelope("bad_input", skill, args=argv, message="技能名含非法字符")

    env = os.environ.copy()
    env.setdefault("FMGMES_DICT", str(paths.SKILL_BASE_DIR / "fmg-mes-dict" / "assets" / "data_dict.json"))
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in [str(paths.PROJECT_ROOT), env.get("PYTHONPATH", "")] if p
    )

    arg_preview = " ".join(argv)[:500]
    logger.info(
        "技能执行开始 | name=%s | script=%s | args=%s | timeout=%ss | stdin=%s",
        skill.name, script, arg_preview or "(none)", timeout_s,
        "yes" if stdin_text is not None else "no",
    )
    started = time.monotonic()
    try:
        completed = subprocess.run(
            [sys.executable, str(script), *argv],
            cwd=str(cwd or paths.PROJECT_ROOT),
            env=env,
            input=stdin_text,
            # stdin_text is None 时必须显式断掉继承 —— 否则读 stdin 的技能
            # （如 fmg-mes-sql-review 省略文件参数时）会继承调用方的终端
            # 一直阻塞到 timeout。
            stdin=None if stdin_text is not None else subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.warning(
            "技能执行超时 | name=%s | duration_ms=%s | timeout=%ss | args=%s",
            skill.name, duration_ms, timeout_s, arg_preview or "(none)",
        )
        return _envelope(
            "timeout", skill, args=argv,
            duration_ms=duration_ms,
            stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
            message=f"技能执行超时（{timeout_s}s）",
        )
    except (OSError, ValueError) as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        logger.exception(
            "技能进程启动失败 | name=%s | duration_ms=%s | %s: %s | script=%s",
            skill.name, duration_ms, type(exc).__name__, exc, script,
        )
        return _envelope(
            "exec_error", skill, args=argv,
            duration_ms=duration_ms,
            message=f"无法启动技能进程：{exc}",
        )

    duration_ms = int((time.monotonic() - started) * 1000)
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    if completed.returncode != 0:
        tail = (stderr or "").strip().splitlines()[-1:] or (stdout or "").strip().splitlines()[-1:]
        reason = f"技能以 {completed.returncode} 退出"
        if tail:
            reason = f"{reason}：{tail[0][:200]}"
        if completed.returncode == 2:
            reason = f"{reason}（缺少必需参数时先看 --help）"
        logger.error(
            "技能执行失败 | name=%s | returncode=%s | duration_ms=%s | stderr_tail=%s | args=%s",
            skill.name, completed.returncode, duration_ms,
            (stderr.strip().splitlines()[-1:] or [""])[0][:500], arg_preview or "(none)",
        )
        return _envelope(
            "skill_failed", skill, args=argv, returncode=completed.returncode,
            stdout=stdout[:_MAX_OUTPUT], stderr=stderr[-4000:], duration_ms=duration_ms,
            message=reason,
        )
    logger.info(
        "技能执行完成 | name=%s | duration_ms=%s | stdout_chars=%d | stderr_chars=%d | args=%s",
        skill.name, duration_ms, len(stdout), len(stderr), arg_preview or "(none)",
    )
    return _envelope(
        "ok", skill, args=argv, returncode=0,
        stdout=stdout[:_MAX_OUTPUT], stderr=stderr[-2000:], duration_ms=duration_ms,
        message="ok",
    )
