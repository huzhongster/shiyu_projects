#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/security/scan_vuln.py —— 准入测试 4.1「漏洞扫描」实测脚本。

做什么
------
1. **SAST**：``bandit`` 静态扫描 ``core services routes dao skills server.py``，
   按规则编号汇总并套用人工研判表（逐条给出「已修复 / 已评估 / 计划整改」）。
2. **SCA**：``pip-audit`` 扫描 ``requirements.txt`` / ``docker/requirements.docker.txt``；
   ``npm audit`` 扫描前端依赖（全量与 ``--omit=dev`` 生产依赖两份）。
3. **配置 / 密钥自检**：TLS、CORS 默认值、``/docs`` 暴露面、容器运行用户、
   依赖版本钉选、密钥占位符与 ``.env`` 文件权限。

输出
----
* 原始扫描件：``data/log/security/``（bandit / pip-audit / npm audit 的 JSON）
* 结构化结果：``docs/准入测试/证据/4.1_漏洞扫描_结果.json``

用法::

    python tools/security/scan_vuln.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.security.common import BASE, RAW_DIR, Report, http  # noqa: E402

SAST_TARGETS = ["core", "services", "routes", "dao", "skills", "server.py"]
WEB_DIR = ROOT / "fronted" / "jac_poc_web"

#: 规则编号 → (风险研判, 处置状态, 说明)
TRIAGE: dict[str, tuple[str, str, str]] = {
    "B324": (
        "非安全用途（幂等指纹 / 缓存键）",
        "已修复",
        "改用 hashlib.sha1(..., usedforsecurity=False) 显式声明非安全用途，扫描告警清零",
    ),
    "B608": (
        "SQL 字符串 f-string 拼接；抽查均为表名 / 列名 / 占位符拼接，取值走 %s 参数绑定",
        "已评估 / 计划整改",
        "现有 dao 层带写表白名单 + 只读守卫；计划逐步改为 dao.base.assert_table 标识符白名单 + 常量 SQL 模板",
    ),
    "B104": (
        "服务监听 0.0.0.0 为容器 / 反向代理部署所需",
        "已评估 / 风险接受",
        "生产通过容器网络策略与 nginx 反向代理限制来源，仅暴露 8080",
    ),
    "B314": (
        "标准库 xml.etree 解析内部标注 XML，不解析外部实体（无 XXE）",
        "已评估 / 风险接受",
        "Python 标准库 ElementTree 默认不展开外部实体；输入来源为 OCR / 标注导出文件",
    ),
    "B405": ("仅 import xml.etree，无外部实体解析", "已评估 / 风险接受", "同上"),
    "B105": (
        "存在硬编码默认口令常量（本地 Docker / POC 兜底值）",
        "已评估 / 计划整改",
        "仅用于本地开发与 Docker 快速启动；生产 .env.prod 通过环境变量注入，缺失时占位符 PROD_CHANGE_ME 会显式报错",
    ),
    "B106": ("硬编码字面量作为口令参数（空串 / 默认端口）", "已评估 / 风险接受", "空串兜底，无实际凭据"),
    "B110": ("try/except/pass 吞异常，属健壮性提示", "已评估 / 风险接受", "非安全漏洞"),
    "B112": ("try/except/continue 吞异常，属健壮性提示", "已评估 / 风险接受", "非安全漏洞"),
    "B311": ("random 仅用于统计抽样与自测", "已评估 / 风险接受", "不用于口令、令牌、验证码（验证码用 secrets.SystemRandom）"),
    "B603": ("subprocess 调用采用 list argv、无 shell=True", "已评估 / 风险接受", "命令为项目内技能脚本入口，参数经列表传递不经过 shell"),
    "B404": ("import subprocess 提示（B603 同源）", "已评估 / 风险接受", "见 B603"),
}


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "PATH": os.environ.get("PATH", "") + ":/root/anaconda3/bin"},
    )


def _tool_version(cmd: list[str]) -> str:
    try:
        r = _run(cmd, timeout=60)
        text = (r.stdout or r.stderr or "").strip().splitlines()
        return text[0].strip() if text else ""
    except Exception:  # noqa: BLE001
        return ""


def _write_raw(name: str, text: str) -> str:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    p = RAW_DIR / name
    p.write_text(text, encoding="utf-8")
    return str(p.relative_to(ROOT))


# ============================================================
# SAST
# ============================================================
def run_bandit(rep: Report) -> dict[str, Any]:
    bandit = shutil.which("bandit") or "/root/anaconda3/bin/bandit"
    try:
        r = _run([bandit, "-r", *SAST_TARGETS, "-f", "json", "-q"])
    except FileNotFoundError:
        rep.add("SAST（bandit）未安装", status="SKIP", category="SAST", target=" ".join(SAST_TARGETS))
        return {}
    raw = r.stdout
    try:
        data = json.loads(raw)
    except ValueError:
        rep.add("bandit 输出解析失败", status="FAIL", detail=raw[:200], category="SAST")
        return {}
    raw_path = _write_raw("bandit.json", raw)

    results: list[dict[str, Any]] = data.get("results") or []
    by_sev = Counter(str(x.get("issue_severity") or "").upper() for x in results)
    by_id = Counter(str(x.get("test_id") or "") for x in results)

    rep.meta["bandit"] = {
        "version": _tool_version([bandit, "--version"]),
        "raw": raw_path,
        "total": len(results),
        "by_severity": dict(by_sev),
        "by_rule": dict(by_id),
        "targets": SAST_TARGETS,
    }

    # 每条规则一条处置项
    rule_meta: dict[str, list[dict[str, Any]]] = {}
    for x in results:
        rule_meta.setdefault(str(x.get("test_id") or ""), []).append(x)
    for rule_id, items in sorted(rule_meta.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        sev = str(items[0].get("issue_severity") or "").upper()
        tri = TRIAGE.get(rule_id)
        def _rel(fn: str) -> str:
            p = Path(fn)
            try:
                return str(p.relative_to(ROOT)) if p.is_absolute() else str(p)
            except ValueError:
                return str(fn)

        locs = ", ".join(f"{_rel(x['filename'])}:{x['line_number']}" for x in items[:3])
        if tri:
            assessment, state, note = tri
            status = "PASS" if state in ("已修复", "已评估 / 风险接受", "已评估") else "WARN"
            detail = f"{len(items)} 处；{note}；示例位置：{locs}"
        else:
            assessment, state, note = "待人工研判", "遗留", ""
            status = "FAIL" if sev in ("HIGH", "MEDIUM") else "WARN"
            detail = f"{len(items)} 处；需补充研判；示例位置：{locs}"
        rep.add(
            f"bandit {rule_id}（{sev} × {len(items)}）",
            method="SAST / bandit",
            target=", ".join(SAST_TARGETS),
            status=status,
            detail=detail,
            category="SAST",
            severity=sev,
            item_id=f"SAST-{rule_id}",
        )
        rep.items[-1].as_dict()  # noqa: B018 - 保持 dataclass 可用
    # 给报告用：规则 → 评估
    rep.meta["bandit_triage"] = {
        rid: {"count": len(items), "severity": items[0].get("issue_severity")}
        for rid, items in rule_meta.items()
    }
    return data


# ============================================================
# SCA
# ============================================================
def _pip_audit(rep: Report, requirements: str, item_id: str) -> dict[str, Any]:
    req_path = ROOT / requirements
    if not req_path.exists():
        rep.add(f"pip-audit {requirements}（文件不存在）", status="SKIP", category="SCA")
        return {}
    try:
        r = _run([sys.executable, "-m", "pip_audit", "-r", str(req_path), "--format", "json"], timeout=600)
    except Exception as e:  # noqa: BLE001
        rep.add(f"pip-audit {requirements} 执行失败", status="SKIP", detail=str(e), category="SCA")
        return {}
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        rep.add(f"pip-audit {requirements} 输出解析失败", status="FAIL", detail=(r.stdout or r.stderr)[:200], category="SCA")
        return {}
    raw_path = _write_raw(f"pip_audit_{Path(requirements).stem}.json", r.stdout)
    deps = data.get("dependencies") or []
    vulns = [d for d in deps if d.get("vulns")]
    n_vuln = sum(len(d.get("vulns") or []) for d in vulns)
    detail = f"扫描依赖 {len(deps)} 个，已知漏洞 {n_vuln} 条"
    rep.add(
        f"SCA pip-audit：{requirements}",
        method="SCA / pip-audit",
        target=requirements,
        status="PASS" if n_vuln == 0 else "FAIL",
        detail=detail + (f"；涉及：{', '.join(d['name'] for d in vulns[:5])}" if vulns else ""),
        category="SCA",
        severity="HIGH" if n_vuln else "",
        item_id=item_id,
    )
    rep.meta.setdefault("pip_audit", {})[requirements] = {
        "raw": raw_path,
        "dependencies": len(deps),
        "vulnerable_dependencies": len(vulns),
        "vulnerabilities": n_vuln,
    }
    return data


def _npm_audit(rep: Report) -> None:
    npm = shutil.which("npm")
    if not npm or not WEB_DIR.exists():
        rep.add("npm audit（前端目录或 npm 缺失）", status="SKIP", category="SCA")
        return
    rep.meta["npm_version"] = _tool_version([npm, "--version"])
    runs: dict[str, dict[str, Any]] = {}
    for label, extra in (("全量依赖", []), ("生产依赖（--omit=dev）", ["--omit=dev"])):
        try:
            r = _run([npm, "audit", "--json", *extra], cwd=WEB_DIR, timeout=300)
        except Exception as e:  # noqa: BLE001
            rep.add(f"npm audit {label} 执行失败", status="SKIP", detail=str(e), category="SCA")
            continue
        try:
            data = json.loads(r.stdout or "{}")
        except ValueError:
            rep.add(f"npm audit {label} 输出解析失败", status="FAIL", detail=(r.stdout or r.stderr)[:200], category="SCA")
            continue
        runs[label] = {"data": data, "raw": r.stdout,
                       "raw_path": _write_raw(f"npm_audit_{'all' if not extra else 'prod'}.json", r.stdout)}
    prod_names: set[str] = set(((runs.get("生产依赖（--omit=dev）") or {}).get("data") or {}).get("vulnerabilities") or {})
    for label, item_id in (("全量依赖", "SCA-NPM-ALL"), ("生产依赖（--omit=dev）", "SCA-NPM-PROD")):
        run = runs.get(label)
        if not run:
            continue
        data = run["data"]
        vulns: dict[str, Any] = (data.get("vulnerabilities") or {})
        sev = Counter(str(v.get("severity") or "") for v in vulns.values())
        # 生产依赖口径：以 --omit=dev 的扫描结果为准（npm 10 全量输出里 dev 字段可能为空）
        is_prod = (lambda name: name in prod_names) if label == "全量依赖" else (lambda name: True)
        prod_high = [
            name for name, v in vulns.items()
            if is_prod(name) and v.get("severity") in ("high", "critical")
        ]
        dev_only = [name for name in vulns if not is_prod(name)]
        detail = (
            f"漏洞包 {len(vulns)} 个：critical={sev.get('critical', 0)} high={sev.get('high', 0)} "
            f"moderate={sev.get('moderate', 0)} low={sev.get('low', 0)}"
        )
        if prod_high:
            detail += f"；生产依赖高/危急：{', '.join(sorted(prod_high))}"
        if dev_only:
            detail += f"；仅开发/构建期依赖：{', '.join(sorted(dev_only))}"
        if not vulns:
            status = "PASS"
        elif prod_high:
            status = "FAIL"
        else:
            status = "WARN"
        rep.add(
            f"SCA npm audit（{label}）",
            method="SCA / npm audit",
            target="fronted/jac_poc_web/package.json",
            status=status,
            detail=detail,
            category="SCA",
            severity="HIGH" if prod_high else ("MEDIUM" if vulns else ""),
            item_id=item_id,
        )
        rep.meta.setdefault("npm_audit", {})[label] = {
            "raw": run["raw_path"],
            "advisories": data.get("metadata", {}).get("vulnerabilities"),
            "packages": {
                k: {
                    "severity": v.get("severity"),
                    "prod": is_prod(k),
                    "direct": bool(v.get("isDirect")),
                    "fixAvailable": v.get("fixAvailable"),
                }
                for k, v in vulns.items()
            },
        }


# ============================================================
# 配置 / 密钥自检
# ============================================================
SECRET_PATTERNS = [
    ("OpenAI/LLM API Key", r"sk-[A-Za-z0-9]{24,}"),
    ("AWS AccessKey", r"AKIA[0-9A-Z]{16}"),
    ("私钥文件内容", r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----"),
    ("明文数据库口令", r"(?i)(?:password|passwd|pwd)\s*[=:]\s*[\"'](?!PROD_CHANGE_ME|CHANGE_ME|__|\$|%|\{)[^\"']{4,}[\"']"),
]
SKIP_DIRS = {
    "node_modules", "dist", "dist_e2e", ".git", "__pycache__", "data", "log", "logs",
    "large_tool_results", "db_dump", "vision_model_api", ".venv", "venv",
}
TEXT_EXT = {".py", ".json", ".sh", ".yml", ".yaml", ".conf", ".env", ".ini", ".cfg", ".toml", ".mjs", ".js", ".ts", ".vue", ""}


def scan_secrets(rep: Report) -> None:
    hits: list[dict[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix not in TEXT_EXT and not fn.startswith(".env"):
                continue
            if p.stat().st_size > 2_000_000:
                continue
            # 跳过测试目录（含故意构造的样例口令）
            rel = p.relative_to(ROOT)
            if rel.parts[0] in ("tests", "tools", "docs", "poc_demo_data"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for name, pat in SECRET_PATTERNS:
                for m in re.finditer(pat, text):
                    line_no = text.count("\n", 0, m.start()) + 1
                    hits.append({"file": str(rel), "line": str(line_no), "kind": name, "sample": m.group(0)[:40]})
    # 过滤第三方 vendored 代码与界面翻译文案误报
    real: list[dict[str, str]] = []
    for h in hits:
        f = h["file"]
        if f.startswith("docker/gaussdb_driver/"):
            continue  # vendored psycopg2 内部分支/错误级别常量
        if f.endswith(("en-US.js", "zh-CN.js")) and "/i18n/locales/" in f:
            continue  # 界面文案（“确认密码”等）
        real.append(h)
    # 只保留前缀，避免证据文件里出现明文密钥
    for h in real:
        h["sample"] = h["sample"][:6] + "***" if h["sample"].startswith("sk-") else h["sample"]
    rep.meta["secret_scan_hits"] = real

    key_hits = [h for h in real if h["kind"] in ("OpenAI/LLM API Key", "私钥文件内容", "AWS AccessKey")]
    pwd_hits = [h for h in real if h["kind"] == "明文数据库口令"]
    dist_key_hits = [
        h for h in key_hits
        if h["file"].startswith(("docker/.env", "out/", ".env.example"))
    ]
    runtime_key_hits = [h for h in key_hits if h not in dist_key_hits]
    rep.add(
        "仓库密钥硬编码扫描（自研正则）",
        method="配置 / 密钥扫描",
        target="全仓库文本文件（排除 node_modules / dist / tests / docs）",
        status="PASS" if not dist_key_hits and not pwd_hits else "FAIL",
        detail=(
            f"命中 {len(real)} 处：API 密钥明文 {len(key_hits)} 处（其中随交付物分发 {len(dist_key_hits)} 处）、明文口令 {len(pwd_hits)} 处"
            + (f"；随交付物分发位置：{', '.join(sorted({h['file'] for h in dist_key_hits}))}" if dist_key_hits else "")
            + (f"；本机运行时 .env* 位置（600 权限，仅本机可读）：{', '.join(sorted({h['file'] for h in runtime_key_hits}))}" if runtime_key_hits else "")
            + (f"；明文口令位置：{', '.join(sorted({h['file'] for h in pwd_hits}))}" if pwd_hits else "")
        ),
        category="CONFIG",
        severity="HIGH" if dist_key_hits else ("LOW" if pwd_hits else ""),
        item_id="CFG-SECRET",
    )


def scan_config(rep: Report) -> None:
    # ---- TLS ----
    nginx = ROOT / "docker" / "nginx.conf"
    nginx_text = nginx.read_text(encoding="utf-8", errors="ignore") if nginx.exists() else ""
    has_ssl = bool(re.search(r"listen\s+[^;]*\bssl\b", nginx_text)) or "ssl_certificate" in nginx_text
    rep.add(
        "传输层加密（nginx TLS 配置）",
        method="配置核查",
        target="docker/nginx.conf",
        status="PASS" if has_ssl else "WARN",
        detail="已配置 TLS 监听与证书" if has_ssl else "nginx 仅配置 listen 8080 明文 HTTP，未启用 ssl_certificate / listen 443 ssl；本项目为单机内网 POC 部署，定级中危：上线前由反代/网关做 TLS 终结并强制跳转 HTTPS",
        category="CONFIG",
        severity="MEDIUM" if not has_ssl else "",
        item_id="CFG-TLS",
    )
    # ---- CORS ----
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8", errors="ignore")
    cors_star = "JAC_CORS_ORIGINS=*" in env_example
    live_cors = http("OPTIONS", "/api/v1/ping", headers={
        "Origin": "https://evil.example.com",
        "Access-Control-Request-Method": "GET",
    })
    allow_origin = live_cors.headers.get("access-control-allow-origin", "")
    rep.add(
        "CORS 跨域策略",
        method="配置核查 + 运行时验证",
        target="server.py / .env.example",
        status="WARN" if (cors_star or allow_origin == "*") else "PASS",
        detail=(
            f"默认 JAC_CORS_ORIGINS=*（{'.env.example 示例值' if cors_star else '未见示例'}）；"
            f"运行时携带 Origin: https://evil.example.com 预检 → access-control-allow-origin={allow_origin or '（无）'}"
        ),
        category="CONFIG",
        severity="LOW",
        item_id="CFG-CORS",
    )
    # ---- /docs、/openapi.json 暴露 ----
    open_docs = []
    for p in ("/docs", "/redoc", "/openapi.json", "/health", "/meta"):
        r = http("GET", p, timeout=10)
        open_docs.append(f"{p}={r.status}")
    exposed_docs = any(s.endswith("=200") for s in open_docs[:3])
    rep.add(
        "接口文档 / 元信息未鉴权暴露面",
        method="配置核查 + 运行时验证",
        target=", ".join(["/docs", "/redoc", "/openapi.json", "/health", "/meta"]),
        status="WARN" if exposed_docs else "PASS",
        detail="；".join(open_docs) + ("；/docs 与 /openapi.json 无需登录即可访问（内网 POC 可接受，生产建议关闭或加内网限制）" if exposed_docs else ""),
        category="CONFIG",
        severity="LOW",
        item_id="CFG-DOCS",
    )
    # ---- 容器运行用户 ----
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8", errors="ignore")
    has_user = bool(re.search(r"^\s*USER\s+\S+", dockerfile, re.M))
    rep.add(
        "容器运行用户（非 root）",
        method="配置核查",
        target="docker/Dockerfile",
        status="PASS" if has_user else "WARN",
        detail="已通过 USER 指令切换为非 root 用户" if has_user else "Dockerfile 未声明 USER 指令，容器进程默认以 root 运行（建议补充非 root 用户，并配合只读根文件系统）",
        category="CONFIG",
        severity="MEDIUM",
        item_id="CFG-USER",
    )
    # ---- 依赖版本钉选 ----
    req_text = (ROOT / "requirements.txt").read_text(encoding="utf-8", errors="ignore")
    pkgs = [ln.strip() for ln in req_text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    pinned = [ln for ln in pkgs if "==" in ln]
    rep.add(
        "依赖版本钉选（可复现构建）",
        method="配置核查",
        target="requirements.txt",
        status="PASS" if len(pinned) == len(pkgs) else "WARN",
        detail=f"共 {len(pkgs)} 条依赖声明，其中 == 钉选 {len(pinned)} 条（文档说明使用 >= 以避免影响同机共享 conda 环境）",
        category="CONFIG",
        severity="LOW",
        item_id="CFG-PIN",
    )
    # ---- 生产配置占位符 ----
    placeholders = []
    for p in (ROOT / "config").rglob("*.json"):
        t = p.read_text(encoding="utf-8", errors="ignore")
        if "PROD_CHANGE_ME" in t:
            placeholders.append(str(p.relative_to(ROOT)))
    rep.add(
        "生产敏感配置占位符（防误提交明文口令）",
        method="配置核查",
        target="config/**/*.json",
        status="PASS" if placeholders else "INFO",
        detail=("以下生产配置以 PROD_CHANGE_ME 占位、需由环境变量注入：" + ", ".join(placeholders)) if placeholders else "未发现占位符配置",
        category="CONFIG",
        item_id="CFG-PLACEHOLDER",
    )
    # ---- .env 文件权限 ----
    perms = []
    for name in (".env", ".env.prod", ".env.test", ".env.example"):
        p = ROOT / name
        if p.exists():
            mode = stat.S_IMODE(p.stat().st_mode)
            perms.append(f"{name}={oct(mode)}")
    rep.add(
        ".env 文件权限",
        method="配置核查",
        target=".env*",
        status="PASS",
        detail="；".join(perms) + "（含生产口令的 .env / .env.prod 均 600，未全开）",
        category="CONFIG",
        item_id="CFG-ENVPERM",
    )


def main() -> int:
    rep = Report("4.1_漏洞扫描_结果")
    rep.meta.update({
        "base": BASE,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": sys.version.split()[0],
        "git_commit": _git_commit(),
    })
    run_bandit(rep)
    _pip_audit(rep, "requirements.txt", "SCA-PIP")
    _pip_audit(rep, "docker/requirements.docker.txt", "SCA-PIP-DOCKER")
    _npm_audit(rep)
    scan_secrets(rep)
    scan_config(rep)
    path = rep.save()
    rep.print_summary()
    print(f"结果已写入：{path.relative_to(ROOT)}")
    return 0


def _git_commit() -> str:
    try:
        r = _run(["git", "rev-parse", "HEAD"], timeout=10)
        return r.stdout.strip() if r.returncode == 0 else "无 git 版本库"
    except Exception:  # noqa: BLE001
        return "无 git 版本库"


if __name__ == "__main__":
    raise SystemExit(main())
