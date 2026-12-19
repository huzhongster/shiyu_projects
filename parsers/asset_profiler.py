# -*- coding: utf-8 -*-
"""
数据资产感知与探索（Perceive）
================================
P2 路线的入口阶段。对注册进来的 raw 文件或目录主动感知：
  - 探测编码（utf-8 / gbk）
  - 统计文件数 / 总大小 / 估算行数
  - 识别文件命名规律（如 log_YYYY-MM-DD.log.N）
  - 分层抽样读取代表性日志行（头部 + 随机 + 长行 + 短行）
  - 计算格式指纹（用于复用判定）

抽样产物 AssetProfile 供 CodeGenAgent 生成解析代码，
指纹供 ParserSkillRegistry 做复用匹配。
"""

from __future__ import annotations

import hashlib
import logging
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("deepagent_plc.parsers.profiler")

_DEFAULT_ENCODINGS = ("utf-8", "gbk", "latin-1")
_DEFAULT_GLOB = "*.log"


@dataclass
class AssetProfile:
    """数据资产感知画像。"""
    asset_kind: str                  # "file" | "directory"
    root_path: str
    file_count: int = 0
    total_size_bytes: int = 0
    encoding_guess: str = "utf-8"
    file_name_patterns: list[str] = field(default_factory=list)
    sample_files: list[str] = field(default_factory=list)
    sample_lines: list[str] = field(default_factory=list)
    line_count_estimate: int = 0
    fingerprint: str = ""
    notes: list[str] = field(default_factory=list)


# ============================================================
# 编码探测
# ============================================================

def detect_encoding(file_path: Path, probe_bytes: int = 8192) -> str:
    """探测文件编码。优先 chardet，回退到逐一尝试解码。"""
    raw = file_path.read_bytes()[:probe_bytes]
    try:
        import chardet  # 可选依赖
        guess = chardet.detect(raw)
        enc = (guess.get("encoding") or "").lower()
        if enc:
            # 规范化常见别名
            if enc in ("gb2312", "gb18030"):
                return "gbk"
            return enc
    except Exception:
        pass
    for enc in _DEFAULT_ENCODINGS:
        try:
            raw.decode(enc)
            return enc
        except (UnicodeDecodeError, LookupError):
            continue
    return "latin-1"


def _safe_read_lines(file_path: Path, encoding: str, max_lines: int) -> list[str]:
    """以指定编码安全读取文件前 max_lines 行（errors=replace 防崩溃）。"""
    lines: list[str] = []
    try:
        with file_path.open("r", encoding=encoding, errors="replace") as fh:
            for i, line in enumerate(fh):
                if i >= max_lines:
                    break
                stripped = line.rstrip("\n")
                if stripped:
                    lines.append(stripped)
    except OSError as exc:
        logger.warning("读取文件失败 %s: %s", file_path, exc)
    return lines


# ============================================================
# 文件命名规律识别
# ============================================================

def detect_name_patterns(file_names: list[str]) -> list[str]:
    """将一组文件名归纳为正则化的命名模式。

    例：log_2026-02-19.log.1 / log_2026-02-20.log.2
        → log_<DATE>.log.<N>
    """
    patterns: set[str] = set()
    for name in file_names:
        p = re.sub(r"\d{4}[-_]\d{1,2}[-_]\d{1,2}", "<DATE>", name)
        p = re.sub(r"\d{2}:\d{2}:\d{2}", "<TIME>", p)
        p = re.sub(r"(?<=\.)\d+$", "<N>", p)
        p = re.sub(r"\d+", "<NUM>", p)
        patterns.add(p)
    return sorted(patterns)


# ============================================================
# 分层抽样
# ============================================================

def stratified_sample(lines: list[str], max_samples: int = 60) -> list[str]:
    """从行集合中分层抽样：头部 + 随机 + 最长 + 最短，去重保序。

    目的：给 LLM 同时呈现典型行、表头、异常长行（多行/堆栈）和短行，
    提升生成解析代码的鲁棒性。
    """
    if len(lines) <= max_samples:
        return lines

    rng = random.Random(42)  # 固定种子保证可复现
    selected: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        if item not in seen:
            seen.add(item)
            selected.append(item)

    head_n = max_samples // 3
    for ln in lines[:head_n]:
        _add(ln)

    by_len = sorted(lines, key=len)
    for ln in by_len[:5]:           # 最短
        _add(ln)
    for ln in by_len[-5:]:          # 最长
        _add(ln)

    remaining = [ln for ln in lines if ln not in seen]
    rng.shuffle(remaining)
    for ln in remaining:
        if len(selected) >= max_samples:
            break
        _add(ln)

    return selected[:max_samples]


# ============================================================
# 格式指纹
# ============================================================

def _structural_signature(line: str) -> str:
    """将一行抽象为结构签名（屏蔽具体值，保留结构特征）。"""
    s = re.sub(r"\d", "0", line)
    s = re.sub(r"[A-Za-z\u4e00-\u9fff]+", "A", s)
    s = re.sub(r"0+", "0", s)
    s = re.sub(r"A+", "A", s)
    return s[:120]


def compute_fingerprint(sample_lines: list[str], top_k: int = 20) -> str:
    """基于样本行的结构签名计算格式指纹哈希。

    相同日志格式（即便目录/具体值不同）应得到相同指纹，从而触发复用。
    """
    sigs = [_structural_signature(ln) for ln in sample_lines[:top_k] if ln]
    sigs.sort()
    blob = "\n".join(sigs)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# ============================================================
# 顶层：感知文件 / 目录
# ============================================================

def profile_file(file_path: str | Path, max_lines: int = 500) -> AssetProfile:
    """感知单个日志文件。"""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"文件不存在或不是文件: {path}")

    encoding = detect_encoding(path)
    lines = _safe_read_lines(path, encoding, max_lines)
    samples = stratified_sample(lines)

    return AssetProfile(
        asset_kind="file",
        root_path=str(path),
        file_count=1,
        total_size_bytes=path.stat().st_size,
        encoding_guess=encoding,
        file_name_patterns=detect_name_patterns([path.name]),
        sample_files=[str(path)],
        sample_lines=samples,
        line_count_estimate=len(lines),
        fingerprint=compute_fingerprint(samples),
        notes=[f"单文件，读取 {len(lines)} 行用于感知"],
    )


def profile_directory(
    dir_path: str | Path,
    file_glob: str = _DEFAULT_GLOB,
    recursive: bool = False,
    max_files: int = 50,
    max_lines_per_file: int = 200,
) -> AssetProfile:
    """感知日志目录：扫描文件、探测编码、分层抽样、归纳命名规律。"""
    root = Path(dir_path)
    if not root.exists() or not root.is_dir():
        raise NotADirectoryError(f"目录不存在或不是目录: {root}")

    matched = sorted(root.rglob(file_glob) if recursive else root.glob(file_glob))
    matched = [p for p in matched if p.is_file()][:max_files]
    if not matched:
        raise FileNotFoundError(f"目录下无匹配 '{file_glob}' 的文件: {root}")

    encoding = detect_encoding(matched[0])
    total_size = sum(p.stat().st_size for p in matched)

    # 从前若干文件采样，避免读取全部
    sample_pool: list[str] = []
    probe_files = matched[: min(5, len(matched))]
    for fp in probe_files:
        sample_pool.extend(_safe_read_lines(fp, encoding, max_lines_per_file))

    samples = stratified_sample(sample_pool)
    name_patterns = detect_name_patterns([p.name for p in matched])

    # 估算总行数（按平均行长粗略外推）
    avg_line_len = (sum(len(l) for l in sample_pool) / len(sample_pool)) if sample_pool else 80
    line_est = int(total_size / max(avg_line_len, 1))

    return AssetProfile(
        asset_kind="directory",
        root_path=str(root),
        file_count=len(matched),
        total_size_bytes=total_size,
        encoding_guess=encoding,
        file_name_patterns=name_patterns,
        sample_files=[str(p) for p in matched[:10]],
        sample_lines=samples,
        line_count_estimate=line_est,
        fingerprint=compute_fingerprint(samples),
        notes=[
            f"目录含 {len(matched)} 个匹配文件，从前 {len(probe_files)} 个文件采样",
            f"命名规律: {', '.join(name_patterns) or '未识别'}",
        ],
    )


def profile_asset(
    path: str | Path,
    file_glob: str = _DEFAULT_GLOB,
    recursive: bool = False,
) -> AssetProfile:
    """统一入口：自动判断文件还是目录并感知。"""
    p = Path(path)
    if p.is_dir():
        return profile_directory(p, file_glob=file_glob, recursive=recursive)
    return profile_file(p)
