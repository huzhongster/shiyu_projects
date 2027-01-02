#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生产/GaussDB 独立验收入口。

用法：
    python tools/prod_acceptance/run.py --config ... --list
    python tools/prod_acceptance/run.py --config ... --preflight-only
    python tools/prod_acceptance/run.py --config ... --profile readonly
    python tools/prod_acceptance/run.py --config ... --profile readonly --case AUTH-001
    python tools/prod_acceptance/run.py --config ... --profile preprod-write
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# 仅从本目录加载独立包；不把项目根目录加入 sys.path。
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from acceptance.auth import TokenStore  # noqa: E402
from acceptance.cases import all_cases  # noqa: E402
from acceptance.config import PROFILES, Config, ConfigError, load_config  # noqa: E402
from acceptance.context import CaseContext  # noqa: E402
from acceptance.errors import Blocked, SafetyViolation  # noqa: E402
from acceptance.gauss import DbUnavailable, GaussDBCheck  # noqa: E402
from acceptance.http import HttpClient, TransportError  # noqa: E402
from acceptance.models import (  # noqa: E402
    BLOCKED,
    FAIL,
    NOT_DELIVERED,
    PASS,
    SKIP,
    CaseResult,
    Check,
    Outcome,
    CaseSpec,
    utc_now_iso,
)
from acceptance.report import sanitize, summarize, write_reports  # noqa: E402
from acceptance.safety import SafetyGate  # noqa: E402

TOOL_VERSION = "1.1.0"


def _select(specs: list[CaseSpec], profile: str, wanted: list[str] | None) -> list[CaseSpec]:
    if wanted:
        # 保留命令行顺序但去重，避免同一用例重复执行和重复计入统计。
        ordered: list[str] = []
        seen: set[str] = set()
        for item in wanted:
            if item not in seen:
                ordered.append(item)
                seen.add(item)
        by_id = {s.id: s for s in specs}
        missing = [x for x in ordered if x not in by_id]
        if missing:
            raise SystemExit(f"未知用例编号：{', '.join(missing)}")
        selected = [by_id[x] for x in ordered]
        for spec in selected:
            if profile not in spec.profiles:
                raise SystemExit(
                    f"用例 {spec.id} 不支持档位 {profile}，可选档位：{', '.join(spec.profiles)}"
                )
        return selected
    return [s for s in specs if profile in s.profiles]


def _verdict(spec: CaseSpec, outcome: Outcome, blocked: str, error: str, cleanup_errors: list[str]) -> str:
    if any(c.status == FAIL for c in outcome.checks):
        return FAIL
    if blocked:
        return BLOCKED
    if cleanup_errors:
        return FAIL
    if outcome.verdict_override:
        return outcome.verdict_override
    if any(c.status == PASS for c in outcome.checks):
        return PASS
    if outcome.checks and all(c.status == NOT_DELIVERED for c in outcome.checks):
        return NOT_DELIVERED
    return BLOCKED


def _blocked_result(spec: CaseSpec, reason: str) -> CaseResult:
    now = utc_now_iso()
    return CaseResult(
        spec=spec,
        verdict=BLOCKED,
        checks=[],
        evidence={},
        metrics={},
        notes=[],
        started_at=now,
        duration_ms=0,
        error=reason,
    )


def _run_case(spec: CaseSpec, ctx: CaseContext) -> CaseResult:
    t0 = time.perf_counter()
    started = utc_now_iso()
    blocked = ""
    error = ""
    cleanup_errors: list[str] = []
    try:
        try:
            spec.run(ctx)  # type: ignore[misc]
        except Blocked as exc:
            blocked = str(exc)
        except SafetyViolation:
            raise
        except DbUnavailable as exc:
            blocked = str(exc)
        except TransportError as exc:
            error = str(exc)
            ctx.outcome.checks.append(
                Check("接口请求完成", FAIL, expected="收到 HTTP 响应", actual=str(exc), severity=2)
            )
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {str(exc)[:200]}"
            ctx.outcome.checks.append(
                Check("用例执行未抛异常", FAIL, expected="正常执行", actual=type(exc).__name__,
                      severity=2)
            )
    finally:
        for label, fn in reversed(ctx.cleanups()):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                cleanup_errors.append(f"{label}：{type(exc).__name__}: {str(exc)[:120]}")
        for err in cleanup_errors:
            ctx.outcome.checks.append(
                Check("测试数据清理", FAIL, expected="清理成功", actual=err, severity=2)
            )

    verdict = _verdict(spec, ctx.outcome, blocked, error, cleanup_errors)
    failed = [c for c in ctx.outcome.checks if c.status == FAIL]
    severity = max((c.severity for c in failed), default=None)
    defect_id = "" if verdict != FAIL else f"CAND-{spec.id}"
    return CaseResult(
        spec=spec,
        verdict=verdict,
        checks=list(ctx.outcome.checks),
        evidence=sanitize(ctx.outcome.evidence),
        metrics=sanitize(ctx.outcome.metrics),
        notes=list(ctx.outcome.notes),
        started_at=started,
        duration_ms=int((time.perf_counter() - t0) * 1000),
        error=error or blocked,
        defect_id=defect_id,
        severity=severity,
        cleanup_errors=cleanup_errors,
    )


def _preflight(http: HttpClient, gate: SafetyGate, config: Config) -> tuple[dict[str, Any], str, int]:
    """返回 (health 摘要, 失败原因, 退出码)。退出码 0 表示通过。"""
    gate.begin_preflight()
    try:
        resp = http.request("GET", "/health")
    except TransportError as exc:
        return {}, str(exc), 2
    finally:
        gate.end_preflight()
    if resp.status != 200 or not isinstance(resp.envelope, dict):
        return {}, f"健康检查异常：HTTP {resp.status}", 2
    body = resp.envelope
    if body.get("status") not in ("ok", "degraded"):
        return {}, f"服务状态异常：{body.get('status')}", 3
    if str(body.get("env") or "") != config.target.expected_app_env:
        return (
            {"appEnv": body.get("env"), "status": body.get("status")},
            f"目标环境为 {body.get('env')}，与配置 {config.target.expected_app_env} 不符",
            3,
        )
    if config.target.expected_version and str(body.get("version") or "") != config.target.expected_version:
        return (
            {"appVersion": body.get("version"), "status": body.get("status")},
            f"应用版本为 {body.get('version')}，与配置 {config.target.expected_version} 不符",
            3,
        )
    summary = {
        "status": body.get("status"),
        "version": body.get("version"),
        "env": body.get("env"),
        "build": body.get("build") if isinstance(body.get("build"), dict) else None,
        "agentReady": body.get("agent_ready"),
    }
    return summary, "", 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="生产/GaussDB 独立接口验收（不导入被测项目代码）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--config", required=True, help="验收配置 JSON")
    p.add_argument("--profile", choices=PROFILES, default="readonly", help="执行档位")
    p.add_argument("--case", action="append", help="只执行指定用例编号，可重复")
    p.add_argument("--list", action="store_true", help="列出用例，不发任何请求")
    p.add_argument("--preflight-only", action="store_true", help="只检查目标，不执行用例")
    p.add_argument("--output-dir", help="报告输出根目录")
    p.add_argument("--telemetry", help="外部采集的 CPU/内存/稳定性指标 JSON（覆盖配置 telemetry.path）")
    p.add_argument("--external-findings", help="外部漏洞扫描/渗透测试证据 JSON（覆盖配置 external_findings.path）")
    return p


def _load_optional_json(path: Path | None, label: str) -> tuple[Any, str]:
    """读取外部证据文件；缺失或格式错误返回 (None, 说明)，不伪造数据。"""
    if path is None:
        return None, ""
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except FileNotFoundError:
        return None, f"{label} 文件不存在：{path.name}"
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"{label} 读取失败：{type(exc).__name__}"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2

    specs = all_cases()
    if args.list:
        wanted = set(args.case or [])
        listed = [s for s in specs if not wanted or s.id in wanted]
        payload = [
            {
                "id": s.id,
                "name": s.name,
                "module": s.module,
                "category": s.category,
                "t04Section": s.resolved_section(),
                "c02Item": s.c02_item,
                "standardRequirement": s.standard_requirement,
                "priority": s.priority,
                "profiles": list(s.profiles),
                "readOnly": s.read_only,
                "endpoints": list(s.endpoints),
            }
            for s in listed
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    try:
        selected = _select(specs, args.profile, args.case)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2

    run_id = "ACPT-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:4]
    out_root = Path(args.output_dir or config.section("output").get("dir") or "prod_acceptance_reports")
    out_dir = (out_root / run_id).resolve()
    config_hash = hashlib.sha256(config.source.read_bytes()).hexdigest()

    gate = SafetyGate(config, args.profile)
    block_reason = gate.profile_block_reason()
    cases: list[CaseResult] = []

    http: HttpClient | None = None
    preflight_health: dict[str, Any] = {}
    db_info: dict[str, Any] = {}
    exit_code = 0

    if block_reason:
        cases = [_blocked_result(s, block_reason) for s in selected]
        exit_code = 3
    else:
        try:
            http = HttpClient(config, gate)
        except SafetyViolation as exc:
            block_reason = str(exc)
            cases = [_blocked_result(s, block_reason) for s in selected]
            exit_code = 3

    if http is not None and not cases:
        preflight_health, reason, code = _preflight(http, gate, config)
        if reason:
            cases = [_blocked_result(s, reason) for s in selected]
            exit_code = code
        elif args.preflight_only:
            db = GaussDBCheck(config)
            db_summary: dict[str, Any] = {"configured": db.configured}
            try:
                if db.configured:
                    info = db.preflight()
                    db_summary.update({
                        "isGaussDB": info.get("isGaussDB"),
                        "database": info.get("database"),
                        "archiveSchema": info.get("archiveSchema"),
                        "readOnlyAccount": info.get("readOnlyAccount"),
                    })
                    problems: list[str] = []
                    if not info.get("isGaussDB"):
                        problems.append("未识别为 GaussDB")
                    s = db.settings
                    if s is not None:
                        if info.get("database") != s.database:
                            problems.append(f"数据库名不符：{info.get('database')}")
                        if not {s.archive_schema, s.mes_schema}.issubset(
                            set(info.get("schemasFound") or [])
                        ):
                            problems.append("schema 不完整")
                    if not info.get("readOnlyAccount"):
                        problems.append("数据库账号具备写权限")
                    if problems:
                        db_summary["error"] = "；".join(problems)
                elif config.section("gaussdb").get("enabled"):
                    db_summary["error"] = (
                        db.config_error or "gaussdb.enabled=true，但连接环境变量不完整"
                    )
            except DbUnavailable as exc:
                db_summary["error"] = str(exc)
            except Exception as exc:  # noqa: BLE001 - 预检异常不得让工具崩溃
                db_summary["error"] = f"GaussDB 预检失败：{type(exc).__name__}"
            finally:
                db.close()
            print(json.dumps(
                {"runId": run_id, "target": config.public_summary(),
                 "app": preflight_health, "gaussdb": db_summary},
                ensure_ascii=False, indent=2,
            ))
            return 0 if not db_summary.get("error") else 2

    started_at = utc_now_iso()
    if not cases:
        tokens = TokenStore(config)
        db = GaussDBCheck(config)
        abort = False
        try:
            if args.preflight_only:
                return 0
            if http is None:
                raise RuntimeError("HTTP 客户端未初始化")
            if db.configured:
                try:
                    db_info = db.preflight()
                except DbUnavailable as exc:
                    db_info = {"error": str(exc)}
                except Exception as exc:  # noqa: BLE001 - 预检异常转为报告信息
                    db_info = {"error": f"GaussDB 预检失败：{type(exc).__name__}"}
                db_info["bindingNote"] = (
                    "只读模式未写入验证记录，不能独立证明应用连接与核对连接为同一 GaussDB 实例；"
                    "工具只能确认被核对的数据库是 GaussDB，不能单凭健康接口证明应用实际使用的方言"
                )
            for spec in selected:
                if abort:
                    cases.append(_blocked_result(spec, "安全闸门中止了本轮执行"))
                    continue
                gate.begin_case(spec)
                outcome = Outcome()
                ctx = CaseContext(
                    config=config, http=http, gate=gate, tokens=tokens, db=db,
                    run_id=run_id, spec=spec, outcome=outcome,
                )
                try:
                    result = _run_case(spec, ctx)
                except SafetyViolation as exc:
                    result = _blocked_result(spec, f"安全边界触发：{exc}")
                    abort = True
                    exit_code = 3
                finally:
                    gate.end_case()
                cases.append(result)
                print(
                    f"[{result.verdict.upper()}] {spec.id} {spec.name} ({result.duration_ms}ms)",
                    flush=True,
                )
        finally:
            db.close()

    if not started_at:
        started_at = utc_now_iso()
    finished_at = utc_now_iso()
    if exit_code == 0:
        if any(c.verdict == FAIL for c in cases):
            exit_code = 1
        elif any(c.verdict == BLOCKED for c in cases):
            exit_code = 2

    telemetry_path = (
        Path(args.telemetry).expanduser().resolve()
        if args.telemetry else config.telemetry_path()
    )
    findings_path = (
        Path(args.external_findings).expanduser().resolve()
        if args.external_findings else config.external_findings_path()
    )
    telemetry_data, telemetry_note = _load_optional_json(telemetry_path, "telemetry")
    findings_data, findings_note = _load_optional_json(findings_path, "external_findings")

    metadata = {
        "runId": run_id,
        "toolVersion": TOOL_VERSION,
        "schemaVersion": "1.1",
        "profile": args.profile,
        "configSha256": config_hash,
        "startedAt": started_at,
        "finishedAt": finished_at,
        "target": config.public_summary(),
        "report": config.report_meta(),
        "telemetry": telemetry_data,
        "telemetryNote": telemetry_note,
        "externalFindings": findings_data,
        "externalFindingsNote": findings_note,
        "app": preflight_health,
        "gaussdb": {
            "isGaussDB": db_info.get("isGaussDB"),
            "serverVersion": db_info.get("serverVersion"),
            "database": db_info.get("database"),
            "archiveSchema": db_info.get("archiveSchema"),
            "mesSchema": db_info.get("mesSchema"),
            "readOnlyAccount": db_info.get("readOnlyAccount"),
            "bindingNote": db_info.get("bindingNote") or db_info.get("error"),
        },
    }
    paths = write_reports(out_dir, metadata=metadata, cases=cases)
    summary = summarize(cases)
    print(
        f"汇总：共 {summary['total']} 个用例，执行 {summary['executed']} 个，"
        f"通过 {summary['passed']}，失败 {summary['failed']}，"
        f"阻塞 {summary['blocked']}，不适用 {summary['skipped']}，"
        f"未交付 {summary['notDelivered']}"
    )
    failed_ids = [c.spec.id for c in cases if c.verdict == FAIL]
    if failed_ids:
        print("结论：存在失败项（" + "、".join(failed_ids) + "），不满足全部通过条件。")
    elif summary["executed"]:
        tail = "；阻塞/未交付项未形成验证证据" if summary["blocked"] or summary["notDelivered"] else ""
        print("结论：已执行范围内未发现失败项" + tail + "。")
    else:
        print("结论：本轮没有形成有效执行结果。")
    print(f"报告目录：{out_dir}")
    print(f"结果 JSON：{paths['result']}")
    print(f"报告片段：{paths['fragments']}")
    print(f"报告草稿：{paths['draft']}")
    print(f"退出码：{exit_code}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
