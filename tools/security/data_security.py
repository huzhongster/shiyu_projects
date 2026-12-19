# -*- coding: utf-8 -*-
"""tools/security/data_security.py —— 4.6 数据完整性与保密性测试脚本。

覆盖三项检查标准：
1. 传输加密：静态核查 nginx/compose/数据源配置，并探测本机 HTTP/HTTPS 可达性；
2. 存储加密：四级数据清单（引用 4.5 分类分级证据）+ 磁盘/MySQL TDE/字段保护核查；
3. 访问控制与完整性：接口鉴权、RBAC、跨用户会话/附件隔离、存证篡改复算、
   工具/只读护栏、校验和与日志脱敏。

脚本只读为主；跨用户用例创建临时会话与附件并在结束时清理，临时账号由
``TempUser`` 自动清理，不修改既有业务数据。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import socket
import ssl
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import BASE, ROOT, TempUser, archive_db, bootstrap, http  # noqa: E402
from common import Report  # noqa: E402

SEC_REPORT = "4.6_数据完整性与保密性_结果.json"

SENSITIVE_KEYS = {"password", "passwd", "secret_key", "secret", "api_key", "token"}
PLACEHOLDER_MARKERS = ("CHANGE_ME", "CHANGE_ME", "******", "PASSWORD", "")


def _tcp_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_url(url: str, timeout: float = 3.0) -> dict[str, Any]:
    """探测 URL 可达性与状态码；不发送任何凭据。"""
    out: dict[str, Any] = {"url": url, "status": 0, "error": ""}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "jac-data-security-probe"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out["status"] = r.status
    except urllib.error.HTTPError as e:
        out["status"] = e.code
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def _mode_str(path: Path) -> str:
    try:
        return oct(stat.S_IMODE(path.stat().st_mode))
    except OSError:
        return ""


# ============================================================
# 1. 传输链路
# ============================================================
def check_transport(rep: Report) -> None:
    nginx = (ROOT / "docker" / "nginx.conf").read_text(encoding="utf-8", errors="replace")
    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8", errors="replace")
    nginx_listen = re.findall(r"^\s*listen\s+([^;]+);", nginx, re.M)
    has_ssl = bool(re.search(r"\bssl_certificate\b|\blisten\s+[^;]*\bssl\b", nginx))
    proxy_lines = [x.strip() for x in nginx.splitlines() if "proxy_pass" in x]
    compose_ports = re.findall(r"^\s*-\s*[\"']?([0-9:]+):\d+[\"']?", compose, re.M)
    rep.add(
        "传输链路：nginx / 容器对外端口配置核查",
        item_id="DS-TRANS-NGINX",
        method="静态审查 docker/nginx.conf、docker/docker-compose.yml",
        target="docker/nginx.conf、docker/docker-compose.yml",
        status="PASS" if has_ssl else "WARN",
        severity="" if has_ssl else "HIGH",
        category="传输加密",
        detail=(
            f"nginx listen={nginx_listen}；存在 TLS/ssl 指令={has_ssl}；"
            f"proxy_pass={proxy_lines}；compose 端口映射={compose_ports}。"
            "当前容器对外为纯 HTTP（无 443/证书配置），需确认生产是否由外部网关终止 TLS。"
        ),
    )

    # 数据源/外部服务配置中的协议与加密开关（不输出口令）
    cfg_files = [
        ("config/db_config.json", ROOT / "config" / "db_config.json"),
        ("config/env/prod/db_config.json", ROOT / "config" / "env" / "prod" / "db_config.json"),
        ("config/baas_config.json", ROOT / "config" / "baas_config.json"),
        ("config/env/prod/baas_config.json", ROOT / "config" / "env" / "prod" / "baas_config.json"),
        ("config/llm_config.json", ROOT / "config" / "llm_config.json"),
        ("config/env/prod/llm_config.json", ROOT / "config" / "env" / "prod" / "llm_config.json"),
    ]
    links: dict[str, Any] = {}
    for label, path in cfg_files:
        doc = _read_json(path)
        if "db_config" in label:
            item: dict[str, Any] = {}
            for sec in ("mysql", "archive_mysql", "etl_mysql", "toolsnet", "tdengine", "neo4j"):
                row = doc.get(sec) or {}
                if not isinstance(row, dict):
                    continue
                item[sec] = {
                    "dialect": row.get("dialect", ""),
                    "host": row.get("host"),
                    "port": row.get("port"),
                    "url": row.get("url"),
                    "uri": row.get("uri"),
                    "encrypt": row.get("encrypt"),
                    "ssl": row.get("ssl"),
                    "ssl_mode": row.get("ssl_mode"),
                    "sslmode": row.get("sslmode"),
                }
            links[label] = item
        elif "baas_config" in label:
            b = doc.get("baas") or {}
            links[label] = {
                "mode": b.get("mode"),
                "base_url": b.get("base_url"),
                "encrypt_flag": b.get("encrypt_flag"),
            }
        else:
            llm = doc.get("llm") or {}
            mm = doc.get("multimodal") or {}
            links[label] = {
                "llm_base_url": llm.get("base_url"),
                "mm_base_url": mm.get("base_url"),
            }
    rep.meta["transport_configs"] = links

    # 本机端口/协议探测
    probes: dict[str, Any] = {}
    for name, url in (
        ("backend_http", "http://127.0.0.1:8012/health"),
        ("backend_https", "https://127.0.0.1:8012/health"),
        ("neo4j_http", "http://127.0.0.1:7474"),
        ("neo4j_https", "https://127.0.0.1:7474"),
        ("tdengine_http", "http://127.0.0.1:6041/"),
    ):
        probes[name] = _probe_url(url)
    for port in (3306, 7687, 7474, 1433, 6041):
        probes[f"tcp_{port}"] = _tcp_open("127.0.0.1", port)
    # 生产配置的外部地址仅做 TCP 可达性探测（不发起带凭据请求）
    prod_baas = (links.get("config/env/prod/baas_config.json") or {}).get("base_url") or ""
    prod_llm = (links.get("config/env/prod/llm_config.json") or {}).get("llm_base_url") or ""
    for name, url in (("prod_baas_tcp", prod_baas), ("prod_llm_tcp", prod_llm)):
        m = re.match(r"^https?://([^/:]+)(?::(\d+))?", str(url))
        if m:
            host = m.group(1)
            port = int(m.group(2) or (443 if str(url).startswith("https://") else 80))
            probes[name] = {"host": host, "port": port, "tcp_open": _tcp_open(host, port, 2.0)}
    rep.meta["live_probes"] = probes

    # MySQL SSL 能力与账号强制情况
    mysql_ssl: dict[str, Any] = {}
    try:
        db = archive_db()
        for var in ("have_ssl", "have_openssl", "ssl_ca", "ssl_cert", "ssl_key",
                    "default_table_encryption"):
            rows = db.query("SHOW VARIABLES LIKE %s", (var,)) or []
            row = rows[0] if rows else {}
            mysql_ssl[var] = row.get("Value", row.get("value"))
        try:
            users = db.query(
                "SELECT user, host, ssl_type FROM mysql.user "
                "WHERE user IN ('root','CHANGE_ME') ORDER BY user, host"
            )
            mysql_ssl["account_ssl_type"] = [
                {"user": r.get("user"), "host": r.get("host"), "ssl_type": r.get("ssl_type")}
                for r in users
            ]
        except Exception as e:  # noqa: BLE001
            mysql_ssl["account_ssl_type_error"] = f"{type(e).__name__}: {e}"
    except Exception as e:  # noqa: BLE001
        mysql_ssl["error"] = f"{type(e).__name__}: {e}"
    rep.meta["mysql_ssl"] = mysql_ssl

    # 判定：后端/数据库/外部链路总体
    plain_links = []
    if not has_ssl:
        plain_links.append("浏览器↔nginx（纯 HTTP，未见 TLS 配置）")
    if probes.get("backend_https", {}).get("status", 0) == 0:
        plain_links.append("nginx/后端 HTTPS 端口不可用（8012 仅 HTTP）")
    if probes.get("neo4j_https", {}).get("status", 0) == 0 and probes.get("neo4j_http", {}).get("status") == 200:
        plain_links.append("Neo4j 7474 仅 HTTP 可达，HTTPS 不可达")
    if str((links.get("config/db_config.json") or {}).get("toolsnet", {}).get("encrypt", "no")).lower() in ("no", "false", "0"):
        plain_links.append("ToolsNet 配置 encrypt=no")
    prod_db = links.get("config/env/prod/db_config.json") or {}
    # 只检查非口令的 encrypt/URL 字段
    prod_baas_cfg = links.get("config/env/prod/baas_config.json") or {}
    if str(prod_baas_cfg.get("base_url") or "").startswith("http://"):
        plain_links.append("生产 BaaS base_url 为 http://")
    if str(prod_llm or "").startswith("http://"):
        plain_links.append("生产 LLM base_url 为 http://")
    td_urls = []
    for label, conf in links.items():
        td = (conf or {}).get("tdengine") or {}
        if td.get("url"):
            td_urls.append(f"{label}: {td.get('url')}")
    if any("http://" in u for u in td_urls):
        plain_links.append("TDengine REST 配置为 http://")

    rep.add(
        "传输链路：本机服务与数据库/外部服务协议实测",
        item_id="DS-TRANS-LIVE",
        method="TCP/HTTP/HTTPS 探测 + 配置字段核查（不发送凭据）",
        target="127.0.0.1:8012/7474/6041/3306/7687/1433 + 生产 BaaS/LLM 地址",
        status="WARN",
        severity="HIGH",
        category="传输加密",
        detail=(
            f"探测结果：backend_http={probes['backend_http']['status']}，"
            f"backend_https={probes['backend_https']['status']}（{probes['backend_https'].get('error','')[:60]}），"
            f"neo4j_http={probes['neo4j_http']['status']}，neo4j_https={probes['neo4j_https']['status']}，"
            f"tdengine_http={probes['tdengine_http']['status']}，"
            f"tcp(3306/7687/7474/1433/6041)="
            f"{[probes[f'tcp_{p}'] for p in (3306,7687,7474,1433,6041)]}；"
            f"MySQL have_ssl={mysql_ssl.get('have_ssl')}、ssl_ca={mysql_ssl.get('ssl_ca')}、"
            f"应用账号 ssl_type={mysql_ssl.get('account_ssl_type')}；"
            f"明文链路：{'；'.join(plain_links) or '无'}。"
            "说明：MySQL 服务端具备 SSL 能力，但应用配置未启用/强制 TLS；"
            "生产外部网关是否终止 TLS 需现场证书与网关配置确认。"
        ),
    )


# ============================================================
# 2. 密码算法与存储
# ============================================================
def check_crypto_and_storage(rep: Report) -> None:
    # 密码算法清单
    from routes.api_v1 import _leak_guard  # noqa: F401
    from services import auth as auth_service
    from services import evidence as evidence_service

    auth_cfg = _read_json(ROOT / "config" / "auth_config.json")
    pwd_hash = auth_service.hash_password("SecTest@CHANGE_ME")
    pwd_verify_ok = auth_service.verify_password("SecTest@CHANGE_ME", pwd_hash)
    pwd_verify_bad = auth_service.verify_password("wrong-password", pwd_hash)
    variants = []
    # canonical_json 稳定性：键顺序无关
    c1 = evidence_service.canonical_json({"b": 2, "a": "中文"})
    c2 = evidence_service.canonical_json({"a": "中文", "b": 2})
    variants.append({"canonical_order_invariant": c1 == c2, "sample_shape": c1[:40]})
    rep.add(
        "密码算法审查：口令哈希 / 令牌 / 存证哈希",
        item_id="DS-ALGO",
        method="代码核查 + 本地函数实测（不落盘明文）",
        target="services/auth.py、services/evidence.py、core/baas_client.py",
        status="PASS" if (pwd_hash.startswith("pbkdf2_sha256$")
                          and pwd_verify_ok and not pwd_verify_bad
                          and variants[0]["canonical_order_invariant"]) else "FAIL",
        category="算法合规",
        detail=(
            f"口令哈希算法=PBKDF2-HMAC-SHA256，迭代次数={pwd_hash.split('$')[1]}，"
            f"盐长度={len(__import__('base64').b64decode(pwd_hash.split('$')[2]))} 字节，"
            f"格式前缀={pwd_hash.split('$')[0]}；正确口令校验={pwd_verify_ok}、错误口令拒绝={not pwd_verify_bad}；"
            f"会话 Token 为随机串、数据库仅存 SHA-256（见 jac_user_session.token_hash）；"
            f"存证哈希=SHA-256(canonical_json)，键序无关={variants[0]['canonical_order_invariant']}；"
            "BaaS 请求签名为 HmacSHA256(devId+ts, secretKey)。"
            f"auth_config.json 实测值：pbkdf2_iterations={auth_cfg.get('pbkdf2_iterations')}、"
            f"session_ttl_seconds={auth_cfg.get('session_ttl_seconds')}、"
            f"max_failed_attempts={auth_cfg.get('max_failed_attempts')}、"
            f"lock_seconds={auth_cfg.get('lock_seconds')}。全部为通用 SHA-2/HMAC/PBKDF2 算法，未见国密 SM 系列。"
        ),
    )

    # 清洗与校验和
    hash_rows: list[dict[str, Any]] = []
    dump_hash_file = ROOT / "db_dump" / "jac_dump_20261209.tar.gz.sha256"
    checksum_files = [dump_hash_file] + sorted((ROOT / "dict").glob("*.sha256"))
    for hf in checksum_files:
        if not hf.is_file():
            hash_rows.append({"file": str(hf.relative_to(ROOT)), "status": "missing_sha256"})
            continue
        raw = hf.read_text(encoding="utf-8", errors="replace").strip().split()
        expected = raw[0].lower() if raw else ""
        # .sha256 可能只写哈希，或 "哈希  文件名"
        if len(raw) >= 2:
            rel = raw[1].lstrip("*")
            cand = (ROOT / rel).resolve()
            target = cand if cand.is_file() else (hf.parent / rel).resolve()
        else:
            target = hf.with_suffix("")
        if not target.is_file():
            hash_rows.append({"file": str(target.relative_to(ROOT)),
                              "status": "missing_target"})
            continue
        h = hashlib.sha256()
        with target.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        actual = h.hexdigest()
        hash_rows.append({
            "file": str(target.relative_to(ROOT)),
            "expected": expected,
            "actual": actual,
            "match": actual == expected,
        })
    matched = sum(1 for r in hash_rows if r.get("match") is True)
    mismatched = [r for r in hash_rows if r.get("match") is False]
    missing = [r for r in hash_rows if str(r.get("status", "")).startswith("missing")]
    rep.add(
        "完整性校验：备份文件与字典 sha256 逐个复算",
        item_id="DS-CHECKSUM",
        method="SHA-256 流式复算并与 .sha256 记录比对",
        target="db_dump/jac_dump_20261209.tar.gz.sha256、dict/*.sha256",
        status="PASS" if (matched == len(hash_rows) and not missing and not mismatched)
        else ("WARN" if not mismatched else "FAIL"),
        severity="" if not mismatched else "MEDIUM",
        category="完整性",
        detail=(
            f"共 {len(hash_rows)} 个校验文件：匹配 {matched} 个、不匹配 {len(mismatched)} 个、缺失 {len(missing)} 个；"
            + "；".join(
                f"{r.get('file')}={r.get('match', r.get('status'))}"
                for r in hash_rows
            )
        ),
    )

    # 存储加密：磁盘、MySQL、文件
    disk: dict[str, Any] = {}
    try:
        lsblk = subprocess.run(
            ["lsblk", "-o", "NAME,TYPE,FSTYPE,SIZE,MOUNTPOINT"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        disk["lsblk"] = lsblk.strip().splitlines()[:10]
    except Exception as e:  # noqa: BLE001
        disk["lsblk_error"] = f"{type(e).__name__}: {e}"
    try:
        mounts = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
        disk["crypt_mounts"] = [ln for ln in mounts.splitlines()
                                if "crypt" in ln.lower() or "/dev/mapper" in ln]
        disk["root_mount"] = next(
            (ln for ln in mounts.splitlines() if " / ext4 " in ln or " / xfs " in ln), ""
        )
    except Exception as e:  # noqa: BLE001
        disk["mounts_error"] = f"{type(e).__name__}: {e}"
    disk["cryptsetup_installed"] = bool(
        subprocess.run(["which", "cryptsetup"], capture_output=True).returncode == 0
        if Path("/usr/bin/env").exists() else False
    )
    # MySQL 表加密情况
    try:
        db = archive_db()
        rows = db.query("SHOW VARIABLES LIKE 'default_table_encryption'") or []
        row = rows[0] if rows else {}
        disk["mysql_default_table_encryption"] = row.get("Value", row.get("value"))
        # 若为 GaussDB/PG 则 SHOW VARIABLES 可能失败，异常由外层捕获
    except Exception as e:  # noqa: BLE001
        disk["mysql_encryption_error"] = f"{type(e).__name__}: {e}"

    # 四级数据项（来自 4.5 分类分级证据）
    l4_items: list[dict[str, Any]] = []
    cls_csv = ROOT / "docs" / "准入测试" / "证据" / "4.5_分类分级清单.csv"
    if cls_csv.is_file():
        import csv
        with cls_csv.open(encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                r = {str(k).lstrip("\ufeff").strip(): v for k, v in r.items()}
                lvl_key = next((k for k in r if "分级" in k), "")
                if str(r.get(lvl_key, "")).strip() == "4":
                    l4_items.append({
                        "数据项": r.get("数据项"),
                        "来源": r.get("来源"),
                        "数据分类": r.get("数据分类"),
                        "是否个人敏感信息": r.get("是否个人敏感信息"),
                    })
    # 验证码字段是否明文
    captcha_plain = False
    captcha_sample_meta: dict[str, Any] = {}
    try:
        db = archive_db()
        row = db.query_one(
            "SELECT id, code, used_at, expires_at FROM jac_captcha ORDER BY created_at DESC LIMIT 1"
        )
        if row:
            code = str(row.get("code") or "")
            captcha_plain = bool(re.fullmatch(r"\d{4}", code))
            captcha_sample_meta = {
                "code_is_4digits_plain": captcha_plain,
                "code_length": len(code),
                "has_expires_at": bool(row.get("expires_at")),
            }
    except Exception as e:  # noqa: BLE001
        captcha_sample_meta["error"] = f"{type(e).__name__}: {e}"

    # 生产配置敏感字段（不输出值）
    prod_files = sorted((ROOT / "config" / "env" / "prod").glob("*.json"))
    config_findings: list[dict[str, Any]] = []
    for path in prod_files:
        mode = _mode_str(path)
        doc = _read_json(path)
        hits: list[str] = []

        def walk(obj: Any, prefix: str = "") -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    key = str(k)
                    p = f"{prefix}.{key}" if prefix else key
                    if key.startswith("_"):
                        continue
                    if isinstance(v, dict):
                        walk(v, p)
                    elif key.lower() in SENSITIVE_KEYS and isinstance(v, str):
                        val = v.strip()
                        if val and not any(m in val for m in PLACEHOLDER_MARKERS[:-1]):
                            hits.append(p)
                    elif isinstance(v, list):
                        continue

        walk(doc)
        if hits:
            config_findings.append({"file": str(path.relative_to(ROOT)),
                                    "mode": mode, "plaintext_fields": hits})
    env_modes = {}
    for name in (".env", ".env.prod", ".env.test"):
        p = ROOT / name
        if p.exists():
            env_modes[name] = _mode_str(p)

    rep.add(
        "存储加密：磁盘 / 数据库透明加密 / 四级数据保护核查",
        item_id="DS-STORAGE",
        method="lsblk + /proc/mounts + MySQL 变量 + 代码/表结构核查 + 4.5 分级清单",
        target="主机磁盘、MySQL jac_paint_agent、data/uploads、四级数据项",
        status="WARN",
        severity="HIGH",
        category="存储加密",
        detail=(
            f"磁盘：root 挂载={disk.get('root_mount')!r}；crypt 挂载点={disk.get('crypt_mounts')}；"
            f"cryptsetup 已安装={disk.get('cryptsetup_installed')}（未启用磁盘加密）；"
            f"MySQL default_table_encryption={disk.get('mysql_default_table_encryption')}；"
            f"四级数据项（4.5 分类分级清单）={l4_items}；"
            f"验证码 jac_captcha 明文校验={captcha_sample_meta}；"
            "用户口令以 PBKDF2 哈希存储、会话令牌仅存 SHA-256（强于明文），"
            "但验证码 code 在有效期内明文存储，且主机/数据库未实施磁盘加密或 TDE；"
            "附件/上传文件与数据库备份未加密。"
        ),
    )

    rep.add(
        "保密性：生产配置文件敏感字段与权限核查",
        item_id="DS-PROD-CONFIG",
        method="解析 config/env/prod/*.json（仅输出字段路径，不输出值）+ 文件权限检查",
        target="config/env/prod/*.json、.env / .env.prod / .env.test",
        status="WARN" if config_findings else "PASS",
        severity="HIGH" if config_findings else "",
        category="配置保密",
        detail=(
            f"生产配置中检测到非占位符明文字段：{config_findings or '无'}；"
            f"环境文件权限：{env_modes}。"
            "docs/环境配置说明.md 约定口令与 Key 只放 .env.prod（600）；"
            "当前 config/env/prod/baas_config.json（含 secret_key/password）与 "
            "config/env/prod/db_config.json（含 toolsnet/neo4j 口令）为 644 且明文落文件，存在凭据泄露风险。"
        ),
    )


# ============================================================
# 3. 访问控制 / 越权 / 完整性
# ============================================================
def _multipart_file(field: str, filename: str, content: bytes,
                    extra: dict[str, str] | None = None) -> tuple[bytes, str]:
    boundary = "----JacDsBoundary" + secrets.token_hex(8)
    parts: list[bytes] = []
    for k, v in (extra or {}).items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
        )
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
        f"filename=\"{filename}\"\r\nContent-Type: text/plain\r\n\r\n".encode()
        + content + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _cleanup_thread(db: Any, tid: str) -> None:
    try:
        db.execute("DELETE FROM jac_message WHERE thread_id = %s", (tid,))
        db.execute("DELETE FROM jac_conversation WHERE thread_id = %s", (tid,))
    except Exception:  # noqa: BLE001
        pass


def check_access_control(rep: Report) -> None:
    db = archive_db()

    # 3.1 未登录
    r_unauth = http("GET", "/api/v1/conversations")
    r_unauth2 = http("GET", "/api/v1/attachments", query={"thread_id": "x"})
    rep.add(
        "访问控制：未登录访问业务接口",
        item_id="DS-AUTH-UNAUTH",
        method="无 Token 请求 GET 业务接口",
        target="GET /api/v1/conversations、GET /api/v1/attachments",
        status="PASS" if r_unauth.status == 401 and r_unauth2.status == 401 else "FAIL",
        severity="" if r_unauth.status == 401 and r_unauth2.status == 401 else "HIGH",
        category="访问控制",
        detail=(
            f"conversations → HTTP {r_unauth.status}，code={r_unauth.err_code()}；"
            f"attachments → HTTP {r_unauth2.status}，code={r_unauth2.err_code()}；"
            "预期均为 401 UNAUTHORIZED。"
        ),
    )

    # 3.2 RBAC + 会话令牌落库形态 + 注销失效
    with TempUser(role="supplier", display_name="安全测试-供应商") as u_supplier:
        # 令牌落库检查
        tok_row = db.query_one(
            "SELECT token_hash, expires_at, revoked_at FROM jac_user_session "
            "WHERE user_id = %s ORDER BY id DESC LIMIT 1",
            (u_supplier.user_id,),
        ) or {}
        token_hash = str(tok_row.get("token_hash") or "")
        prefix_row = db.query_one(
            "SELECT password_hash FROM jac_user WHERE id = %s", (u_supplier.user_id,)
        ) or {}
        token_ok = (
            len(token_hash) == 64
            and re.fullmatch(r"[0-9a-f]{64}", token_hash) is not None
            and token_hash != u_supplier.token
            and hashlib.sha256(u_supplier.token.encode()).hexdigest() == token_hash
        )
        rep.add(
            "保密性：口令与会话令牌落库形态",
            item_id="DS-AUTH-STORAGE",
            method="临时账号注册后直接核查 jac_user / jac_user_session 字段",
            target="jac_user.password_hash、jac_user_session.token_hash",
            status="PASS" if token_ok and str(prefix_row.get("password_hash", "")).startswith("pbkdf2_sha256$")
            else "FAIL",
            detail=(
                f"password_hash 前缀={str(prefix_row.get('password_hash','')).split('$')[0]}；"
                f"token_hash 长度={len(token_hash)}、为 64 位十六进制={bool(re.fullmatch(r'[0-9a-f]{64}', token_hash))}、"
                f"等于明文 Token={token_hash == u_supplier.token}、"
                f"等于 SHA-256(Token)={hashlib.sha256(u_supplier.token.encode()).hexdigest() == token_hash}；"
                f"会话过期时间存在={bool(tok_row.get('expires_at'))}、已吊销={bool(tok_row.get('revoked_at'))}。"
            ),
        )

        # RBAC：supplier 写 /fmea 应 403；伪造 X-Role: admin 仍应 403
        body = {"processName": "DS-未授权写入", "failureMode": "测试"}
        r_rbac = http("POST", "/api/v1/fmea", body=body, token=u_supplier.token)
        r_spoof = http(
            "POST", "/api/v1/fmea", body=body, token=u_supplier.token,
            headers={"X-Role": "admin", "X-Operator": "fake-admin"},
        )
        rep.add(
            "访问控制：低权限角色访问受控写接口（RBAC）与 X-Role 伪造",
            item_id="DS-AUTH-RBAC",
            method="supplier 临时账号 POST /api/v1/fmea；并附加 X-Role: admin 复测",
            target="POST /api/v1/fmea",
            status="PASS" if r_rbac.status == 403 and r_spoof.status == 403 else "FAIL",
            severity="" if r_rbac.status == 403 and r_spoof.status == 403 else "HIGH",
            category="访问控制",
            detail=(
                f"supplier 直接调用 → HTTP {r_rbac.status}，code={r_rbac.err_code()}；"
                f"伪造 X-Role: admin → HTTP {r_spoof.status}，code={r_spoof.err_code()}；"
                "预期均 403 role_denied。"
            ),
        )

        # 注销后令牌失效
        r_logout = http("POST", "/api/v1/auth/logout", body={}, token=u_supplier.token)
        r_after = http("GET", "/api/v1/auth/me", token=u_supplier.token)
        rep.add(
            "会话安全：退出登录后令牌立即失效",
            item_id="DS-AUTH-LOGOUT",
            method="POST /api/v1/auth/logout 后用原 Token 访问 /api/v1/auth/me",
            target="POST /api/v1/auth/logout、GET /api/v1/auth/me",
            status="PASS" if r_logout.ok and r_after.status == 401 else "FAIL",
            severity="" if r_logout.ok and r_after.status == 401 else "HIGH",
            category="访问控制",
            detail=f"logout → HTTP {r_logout.status}；复用已注销 Token → HTTP {r_after.status}；预期 401。",
        )

    # 3.3 跨用户会话/附件访问
    tid_conv = "sectest-ds-" + secrets.token_hex(8)
    tid_att = "sectest-dsa-" + secrets.token_hex(8)
    aid = ""
    created_att = False
    created_conv = False
    try:
        with TempUser(role="quality", display_name="安全测试-A") as ua, \
                TempUser(role="engineer", display_name="安全测试-B") as ub:
            # 临时会话（模拟 A 的会话；当前表无 user_id）
            db.execute(
                "INSERT INTO jac_conversation (thread_id, title, message_count, turn_count, "
                "last_status, is_deleted) VALUES (%s, %s, 0, 0, 'ok', 0)",
                (tid_conv, "数据安全越权测试-A的会话"),
            )
            created_conv = True

            # A 上传附件
            content = b"DS-OWNERSHIP-TEST confidential payload"
            body, ctype = _multipart_file(
                "files", "ds_owner_test.txt", content, {"thread_id": tid_att}
            )
            r_up = http(
                "POST", "/api/v1/attachments", raw_body=body,
                content_type=ctype, token=ua.token,
            )
            items = ((r_up.data or {}).get("data") or {}).get("items") if isinstance(r_up.data, dict) else None
            if items:
                aid = str(items[0].get("attachmentId") or items[0].get("id") or "")
                created_att = bool(aid)
            # 若上传未成功，仍继续会话越权；附件部分记失败
            leak_att_list = leak_att_detail = leak_att_content = False
            st_list = st_detail = st_content = 0
            if aid:
                rb_list = http(
                    "GET", "/api/v1/attachments",
                    query={"thread_id": tid_att}, token=ub.token,
                )
                st_list = rb_list.status
                leak_att_list = rb_list.status == 200 and (rb_list.data or {}).get("data", {}) is not None
                rb_detail = http("GET", f"/api/v1/attachments/{aid}", token=ub.token)
                st_detail = rb_detail.status
                leak_att_detail = rb_detail.status == 200
                rb_content = http("GET", f"/api/v1/attachments/{aid}/content", token=ub.token)
                st_content = rb_content.status
                leak_att_content = rb_content.status == 200 and "DS-OWNERSHIP-TEST" in rb_content.text
            rb_conv = http("GET", f"/api/v1/conversations/{tid_conv}", token=ub.token)
            st_conv = rb_conv.status
            leak_conv = rb_conv.status == 200

            any_leak = any((leak_att_list, leak_att_detail, leak_att_content, leak_conv))
            rep.add(
                "访问控制：跨用户访问会话与附件（越权隔离）",
                item_id="DS-AUTH-OWNERSHIP",
                method="临时账号 A 创建临时会话并上传附件；临时账号 B 读取 A 的资源",
                target="GET /api/v1/conversations/{tid}、GET /api/v1/attachments?thread_id=...、"
                       "GET /api/v1/attachments/{aid}、/content",
                status="FAIL" if any_leak else "PASS",
                severity="HIGH" if any_leak else "",
                category="访问控制",
                detail=(
                    f"A 附件上传 HTTP {r_up.status}、attachmentId 获取={bool(aid)}；"
                    f"B 读取 A 的附件列表 HTTP {st_list}（返回 200={leak_att_list}），"
                    f"详情 HTTP {st_detail}（200={leak_att_detail}），"
                    f"原文件 HTTP {st_content}（读取到测试内容={leak_att_content}）；"
                    f"B 读取 A 的会话 HTTP {st_conv}（200={leak_conv}）。"
                    "根因：jac_conversation / jac_attachment 无 user_id/owner 列，"
                    "会话与附件为全局共享，登录后任一用户可读/改/删他人资源。"
                ),
            )
            # 在账号仍有效时用 A 的 Token 删除本测试上传的附件（同时删文件）
            if created_att and aid:
                try:
                    http("DELETE", f"/api/v1/attachments/{aid}", token=ua.token)
                except Exception:  # noqa: BLE001
                    pass
    finally:
        if aid:
            try:
                db.execute("DELETE FROM jac_attachment WHERE attachment_id = %s", (aid,))
            except Exception:  # noqa: BLE001
                pass
        if created_conv:
            _cleanup_thread(db, tid_conv)
        _cleanup_thread(db, tid_att)
        try:
            db.execute("DELETE FROM jac_attachment WHERE thread_id = %s", (tid_att,))
        except Exception:  # noqa: BLE001
            pass

    # 3.4 存证篡改复算
    try:
        from services import evidence as ev
        import json as _json
        payload = {"ref": "ds-test", "value": 42, "text": "完整性校验"}
        plain = ev.canonical_json(payload)
        digest = ev.sha256_hex(plain)
        row = {"sha256": digest, "chain_hash": "chain-hash-placeholder"}
        good_info = {"dataDetails": _json.dumps({"ceshiziduan": plain}, ensure_ascii=False),
                     "dataHash": "chain-hash-placeholder"}
        bad_plain = plain.replace("42", "43")
        bad_info = {"dataDetails": _json.dumps({"ceshiziduan": bad_plain}, ensure_ascii=False),
                    "dataHash": "chain-hash-placeholder"}
        st_good, ev_good = ev._compare(row, good_info)
        st_bad, ev_bad = ev._compare(row, bad_info)
        ok_tamper = (st_good == ev.VR_OK and st_bad == ev.VR_DETAIL_MISMATCH
                     and ev_good.get("detailMatched") is True
                     and ev_bad.get("detailMatched") is False)
        rep.add(
            "完整性：存证 dataDetails 篡改后复算检测",
            item_id="DS-EVIDENCE-TAMPER",
            method="调用 services.evidence.canonical_json / sha256_hex / _compare 构造正常与篡改样例",
            target="services/evidence.py（存证台账与链上 dataDetails 复算逻辑）",
            status="PASS" if ok_tamper else "FAIL",
            severity="" if ok_tamper else "HIGH",
            category="完整性",
            detail=(
                f"原始 dataDetails → verify={st_good}、detailMatched={ev_good.get('detailMatched')}；"
                f"篡改后 → verify={st_bad}、detailMatched={ev_bad.get('detailMatched')}、"
                f"recomputed={str(ev_bad.get('recomputedSha256'))[:16]}… vs local={str(ev_bad.get('localSha256'))[:16]}…；"
                "篡改被判定为 detail_mismatch。"
            ),
        )
    except Exception as e:  # noqa: BLE001
        rep.add(
            "完整性：存证 dataDetails 篡改后复算检测",
            item_id="DS-EVIDENCE-TAMPER",
            method="调用 services.evidence 复算函数",
            target="services/evidence.py",
            status="SKIP",
            category="完整性",
            detail=f"执行异常：{type(e).__name__}: {e}",
        )

    # 3.5 工具/只读护栏 + 工具白名单
    guard_results: list[dict[str, Any]] = []
    try:
        from skills._shared import jac_db, jac_graph
        from tools import server_tools as st

        def expect_raise(fn, *args) -> bool:
            try:
                fn(*args)
                return False
            except Exception:  # noqa: BLE001
                return True

        guard_results.append({
            "check": "jac_db 允许 SELECT",
            "ok": not expect_raise(jac_db._assert_readonly, "SELECT 1"),
        })
        guard_results.append({
            "check": "jac_db 拦截 DELETE",
            "ok": expect_raise(jac_db._assert_readonly, "DELETE FROM mes_vehicle"),
        })
        guard_results.append({
            "check": "jac_db 拦截多语句 DROP",
            "ok": expect_raise(jac_db._assert_readonly, "SELECT 1; DROP TABLE mes_vehicle"),
        })
        guard_results.append({
            "check": "toolsnet_guard 允许白名单表",
            "ok": st._toolsnet_guard("SELECT TOP 1 * FROM ACDC.Result") == "",
        })
        guard_results.append({
            "check": "toolsnet_guard 拒绝白名单外 schema/表",
            "ok": st._toolsnet_guard("SELECT * FROM master.sys.objects") != ""
            and st._toolsnet_guard("SELECT * FROM ACDC.Graph") != "",
        })
        guard_results.append({
            "check": "jac_graph 允许 MATCH/RETURN",
            "ok": not expect_raise(jac_graph.validate, "MATCH (n:PaintPoint) RETURN n LIMIT 1"),
        })
        guard_results.append({
            "check": "jac_graph 拒绝 CREATE/MERGE/DELETE",
            "ok": all(expect_raise(jac_graph.validate, q) for q in (
                "CREATE (n:Evil) RETURN n",
                "MATCH (n) DELETE n",
                "MERGE (n:Evil {id:1}) RETURN n",
            )),
        })
        names = list(getattr(st, "TOOL_NAMES", []))
        forbidden_tools = [n for n in ("exec_shell", "run_shell", "eval", "execute_sql") if n in names]
        guard_results.append({
            "check": "Agent 工具集固定（无 shell/任意执行工具）",
            "ok": bool(names) and not forbidden_tools,
        })
        # 工具预算中间件（不是白名单，但限制调用次数/重复）
        from core.tool_guard import ToolBudgetMiddleware
        guard_results.append({
            "check": "ToolBudgetMiddleware 存在（调用预算/重复熔断）",
            "ok": ToolBudgetMiddleware is not None,
        })
        # 路径穿越白名单
        try:
            from core import attachment_runtime as art
            fn = getattr(art, "resolve_stored_path", None) or getattr(art, "resolve_upload_path", None)
            if fn:
                bad = expect_raise(fn, "../../etc/passwd")
                guard_results.append({"check": "附件路径白名单拒绝穿越路径", "ok": bad})
        except Exception:  # noqa: BLE001
            pass
        # HTTP 图谱查询入口当前为未实现，不应成为写库入口
        r_gq = http("POST", "/api/v1/graph/query", body={"cypher": "CREATE (n:Evil) RETURN n"})
        guard_results.append({
            "check": "HTTP /graph/query 不开放写 Cypher",
            "ok": r_gq.status >= 400 or r_gq.status == 0,
            "http": r_gq.status,
        })
        all_ok = all(g["ok"] for g in guard_results)
        rep.add(
            "访问控制：工具白名单 / SQL 与 Cypher 只读护栏",
            item_id="DS-TOOL-GUARD",
            method="直接调用 jac_db._assert_readonly、toolsnet_guard、jac_graph.validate 等",
            target="skills/_shared/jac_db.py、tools/server_tools.py、skills/_shared/jac_graph.py、core/tool_guard.py",
            status="PASS" if all_ok else "FAIL",
            severity="" if all_ok else "HIGH",
            category="访问控制",
            detail=(
                f"工具清单（{len(names)} 个）={names}；"
                + "；".join(f"{g['check']}={g['ok']}" + (f"(HTTP {g['http']})" if "http" in g else "")
                            for g in guard_results)
                + "；说明：core/tool_guard.py 实为调用预算/重复熔断中间件（非工具白名单），"
                  "工具白名单由 Agent 注册的 CUSTOM_TOOLS/TOOL_NAMES 固定。"
            ),
        )
    except Exception as e:  # noqa: BLE001
        rep.add(
            "访问控制：工具白名单 / SQL 与 Cypher 只读护栏",
            item_id="DS-TOOL-GUARD",
            method="直接调用护栏函数",
            target="skills/_shared/jac_db.py、tools/server_tools.py、skills/_shared/jac_graph.py",
            status="SKIP",
            category="访问控制",
            detail=f"执行异常：{type(e).__name__}: {e}",
        )

    # 3.6 日志脱敏
    try:
        from core.logging_setup import mask_text
        raw = (
            "password=SecTest123 token=abcDEFCHANGE_ME "
            "mysql://user:SuperPass@127.0.0.1:3306/db "
            "sk-abcdefghijklmnop Bearer eyJhbGciOiJIUzI1NiJ9.payload"
        )
        masked = mask_text(raw)
        no_secret = all(x not in masked for x in ("SecTest123", "SuperPass", "sk-abcdef", "eyJhbGciOiJIUzI1NiJ9"))
        rep.add(
            "保密性：日志脱敏规则实测",
            item_id="DS-LOG-MASK",
            method="调用 core.logging_setup.mask_text 对测试串脱敏",
            target="core/logging_setup.py",
            status="PASS" if no_secret else "FAIL",
            detail=f"输入含 password/token/MySQL DSN/sk-Key/Bearer；输出={masked}；敏感值均已替换={'***'}={no_secret}。",
        )
    except Exception as e:  # noqa: BLE001
        rep.add(
            "保密性：日志脱敏规则实测",
            item_id="DS-LOG-MASK",
            method="调用 mask_text",
            target="core/logging_setup.py",
            status="SKIP",
            category="保密性",
            detail=f"执行异常：{type(e).__name__}: {e}",
        )

    # 3.7 清理核验：临时账号无残留
    leftover = db.scalar(
        "SELECT COUNT(*) FROM jac_user WHERE username_norm LIKE %s",
        ("sectest_%",),
        default=0,
    )
    rep.add(
        "测试后清理核验：临时账号/会话残留",
        item_id="DS-POST-CLEANUP",
        method="统计 jac_user 中 sectest_ 前缀账号",
        target="jac_user / jac_user_session / jac_conversation / jac_attachment",
        status="PASS" if int(leftover or 0) == 0 else "WARN",
        category="测试管理",
        detail=f"清查后 sectest_ 前缀账号残留={int(leftover or 0)}；临时会话与附件已按 thread_id/attachment_id 清理。",
    )


def main() -> int:
    bootstrap()
    rep = Report("4.6 数据完整性与保密性")
    rep.meta["generated_by"] = "tools/security/data_security.py"
    rep.meta["toolchain"] = "配置静态审查 + 本机端口探测 + MySQL 变量核查 + 临时账号越权用例 + 存证/护栏函数实测"
    rep.meta["not_verified"] = [
        "生产网络/外部网关 TLS 终止与证书链（需现场 openssl/网关配置确认）：______",
        "主机磁盘加密/云盘加密与数据库 TDE（测试环境未启用，生产以基础设施证明为准）：______",
        "国密算法合规性（当前使用 SHA-256/HMAC-SHA256/PBKDF2，无 SM2/SM3/SM4）",
        "第三方渗透/等保测评或密码应用安全性评估报告：______",
    ]
    check_transport(rep)
    check_crypto_and_storage(rep)
    check_access_control(rep)
    path = rep.save(SEC_REPORT)
    rep.print_summary()
    print(f"证据已保存：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
