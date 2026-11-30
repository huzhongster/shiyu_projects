#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""接口冒烟验收脚本（纯标准库，可直接 python 运行，也可被 pytest 收集）。

设计原则
--------
1. **只依赖 HTTP**：不 import ``server``，不碰 MySQL/InfluxDB 客户端，
   这样可以验证「部署后的真实进程」而不是「测试进程内的对象」。
2. **覆盖 openapi.json 里的每一个 operation**：脚本启动时先把
   ``GET /openapi.json`` 抓下来，和本文件登记过的用例做**双向差集**，
   少测一条或多测一条都会失败 —— 防止新增路由后忘了补测试。
3. **自清理**：写入的会话 / 规格限 / 上传文件在结束时删干净，
   共享的 ``conf/cc_spec_limits.json`` 与 ``conversation_archive`` 不留痕。

用法::

    python tests/test_api_smoke.py                 # 默认 127.0.0.1:8020
    python tests/test_api_smoke.py --with-chat     # 连真实大模型，验收 /chat 与 /chat/stream
    CC_TEST_BASE=http://127.0.0.1:8020 python tests/test_api_smoke.py
    python tests/test_api_smoke.py -v              # 打印每条响应摘要
    python -m pytest tests/test_api_smoke.py -q    # pytest 模式（默认不跑对话接口）
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = os.environ.get("CC_TEST_BASE", "http://127.0.0.1:8020").rstrip("/")

# 技能数不再写死：直接数 skills/cc-*/SKILL.md。
# 写死会让「新增一个技能」变成「必须改测试」，而技能数量本身不是契约。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SKILL_DIR = os.path.join(_REPO_ROOT, "skills")
SKILL_COUNT = len([d for d in os.listdir(_SKILL_DIR)
                   if d.startswith("cc-") and
                   os.path.isfile(os.path.join(_SKILL_DIR, d, "SKILL.md"))]) \
    if os.path.isdir(_SKILL_DIR) else 0

# 用于打样的一条真实数据：11#布勒压铸机，周期时间（13 个可分析点里数据量最大）
DEV = "SP-YZ-JQ0443"
PARAM = "PW_T_CYC"
# 长城现场只有 2026-08-01 一天数据
DAY_START = "2026-08-01T00:00:00+08:00"
DAY_END = "2026-08-02T00:00:00+08:00"
# 纯日期形式（最容易被前端直接传进来）：stop 必须被补成当天 23:59:59，
# 否则同一天的 start/end 构成零宽区间，Flux 报 empty range → HTTP 500。
DAY_DATE = DAY_START[:10]

_VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv
# 对话接口会真的调大模型（耗时 + 费用），默认跳过，显式加 --with-chat 才跑
_WITH_CHAT = "--with-chat" in sys.argv or os.environ.get("CC_TEST_CHAT") == "1"

# SSE 事件契约（routes/chat_routes.py 模块文档里的 14 种固定事件 + 1 种条件事件
# reasoning；旧版 knowledge_supplement 已删除）
SSE_EVENT_TYPES = {
    "status", "log", "llm_start", "llm_end", "tool_start", "tool_end",
    "subagent_start", "subagent_thinking", "subagent_end", "token",
    "full_text", "done", "error", "reasoning",
    "attachment_parse",
}


# ────────────────────────── HTTP 小工具 ──────────────────────────

def request(method, path, body=None, raw=None, ctype=None):
    """返回 ``(status, payload, headers)``；不抛异常，全天候 200/4xx/5xx 都能断言。"""
    data = json.dumps(body).encode() if body is not None else raw
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", ctype or "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, _decode(resp.read()), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, _decode(exc.read()), dict(exc.headers or {})
    except urllib.error.URLError as exc:  # 服务没起来
        raise SystemExit(f"连不上 {BASE}：{exc}")


def _decode(payload):
    text = payload.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def multipart(files):
    """files: [(field_name, filename, bytes)]"""
    boundary = "----ccsmoke" + uuid.uuid4().hex[:10]
    parts = []
    for field, name, content in files:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
            f'filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            + content
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


# ────────────────────────── 断言与记账 ──────────────────────────

RESULTS = []  # [(操作, 期望, 实际, 是否通过, 摘要)]
SKIPPED = []  # [(操作, 调用, 跳过原因)]


def check(key, method, path, expect=200, body=None, raw=None, ctype=None, note=""):
    status, payload, _ = request(method, path, body=body, raw=raw, ctype=ctype)
    ok = status == expect
    brief = _brief(payload)
    RESULTS.append((key, f"{method} {path}", f"{status} (期望 {expect})", ok, brief if not ok else note or brief))
    if _VERBOSE or not ok:
        mark = "✓" if ok else "✗"
        print(f"  {mark} {method:6} {path[:62]:64} {status}  {brief}")
    return status, payload


def _brief(payload, limit=90):
    """给一条响应提取最像人话的一句，方便判断语义对不对（不只是看状态码）。"""
    if not isinstance(payload, dict):
        return str(payload)[:limit].replace("\n", " ")
    # 优先展示业务语义字段
    for key in ("status", "message", "detail", "error", "reason"):
        if payload.get(key) not in (None, "", []):
            return f"{key}={str(payload[key])[:limit]}"
    for key in ("total", "count", "success", "ok"):
        if key in payload:
            return f"{key}={payload[key]}"
    return "keys=" + ",".join(list(payload)[:6])


# ────────────────────────── 分组用例 ──────────────────────────

TESTED_KEYS = []  # 登记用过的 (method, path template)，用于和 openapi 对账


def k(method, template):
    TESTED_KEYS.append((method.lower(), template))
    return f"{method} {template}"


def case_system():
    print("[系统] /health /download")
    check(k("GET", "/health"), "GET", "/health", note="存活探针")
    check(k("GET", "/health"), "GET", "/health?deep=1", note="深探针（查 DB/TSDB）")

    # /download 白名单：先造一个合法产物，再验证越权被拒
    tid = "smoke-dl-" + uuid.uuid4().hex[:8]
    rel = f"log/output/{tid}/probe.md"
    os.makedirs(os.path.dirname(rel), exist_ok=True)
    with open(rel, "w", encoding="utf-8") as fh:
        fh.write("# 探针\n")
    check(k("GET", "/download"), "GET", f"/download?filename={urllib.parse.quote(rel)}", note="白名单内可下载")
    # 越权路径：绝对路径在形态 1 就被拒，basename 兜底只在白名单根内查找 → 落到 404。
    # 判断口径是「绝不 200」，而不是具体 403/404（404 不泄露文件是否存在，更好）。
    check(k("GET", "/download"), "GET", "/download?filename=/etc/passwd", expect=404, note="绝对路径必须拒绝")
    check(k("GET", "/download"), "GET", "/download?filename=../../etc/passwd", expect=404, note="路径穿越必须拒绝")
    check(k("GET", "/download"), "GET", "/download?filename=log/output/nope/x.md", expect=404, note="不存在必须 404")
    # 后缀不在白名单 → 403（唯一的 403 分支）
    bad_rel = f"log/output/{tid}/probe.bin"
    with open(bad_rel, "wb") as fh:
        fh.write(b"\x00")
    check(k("GET", "/download"), "GET", f"/download?filename={urllib.parse.quote(bad_rel)}",
          expect=403, note="后缀白名单必须生效")
    os.remove(bad_rel)

    # ── 产物交付链路回归（报告卡片依赖，见 api_docs/report_download_frontend.md）──
    # 1) 新增后缀 .docx 必须在白名单内（周报/报告导出 Word）
    docx_rel = f"log/output/{tid}/probe.docx"
    with open(docx_rel, "wb") as fh:
        fh.write(b"PK\x03\x04fake-docx")
    check(k("GET", "/download"), "GET", f"/download?filename={urllib.parse.quote(docx_rel)}",
          note=".docx 在白名单内可下载")
    os.remove(docx_rel)

    # 2) 技能产物目录 tmp/skills_report 也要能下载，否则技能报告用户拿不到
    skill_rel = f"tmp/skills_report/smoke-{uuid.uuid4().hex[:8]}.md"
    os.makedirs(os.path.dirname(skill_rel), exist_ok=True)
    with open(skill_rel, "w", encoding="utf-8") as fh:
        fh.write("# 技能报告\n")
    check(k("GET", "/download"), "GET", f"/download?filename={urllib.parse.quote(skill_rel)}",
          note="技能产物目录可下载")
    os.remove(skill_rel)

    # 3) 中文文件名 + inline=1：手写 Content-Disposition 会 latin-1 编码失败（曾 500），
    #    改由 Starlette 发 RFC 5987 的 filename*=utf-8''…
    cjk_rel = f"log/output/{tid}/压射位置分析报告.html"
    with open(cjk_rel, "w", encoding="utf-8") as fh:
        fh.write("<h1>报告</h1>")
    status, _, headers = request(
        "GET", f"/download?filename={urllib.parse.quote(cjk_rel)}&inline=1")
    disp = headers.get("Content-Disposition") or headers.get("content-disposition") or ""
    ok = status == 200 and disp.startswith("inline") and "filename*=utf-8''" in disp
    RESULTS.append((k("GET", "/download"), "GET /download (中文名 inline)",
                    f"{status} {disp[:70]}", ok, "inline + RFC5987 中文文件名"))
    if _VERBOSE or not ok:
        print(f"  {'✓' if ok else '✗'} 中文名 inline 预览 {status}  {disp[:70]}")
    os.remove(cjk_rel)

    os.remove(rel)
    os.rmdir(os.path.dirname(rel))


def case_ts():
    print("[时序] /api/ts/* （13 个）")
    q = f"start={urllib.parse.quote(DAY_START)}&end={urllib.parse.quote(DAY_END)}"
    check(k("GET", "/api/ts/config"), "GET", "/api/ts/config")
    s, d = check(k("GET", "/api/ts/devices"), "GET", "/api/ts/devices")
    assert isinstance(d.get("devices"), list) and len(d["devices"]) == 4, "设备数应为 4"
    check(k("GET", "/api/ts/devices/{device_id}"), "GET", f"/api/ts/devices/{DEV}")
    check(k("GET", "/api/ts/devices/{device_id}/points"), "GET", f"/api/ts/devices/{DEV}/points")
    check(k("GET", "/api/ts/devices/{device_id}/points"), "GET", f"/api/ts/devices/{DEV}/points?usable_only=1")
    check(k("GET", "/api/ts/devices/{device_id}/points/{param}"), "GET", f"/api/ts/devices/{DEV}/points/{PARAM}")
    check(k("GET", "/api/ts/devices/{device_id}/points/{param}"), "GET",
          f"/api/ts/devices/{DEV}/points/NO_SUCH_PARAM", expect=404, note="未知点位必须 404")
    check(k("GET", "/api/ts/devices/{device_id}/data"), "GET", f"/api/ts/devices/{DEV}/data?{q}&params={PARAM}&limit=100")
    check(k("GET", "/api/ts/devices/{device_id}/aggregate"), "GET",
          f"/api/ts/devices/{DEV}/aggregate?{q}&params={PARAM}&window=10m&fn=mean")
    check(k("GET", "/api/ts/devices/{device_id}/latest"), "GET", f"/api/ts/devices/{DEV}/latest?params={PARAM}")
    check(k("GET", "/api/ts/devices/{device_id}/stats"), "GET", f"/api/ts/devices/{DEV}/stats?{q}&params={PARAM}")
    check(k("GET", "/api/ts/devices/{device_id}/samples"), "GET",
          f"/api/ts/devices/{DEV}/samples?param={PARAM}&{q}&with_values=0")
    check(k("GET", "/api/ts/devices/{device_id}/readiness"), "GET", f"/api/ts/devices/{DEV}/readiness?param={PARAM}&{q}")
    check(k("GET", "/api/ts/range"), "GET", "/api/ts/range")
    check(k("GET", "/api/ts/line"), "GET", "/api/ts/line")


def case_quality():
    print("[质量] /api/quality/* （23 个）")
    bucket_dev, bucket_field = DEV, PARAM
    created = {"flag": False}

    check(k("GET", "/api/quality/storage"), "GET", "/api/quality/storage")
    check(k("GET", "/api/quality/overview"), "GET", "/api/quality/overview")
    check(k("GET", "/api/quality/specifications"), "GET", "/api/quality/specifications")
    # 规范限覆盖率：78 个点位里到底有几个能算 Cp/Cpk（改造后核心验收面）
    s, cov = check(k("GET", "/api/quality/specifications/coverage"), "GET",
                   "/api/quality/specifications/coverage")
    if s == 200:
        totals = cov.get("totals") or {}
        RESULTS.append(("覆盖率", "规范限覆盖率自洽",
                        f"has_spec={totals.get('has_spec_count')}/{totals.get('point_count')}",
                        totals.get("has_spec_count") is not None
                        and totals.get("point_count") == (
                            (totals.get("has_spec_count") or 0)
                            + (totals.get("missing_count") or 0)),
                        f"coverage={totals.get('coverage')}"))

    # 派生限预览：**dry_run 必须是默认值**，否则冒烟测试会往 conf 里写东西
    check(k("POST", "/api/quality/specifications/bootstrap"), "POST",
          "/api/quality/specifications/bootstrap",
          body={"device_id": bucket_dev, "dry_run": True}, note="只预览不写入")

    # ── 规格限 CRUD：写入 → 读回 → 改 → 删（删完必须回到 null）──
    # 注意：该点位可能已经有「一键生成」写下的派生限。跑完必须原样写回，
    # 否则冒烟测试会把 conf/cc_spec_limits.json 洗掉（不干净）。
    raw = request("GET", f"/api/quality/specifications/{bucket_dev}/{bucket_field}?raw=true")[1]
    prior = (raw or {}).get("spec") if isinstance(raw, dict) else None
    prior = prior if isinstance(prior, dict) else None
    if prior:
        check(k("DELETE", "/api/quality/specifications/{device_id}/{metric_field}"), "DELETE",
              f"/api/quality/specifications/{bucket_dev}/{bucket_field}",
              note="清场（原有限值已暂存，结束时复原）")

    spec_body = {
        "device_id": bucket_dev, "metric_field": bucket_field,
        "lsl": 60.0, "usl": 80.0, "target": 70.0,
        "unit": "s", "enabled": True, "updated_by": "api-smoke",
    }
    s, _ = check(k("POST", "/api/quality/specifications"), "POST", "/api/quality/specifications",
                 body=spec_body, note="写入规格限")
    created["flag"] = s == 200

    if created["flag"]:
        check(k("GET", "/api/quality/specifications/meta/{device_id}"), "GET",
              f"/api/quality/specifications/meta/{bucket_dev}")
        check(k("GET", "/api/quality/specifications/{device_id}/{metric_field}"), "GET",
              f"/api/quality/specifications/{bucket_dev}/{bucket_field}")

        # 有规格限 → 能力指数必须给出 cp/cpk，且必须带前提体检结果。
        # 注意字段名是 cpk_value / cp_value（不是 cpk / cp），这是 _calc 实现的口径。
        s, d = check(k("GET", "/api/quality/capability/index/{device_id}/{metric_field}"), "GET",
                     f"/api/quality/capability/index/{bucket_dev}/{bucket_field}?calculate=1&persist=0")
        if s == 200 and d.get("status") == "ok":
            assert d.get("cpk_value") is not None, "status=ok 却没给出 cpk_value（口径是否改了？）"
            # 诚实性铁律回归守卫：PW_T_CYC 实测双峰（谷底 9%）+ 自相关 0.961，
            # 算术上算得出 cpk，但必须降级并显式说明「不能当能力结论用」。
            caveats = [c["code"] for c in (d.get("caveats") or [])]
            honest = d.get("confidence") == "low" and "bimodal" in caveats and "autocorrelated" in caveats
            RESULTS.append(("诚实性", "能力指数前提体检", f"confidence={d.get('confidence')} caveats={caveats}",
                            honest, f"cpk={d.get('cpk_value')}（仅供参考）"))
            assert honest, f"诚实性铁律失守：confidence={d.get('confidence')} caveats={caveats}"
            assert "不能当能力结论用" in (d.get("note") or ""), "note 缺少降级说明"

        check(k("PUT", "/api/quality/specifications/{device_id}/{metric_field}"), "PUT",
              f"/api/quality/specifications/{bucket_dev}/{bucket_field}", body={"usl": 82.0})

        # ── SPC ──
        check(k("GET", "/api/quality/spc/rules"), "GET", "/api/quality/spc/rules")
        check(k("GET", "/api/quality/spc/describe/{device_id}/{metric_field}"), "GET",
              f"/api/quality/spc/describe/{bucket_dev}/{bucket_field}")
        s, d = check(k("GET", "/api/quality/spc/control-limits/{device_id}/{metric_field}"), "GET",
                     f"/api/quality/spc/control-limits/{bucket_dev}/{bucket_field}?save=0")
        if s == 200:
            # _caveats 的 SPC 侧镜像：强自相关必须回显
            assert "autocorr1" in d or d.get("kind"), "控制限响应缺少诊断字段"
        check(k("GET", "/api/quality/spc/chart-data/{device_id}/{metric_field}"), "GET",
              f"/api/quality/spc/chart-data/{bucket_dev}/{bucket_field}")
        check(k("POST", "/api/quality/spc/calculate/{device_id}/{metric_field}"), "POST",
              f"/api/quality/spc/calculate/{bucket_dev}/{bucket_field}?save=0", body={})
        check(k("GET", "/api/quality/spc/history/{device_id}/{metric_field}"), "GET",
              f"/api/quality/spc/history/{bucket_dev}/{bucket_field}")

        # ── 时间窗回归（纯日期 / 反向区间）──
        check(k("GET", "/api/quality/spc/control-limits/{device_id}/{metric_field}"), "GET",
              f"/api/quality/spc/control-limits/{bucket_dev}/{bucket_field}"
              f"?start={DAY_DATE}&end={DAY_DATE}", note="纯日期窗口")
        check(k("GET", "/api/quality/spc/chart-data/{device_id}/{metric_field}"), "GET",
              f"/api/quality/spc/chart-data/{bucket_dev}/{bucket_field}"
              f"?start={DAY_DATE}&end={DAY_DATE}", note="纯日期窗口")
        check(k("GET", "/api/quality/capability/distribution/{device_id}/{metric_field}"), "GET",
              f"/api/quality/capability/distribution/{bucket_dev}/{bucket_field}"
              f"?start={DAY_DATE}&end={DAY_DATE}", note="纯日期窗口")
        check(k("GET", "/api/quality/spc/control-limits/{device_id}/{metric_field}"), "GET",
              f"/api/quality/spc/control-limits/{bucket_dev}/{bucket_field}"
              f"?start={DAY_DATE}%2012:00:00&end={DAY_DATE}%2010:00:00", expect=400,
              note="反向窗口必须 400")

        # ── 能力指数全家族 ──
        check(k("GET", "/api/quality/capability/trend/{device_id}/{metric_field}"), "GET",
              f"/api/quality/capability/trend/{bucket_dev}/{bucket_field}")
        check(k("GET", "/api/quality/capability/distribution/{device_id}/{metric_field}"), "GET",
              f"/api/quality/capability/distribution/{bucket_dev}/{bucket_field}")
        check(k("POST", "/api/quality/capability/calculate/{device_id}/{metric_field}"), "POST",
              f"/api/quality/capability/calculate/{bucket_dev}/{bucket_field}?persist=0")
        check(k("POST", "/api/quality/capability/calculate-all"), "POST",
              "/api/quality/capability/calculate-all?persist=0&limit=5")
        check(k("GET", "/api/quality/capability/dashboard"), "GET", "/api/quality/capability/dashboard")

        # ── 单点位画像：一次请求拿全（分布 + CPK/CMK + 控制线 + 超限）──
        s, pr = check(k("GET", "/api/quality/capability/point-profile/{device_id}/{metric_field}"),
                      "GET",
                      f"/api/quality/capability/point-profile/{bucket_dev}/{bucket_field}"
                      f"?with_series=true&series_limit=100")
        if s == 200:
            cap_c, cap_k = pr.get("capability") or {}, pr.get("capability_cmk") or {}
            # 分布侧必须有可直接作图的直方图 + 正态曲线
            hist = (pr.get("distribution") or {}).get("histogram") or {}
            fit = (pr.get("distribution") or {}).get("fit") or {}
            RESULTS.append(("点位画像", "分布作图数据齐备",
                            f"hist={len(hist.get('counts') or [])} fit_pdf={len(fit.get('pdf') or [])}",
                            bool(hist.get("counts")) and bool(fit.get("pdf")),
                            "直方图 + 正态拟合"))
            # 职责分离：CPK 与 CMK 必须是两套 σ 口径（改造前两者恒等，是缺陷 D4）。
            # 注意不能在 PW_T_CYC 上断言 —— 它是「平台+跳变」型，组内 σ 被可信度
            # 闸门回退成整体 σ，两个数本来就该相等（这是正确行为，不是缺陷）。
            # RE_S_I_A 数据量大、子组内真有波动，两个口径才是分开的。
            s, pr2 = check(k("GET", "/api/quality/capability/point-profile/{device_id}/{metric_field}"),
                           "GET",
                           f"/api/quality/capability/point-profile/{bucket_dev}/RE_S_I_A"
                           f"?with_series=false&index_types=CPK,CMK", note="σ 口径分离打样")
            if s == 200:
                c2, k2 = pr2.get("capability") or {}, pr2.get("capability_cmk") or {}
                distinct = (c2.get("sigma_short") or 0) != (k2.get("sigma_short") or 0)
                RESULTS.append(("点位画像", "CPK 与 CMK 不共用 σ 口径",
                                f"cpk_sigma={round(c2.get('sigma_short') or 0, 3)} "
                                f"cmk_sigma={round(k2.get('sigma_short') or 0, 3)}",
                                distinct,
                                f"cpk={c2.get('cpk')} cmk={k2.get('cmk')}"))
            # 诚实性：试运行限下不许出「通过/不通过」结论
            spec = pr.get("spec") or {}
            if spec.get("has_spec") and not spec.get("acceptance_allowed"):
                RESULTS.append(("诚实性", "试运行限不得判合格",
                                f"limit_class={spec.get('limit_class')}",
                                cap_k.get("cmk_verdict") is None,
                                "cmk_verdict 必须为 null"))
            # 单边规格：Cp 可以缺，但绝不能是 0 冒充满分
            if spec.get("has_spec") and (spec.get("lsl") is None or spec.get("usl") is None):
                RESULTS.append(("诚实性", "单边规格 Cp 必须为 null",
                                f"cp={cap_c.get('cp')}", cap_c.get("cp") is None,
                                "null ≠ 0"))
            assert pr.get("window"), "缺少 window 元信息（前端滑动窗口依赖它）"

        # 收尾：删掉本次写入的规格限
        check(k("DELETE", "/api/quality/specifications/{device_id}/{metric_field}"), "DELETE",
              f"/api/quality/specifications/{bucket_dev}/{bucket_field}")
        # 原本存在派生限 → 原样写回。注意刚才 DELETE 了，所以只能用 POST 重建
        # （PUT 要求条目已存在，会 404）。占位不恢复的话，跑一次冒烟测试
        # 就把「一键生成」的 20 条试运行限洗没了。
        if prior:
            restore = {kk: prior.get(kk) for kk in (
                "lsl", "usl", "target", "unit", "sourceType", "limitClass",
                "requiresReview", "enabled", "remark", "k", "targetCpk",
                "autoGenerated", "baselineStart", "baselineEnd", "baselineN",
                "baselineOutRatio", "sigmaMethod",
            ) if prior.get(kk) is not None}
            restore.update({"device_id": bucket_dev, "metric_field": bucket_field})
            s2, _ = check(k("POST", "/api/quality/specifications"), "POST",
                          "/api/quality/specifications", body=restore, note="复原派生限")
        s, d = request("GET", f"/api/quality/specifications/{bucket_dev}/{bucket_field}")[:2]
        want = prior.get("lsl") if prior else None
        RESULTS.append(("清理", "规格限已复原", f"lsl={_pick(d, 'lsl')}（期望 {want}）",
                        _pick(d, "lsl") == want, "跑完不留痕"))
        # 复原后不允许被升格成工程限（否则派生限就能判合格了）
        if prior and prior.get("limitClass") == "provisional":
            RESULTS.append(("清理", "复原后仍是试运行限",
                            f"limit_class={_pick(d, 'limit_class')}",
                            _pick(d, "limit_class") == "provisional"
                            and _pick(d, "acceptance_allowed") is False,
                            "acceptance_allowed 必须为 false"))
    else:
        RESULTS.append(("失败", "规格限写入失败，CRUD 全链路未验证", "-", False, "后续用例跳过"))


def _pick(payload, key):
    if not isinstance(payload, dict):
        return None
    if key in payload:
        return payload[key]
    for holder in ("spec", "data", "item"):
        sub = payload.get(holder)
        if isinstance(sub, dict) and key in sub:
            return sub[key]
    return None


def case_conversation():
    print("[会话] /conversations （5 个）")
    uid = uuid.uuid4().hex[:8]
    tid = f"smoke-{uid}"
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from db_archive import save_message  # 复用产品代码，避免手写 SQL

    save_message(tid, f"u-{uid}", "user", "11#压铸机 PW_T_CYC 波动为什么大？")
    save_message(tid, f"a-{uid}", "assistant", "# 结论\n\n冻结前缀导致。",
                 metadata={"artifacts": [{"name": "report.md", "url": "/download?filename=x"}]})
    out_dir = os.path.join("log", "output", tid)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("# 报告\n")

    check(k("GET", "/conversations"), "GET", "/conversations?page=1&page_size=5")

    s, d = check(k("GET", "/conversations/{thread_id}"), "GET", f"/conversations/{tid}")
    assert s == 200 and d.get("total") == 2, f"消息数应为 2，实际 {d.get('total')}"
    assert [m["role"] for m in d["data"]] == ["user", "assistant"], "消息顺序/角色不对"

    check(k("GET", "/conversations/{thread_id}/export"), "GET", f"/conversations/{tid}/export?format=markdown")
    check(k("GET", "/conversations/{thread_id}/export"), "GET", f"/conversations/{tid}/export?format=json")
    check(k("GET", "/conversations/{thread_id}/export"), "GET", f"/conversations/{tid}/export?format=xml",
          expect=400, note="非法 format 必须 400")
    check(k("GET", "/conversations/{thread_id}"), "GET", "/conversations/no-such-thread", expect=404)

    # 批量删除：先验证空列表被拒，再验证真删 + 产物目录被清
    check(k("POST", "/conversations/batch-delete"), "POST", "/conversations/batch-delete",
          body={"thread_ids": []}, expect=422, note="空列表必须 422")
    s, d = check(k("POST", "/conversations/batch-delete"), "POST", "/conversations/batch-delete",
                 body={"thread_ids": [tid]})
    gone = not os.path.isdir(out_dir)
    RESULTS.append(("产物联动", "batch-delete 清 log/output/{tid}", f"目录消失={gone}", gone, "附属目录已清理"))

    # 单条删除也走一遍（用新会话，避免和上面的重复）
    tid2 = f"smoke-{uid}-2"
    save_message(tid2, f"u2-{uid}", "user", "占位")
    check(k("DELETE", "/conversations/{thread_id}"), "DELETE", f"/conversations/{tid2}")


def case_portal():
    print("[门户] /api/portal/* /api/chat/* （5 个）")
    s, st = check(k("GET", "/api/portal/status"), "GET", "/api/portal/status")
    assert st.get("auth") == "disabled", "单机版必须是 auth=disabled"
    # 期望值由 skills/cc-*/SKILL.md 现数出来，下限 13 兜住「技能被误删」
    assert st.get("skills_count") == SKILL_COUNT, (
        f"技能数应为 {SKILL_COUNT}（skills/cc-*/SKILL.md 的数量），实际 {st.get('skills_count')}")
    assert SKILL_COUNT >= 13, f"技能数下限 13，实际只有 {SKILL_COUNT}"
    check(k("GET", "/api/portal/storage"), "GET", "/api/portal/storage")

    payload, ctype = multipart([
        ("files", "ok.csv", b"t,v\n1,2\n3,4\n"),
        ("files", "bad.exe", b"MZ\x90\x00"),
    ])
    s, d = check(k("POST", "/api/chat/upload"), "POST", "/api/chat/upload", raw=payload, ctype=ctype,
                 note="部分失败不整体失败")
    assert len(d.get("files") or []) == 1 and len(d.get("failures") or []) == 1, "应 1 成功 1 失败"

    # 上传结果必须带 path：前端附件条用 path 走 /download 取字节（url 里的 host
    # 经 dev 代理会被改写成 127.0.0.1，远程浏览器打不开）
    up = d["files"][0]
    RESULTS.append((k("POST", "/api/chat/upload"), "上传结果含 path/url",
                    f"path={up.get('path')}",
                    bool(up.get("path")) and str(up.get("path")).startswith("data/uploads/"),
                    "path 为相对项目根路径"))

    # 多媒体附件契约：解析结果（parseStatus/kind/summaryLine/rows）随上传一起返回，
    # 前端 chips、用户气泡、SSE 的 attachment_parse 事件都吃这些字段。
    RESULTS.append((k("POST", "/api/chat/upload"), "上传结果含解析字段",
                    f"kind={up.get('kind')} parseStatus={up.get('parseStatus')} "
                    f"rows={up.get('rows')} summaryLine={up.get('summaryLine')}",
                    up.get("kind") in ("image", "document")
                    and up.get("parseStatus") in ("ready", "failed")
                    and str(up.get("summaryLine") or "") != "",
                    "kind/parseStatus/summaryLine 齐备（失败也要有原因摘要）"))
    lim = d.get("limits") or {}
    RESULTS.append((k("POST", "/api/chat/upload"), "上传响应含 limits",
                    f"limits={lim}",
                    int(lim.get("maxFiles") or 0) >= 1 and float(lim.get("maxMb") or 0) > 0,
                    "前端据此做上传前校验，避免白传"))
    slims = st.get("limits") or {}
    for key in ("maxImages", "maxDocs", "maxFiles", "maxMb", "maxImageMb", "allowedExts"):
        RESULTS.append((k("GET", "/api/portal/status"), "status 含 limits",
                        f"{key}={slims.get(key)}", key in slims,
                        "/api/portal/status 也要给出限额（前端 chips 的前置校验）"))

    fid = d["files"][0]["file_id"]
    check(k("GET", "/api/chat/files/{file_id}"), "GET", f"/api/chat/files/{fid}")
    check(k("DELETE", "/api/chat/files/{file_id}"), "DELETE", f"/api/chat/files/{fid}")
    check(k("GET", "/api/chat/files/{file_id}"), "GET", f"/api/chat/files/{fid}", expect=404,
          note="删除后必须 404")


# ────────────────────────── P4/P5：对话 + 用量 + 人效 ──────────────────────────

def skip(key, method, path, reason=""):
    """登记该 operation 但本轮不执行（对账仍视为已覆盖，汇总里单列跳过）。"""
    k(method, path)
    SKIPPED.append((key, f"{method} {path}", reason))
    print(f"  - {method:6} {path[:62]:64} SKIP  {reason}")


def sse(path, body, timeout=300):
    """POST 一个 SSE 接口，返回 ``(status, [event, ...])``。"""
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    events = []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            for raw in resp:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload in ("", "[DONE]"):
                    continue
                try:
                    events.append(json.loads(payload))
                except json.JSONDecodeError:
                    pass
            return status, events
    except urllib.error.HTTPError as exc:
        return exc.code, events


def case_chat():
    """P4 对话主链路。

    默认**跳过**：这两条接口会真的调一次大模型（产生费用、耗时数秒），
    不适合放进每次回归。要验收时显式打开::

        python tests/test_api_smoke.py --with-chat
        CC_TEST_CHAT=1 python tests/test_api_smoke.py
    """
    print("[对话] /chat /chat/stream （2 个）")
    if not _WITH_CHAT:
        skip("对话主链路", "POST", "/chat", "需真实 LLM 调用，加 --with-chat 才跑")
        skip("对话主链路", "POST", "/chat/stream", "需真实 LLM 调用，加 --with-chat 才跑")
        return

    # ── ① 非流式 ──
    s, d = check(k("POST", "/chat"), "POST", "/chat",
                 body={"query": "用一句话说明 Cpk 与 Ppk 的区别", "language": "zh"},
                 note="非流式对话")
    assert s == 200 and isinstance(d, dict), f"/chat 应 200 且返回 JSON，实际 {s}"
    answer = d.get("answer") or ""
    assert answer.strip(), "/chat 必须返回非空 answer"
    tid = d.get("thread_id") or ""
    assert tid, "/chat 必须返回 thread_id"

    tu = d.get("token_usage") or {}
    # 旧版内部知识补充字段必须彻底消失
    RESULTS.append(("无内部知识字段", "/chat 不再返回 knowledge_supplement",
                    f"present={'knowledge_supplement' in d}",
                    "knowledge_supplement" not in d,
                    ""))
    cs = d.get("conclusion_status")
    RESULTS.append(("结论状态", "/chat 返回 conclusion_status（status 必须合法）",
                    f"status={(cs or {}).get('status')}",
                    isinstance(cs, dict) and cs.get("status") in {
                        "valid", "partial", "no_valid_conclusion", "unknown",
                    },
                    f"codes={(cs or {}).get('trigger_codes')}"))
    forbidden_keys = {"topics", "supplement_present", "supplement_generated_by",
                      "fallback_attempted", "needs_supplement"}
    RESULTS.append(("结论状态无补充字段", "conclusion_status 不再含 supplement 字段",
                    f"keys={sorted((cs or {}).keys())}",
                    isinstance(cs, dict) and not (forbidden_keys & set(cs)),
                    ""))
    RESULTS.append(("对话用量", "/chat 采集到真实 token 用量",
                    f"prompt={tu.get('prompt_tokens')} completion={tu.get('completion_tokens')}",
                    (tu.get("prompt_tokens") or 0) > 0 and (tu.get("completion_tokens") or 0) > 0,
                    f"llm_call_count={tu.get('llm_call_count')} model={tu.get('model')}"))
    eff = d.get("efficiency") or {}
    RESULTS.append(("人效价值", "/chat 返回 saved_hours / saved_value",
                    f"saved_hours={eff.get('saved_hours')} saved_value={eff.get('saved_value')}",
                    eff.get("saved_hours") is not None and eff.get("saved_value") is not None,
                    f"multiplier_key={eff.get('multiplier_key')}"))
    check(k("GET", "/conversations/{thread_id}"), "GET", f"/conversations/{tid}",
          note="done.thread_id 必须已归档")

    # ── ② 流式 ──
    status, events = sse("/chat/stream", {"query": "用一句话说明 CPK 的含义", "language": "zh"})
    RESULTS.append((k("POST", "/chat/stream"), "POST /chat/stream", f"{status} (期望 200)",
                    status == 200, f"{len(events)} 个事件"))
    types_ = [e.get("type") for e in events]
    unknown = sorted({t for t in types_ if t not in SSE_EVENT_TYPES})
    RESULTS.append(("SSE 契约", "事件类型均在文档契约内", f"未知类型={unknown}", not unknown,
                    f"出现 {len(set(types_))} 种：{sorted(set(types_))}"))
    RESULTS.append(("SSE 终止", "以 done 结束（done 或 error 二选一）",
                    f"末事件={types_[-1] if types_ else None}",
                    bool(types_) and types_[-1] in ("done", "error"), ""))
    if types_ and types_[-1] == "done":
        full = [e for e in events if e.get("type") == "full_text"]
        RESULTS.append(("SSE 正文", "full_text 非空且在 done 之前",
                        f"{len(full)} 条", bool(full) and bool((full[0].get("text") or "").strip()),
                        f"正文 {len((full[0].get('text') or '')) if full else 0} 字"))
        # 旧版内部知识补充事件必须彻底消失
        know = [e for e in events if e.get("type") == "knowledge_supplement"]
        RESULTS.append(("无内部知识事件", "SSE 不再出现 knowledge_supplement 事件",
                        f"count={len(know)}", not know, ""))
        done = events[-1]
        stid = done.get("thread_id") or ""
        RESULTS.append(("SSE 归档", "done.thread_id 可查", f"thread_id={stid}", bool(stid), ""))
        dcs = done.get("conclusion_status")
        RESULTS.append(("SSE 结论状态", "done.conclusion_status 存在且 status 合法",
                        f"status={(dcs or {}).get('status')}",
                        isinstance(dcs, dict) and dcs.get("status") in {
                            "valid", "partial", "no_valid_conclusion", "unknown",
                        },
                        f"codes={(dcs or {}).get('trigger_codes')}"))
        stu = done.get("token_usage") or {}
        RESULTS.append(("SSE 用量", "流式请求也采集到真实用量",
                        f"prompt={stu.get('prompt_tokens')}",
                        (stu.get("prompt_tokens") or 0) > 0,
                        f"llm_call_count={stu.get('llm_call_count')}"))


def case_usage():
    """P5 用量统计与计费（7 个 GET）。"""
    print("[用量] /api/usage/* （7 个）")
    today = time.strftime("%Y-%m-%d")
    check(k("GET", "/api/usage/daily"), "GET", "/api/usage/daily?days=30", note="按日聚合")
    check(k("GET", "/api/usage/weekly"), "GET", "/api/usage/weekly?weeks=8", note="按周聚合")
    check(k("GET", "/api/usage/monthly"), "GET", "/api/usage/monthly?months=12", note="按月聚合")

    # custom 的 start 必须早于 end：同一天要传成 [今天 00:00, 今天 23:59:59]
    # 注意 datetime 分隔符是空格，URL 里必须编码成 %20
    s, d = check(k("GET", "/api/usage/custom"), "GET",
                 f"/api/usage/custom?start={today}&end={today}%2023:59:59&granularity=day",
                 note="自定义区间")
    check(k("GET", "/api/usage/custom"), "GET",
          f"/api/usage/custom?start={today}&end={today}", expect=400,
          note="start==end 必须 400（窗口语义）")
    check(k("GET", "/api/usage/summary"), "GET", "/api/usage/summary?top=10", note="总览")
    check(k("GET", "/api/usage/requests"), "GET", "/api/usage/requests?page=1&page_size=5",
          note="逐请求明细")

    s, p = check(k("GET", "/api/usage/pricing"), "GET", "/api/usage/pricing", note="单价表")
    assert isinstance(p, dict) and "currency" in (p.get("data") or {}), \
        "pricing 必须返回 data.currency"


def case_oee():
    """P6 OEE 就绪度与停机（7 个 GET）。

    这一组用例的核心不是「状态码 200」，而是**三条硬约束有没有被守住**：

    1. OEE 整值恒为 ``null`` —— 一旦某次改动让它算出个数字，说明门禁被绕过了；
    2. 停机 ``source`` 恒为 ``inferred`` —— 时序库没有状态流，写 ``mes`` 就是撒谎；
    3. 未知设备必须 404，而不是悄悄回退到 ``SP-YZ-JQ0443`` 给一份别人的数据。
    """
    print("[OEE] /api/oee/* （7 个）")
    q = f"start={DAY_DATE}&stop=2026-08-02"

    # ── 1. 就绪度 ──
    s, d = check(k("GET", "/api/oee/readiness"), "GET", f"/api/oee/readiness?device={DEV}&{q}")
    body = (d.get("data") if isinstance(d, dict) else None) or {}
    oee = body.get("oee") or {}
    assert oee.get("allowed") is False, f"OEE 整值必须被锁住，实际 allowed={oee.get('allowed')}"
    assert oee.get("value") is None, f"OEE 整值必须为 null（永不出整值），实际 {oee.get('value')}"
    els = body.get("elements") or []
    assert len(els) == 3, f"三要素必须有 3 项，实际 {len(els)}"
    st = {e.get("id"): e.get("status") for e in els}
    assert st.get("oee.availability") == "partial", f"可用率应为 partial（代理），实际 {st}"
    assert st.get("oee.performance") == "blocked", f"性能率应为 blocked，实际 {st}"
    assert st.get("oee.quality") == "blocked", f"合格率应为 blocked，实际 {st}"
    RESULTS.append(("OEE 就绪度", "整值 null + 三要素 partial/blocked/blocked",
                    f"allowed={oee.get('allowed')} value={oee.get('value')} "
                    f"{st.get('oee.availability')}/{st.get('oee.performance')}/"
                    f"{st.get('oee.quality')}",
                    oee.get("allowed") is False and oee.get("value") is None, "门禁守住"))

    # 未知设备必须 404（不许静默回退到默认设备）
    check(k("GET", "/api/oee/readiness"), "GET",
          f"/api/oee/readiness?device=SP-NOT-EXIST&{q}", expect=404,
          note="未知设备必须 404")

    # ── 2. 六大损失 ──
    s, d = check(k("GET", "/api/oee/loss-tree"), "GET", f"/api/oee/loss-tree?device={DEV}&{q}")
    lt = (d.get("data") if isinstance(d, dict) else None) or {}
    nodes = lt.get("nodes") or []
    assert len(nodes) == 6, f"六大损失必须有 6 项，实际 {len(nodes)}"
    assert all("quantified" in n and "attributed" in n for n in nodes), \
        "每个损失项都必须显式标 quantified / attributed"
    qc, ac = lt.get("quantifiedCount"), lt.get("attributedCount")
    assert qc == 2, f"当前只能量化 2 项损失（故障停机 + 换模），实际 {qc}"
    assert ac == 0, f"当前没有任何损失项可归因（无报警表/维修记录），实际 {ac}"

    # ── 3. 解锁路径 ──
    s, d = check(k("GET", "/api/oee/unlock"), "GET", "/api/oee/unlock")
    up = (d.get("data") if isinstance(d, dict) else None) or {}
    assert up.get("oeeAllowed") is False, "unlock 也必须报整值不可用"
    assert up.get("elements"), "unlock 必须列出三要素各自的补齐要求"

    # ── 4. 停机事件 ──
    s, d = check(k("GET", "/api/oee/downtime/events"), "GET",
                 f"/api/oee/downtime/events?device={DEV}&{q}")
    ev = (d.get("data") if isinstance(d, dict) else None) or {}
    assert ev.get("source") == "inferred", f"停机源必须是推断值，实际 {ev.get('source')}"
    totals = ev.get("totals") or {}
    n, sec = totals.get("count"), totals.get("seconds") or 0
    assert n == 23, f"停机事件应为 23 次（去重连读后），实际 {n}"
    assert abs(sec - 14777.5) < 5, f"停机总时长应约 14,777 s，实际 {sec:.1f}"
    evs = ev.get("events") or []
    assert len(evs) == n, f"events 明细条数（{len(evs)}）必须等于 totals.count（{n}）"

    # ── 5. 停机总览 ──
    s, d = check(k("GET", "/api/oee/downtime/summary"), "GET",
                 f"/api/oee/downtime/summary?device={DEV}&{q}")
    sm = (d.get("data") if isinstance(d, dict) else None) or {}
    for key in ("totals", "byShift", "mtbf", "impact", "lossTree", "quality", "sources"):
        assert key in sm, f"summary 缺字段 {key}"
    assert sm.get("source") == "inferred", "summary 的 source 也必须是推断值"
    med = sm.get("medianCycleSec")
    assert med and abs(med - 94.387) < 0.5, f"中位循环时间应约 94.387 s，实际 {med}"
    mb = sm.get("mtbf") or {}
    assert abs((mb.get("mtbfHours") or 0) - 1.34) < 0.05, f"MTBF 应约 1.34 h，实际 {mb.get('mtbfHours')}"
    assert abs((mb.get("mttrMin") or 0) - 25.7) < 0.5, f"MTTR 应约 25.7 min，实际 {mb.get('mttrMin')}"

    # ── 6. MTBF / MTTR ──
    s, d = check(k("GET", "/api/oee/downtime/mtbf"), "GET",
                 f"/api/oee/downtime/mtbf?device={DEV}&{q}")
    m2 = (d.get("data") if isinstance(d, dict) else None) or {}
    assert m2.get("ok") is True, "mtbf 必须带 ok=true"
    assert m2.get("source") == "inferred", "mtbf 的 source 也必须是推断值"

    # ── 7. 缺口矩阵 ──
    s, d = check(k("GET", "/api/oee/gap"), "GET", "/api/oee/gap?kpi=oee")
    gp = (d.get("data") if isinstance(d, dict) else None) or {}
    assert (gp.get("kpi") or {}).get("integer_output_allowed") is False, \
        "缺口矩阵里 OEE 也必须报整值不可用"
    reqs = gp.get("requirements") or []
    nos = {r.get("no") for r in reqs}
    assert nos, "缺口矩阵必须列出缺失采集项"
    for must in (14, 54, 59):  # 模次计数 / 不良分类 / 开机停机时刻
        assert must in nos, f"缺口矩阵少了采集清单第 {must} 项"
    assert isinstance(gp.get("satisfied"), list) and gp["satisfied"], \
        "必须同时列出已满足的采集项（否则看不出还差多少）"
    sat = {r.get("no") for r in gp["satisfied"]}
    assert 45 in sat, f"实际循环时间（第 45 项）应为 already present，实际 {sat}"
    missing_txt = "; ".join(f"#{r.get('no')} {r.get('name')}" for r in reqs)
    RESULTS.append(("OEE 缺口矩阵", f"列出被卡住的采集项，并带已满足项 {len(sat)} 条",
                    f"缺 {len(reqs)} 项：{missing_txt[:70]}",
                    {14, 54, 59} <= nos, "模次计数/不良分类/开停机时刻均在列"))
    check(k("GET", "/api/oee/gap"), "GET", "/api/oee/gap?kpi=not-a-kpi", expect=404,
          note="未知 KPI 必须 404")


def case_efficiency():
    """P5 AI 人效价值分析（10 个 GET）。"""
    print("[人效] /api/ai-efficiency/* （10 个）")
    today = time.strftime("%Y-%m-%d")
    tomorrow = time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400))
    q = f"start_date={today}&end_date={tomorrow}"
    check(k("GET", "/api/ai-efficiency/summary"), "GET", f"/api/ai-efficiency/summary?{q}")
    check(k("GET", "/api/ai-efficiency/overview"), "GET", f"/api/ai-efficiency/overview?{q}&top=10")
    check(k("GET", "/api/ai-efficiency/timeline"), "GET",
          f"/api/ai-efficiency/timeline?{q}&granularity=day")
    check(k("GET", "/api/ai-efficiency/by-intent"), "GET", f"/api/ai-efficiency/by-intent?{q}")
    check(k("GET", "/api/ai-efficiency/by-skill"), "GET", f"/api/ai-efficiency/by-skill?{q}")
    check(k("GET", "/api/ai-efficiency/by-source"), "GET", f"/api/ai-efficiency/by-source?{q}")
    check(k("GET", "/api/ai-efficiency/by-user"), "GET", f"/api/ai-efficiency/by-user?{q}")
    check(k("GET", "/api/ai-efficiency/records"), "GET",
          f"/api/ai-efficiency/records?{q}&order_by=created_at&page=1&page_size=5")
    check(k("GET", "/api/ai-efficiency/conversation/{thread_id}"), "GET",
          "/api/ai-efficiency/conversation/smoke-nonexistent-thread", note="不存在的会话也应 200")
    s, c = check(k("GET", "/api/ai-efficiency/config"), "GET", "/api/ai-efficiency/config")
    body = (c.get("data") if isinstance(c, dict) else None) or c or {}
    assert "currency" in body, "config 必须返回 currency"

    # 参数校验：非法日期 / 逆序区间
    check(k("GET", "/api/ai-efficiency/summary"), "GET",
          "/api/ai-efficiency/summary?start_date=2026-13-99", expect=400, note="非法日期必须 400")
    check(k("GET", "/api/ai-efficiency/summary"), "GET",
          "/api/ai-efficiency/summary?start_date=2026-11-05&end_date=2026-11-01", expect=400,
          note="逆序区间必须 400")


# ────────────────────────── 覆盖率对账 ──────────────────────────

def reconcile():
    """把 openapi 里的每个 operation 和本脚本登记的用例做双向差集。"""
    status, spec, _ = request("GET", "/openapi.json")
    assert status == 200, "拿不到 openapi.json"
    served = set()
    for path, ops in spec["paths"].items():
        if path == "/openapi.json":
            continue
        for method in ops:
            served.add((method.lower(), path))

    # /chat 系列属于 P4，默认跳过（真实 LLM 调用），但 operation 仍登记在册
    tested = set(TESTED_KEYS)
    missing = sorted(served - tested)
    extra = sorted(tested - served)
    print("\n[覆盖对账]")
    print(f"  服务端 operation: {len(served)}   本脚本登记: {len(tested)}")
    if missing:
        print(f"  ✗ 未覆盖 {len(missing)} 条：")
        for method, path in missing:
            print(f"      {method.upper():6} {path}")
    if extra:
        print(f"  ! 登记了但服务端不存在 {len(extra)} 条（路由改名？）：")
        for method, path in extra:
            print(f"      {method.upper():6} {path}")
    RESULTS.append(("覆盖对账", "openapi 全 operation 均已覆盖",
                    f"缺 {len(missing)} / 多 {len(extra)}", not missing and not extra,
                    "双向差集为空"))
    return not missing and not extra


# ────────────────────────── 入口 ──────────────────────────

def run_all():
    t0 = time.time()
    print(f"目标 {BASE}\n" + "=" * 78)
    case_system()
    case_ts()
    case_quality()
    case_conversation()
    case_portal()
    case_chat()
    case_usage()
    case_efficiency()
    case_oee()
    covered = reconcile()

    print("\n[汇总]")
    bad = [r for r in RESULTS if not r[3]]
    print(f"  用例 {len(RESULTS)} 条 | 通过 {len(RESULTS) - len(bad)} | 失败 {len(bad)} "
          f"| 跳过 {len(SKIPPED)} | 耗时 {time.time() - t0:.1f}s")
    if SKIPPED:
        print("  跳过明细（不计失败，但验收时要单独跑一次 --with-chat）：")
        for key, call, reason in SKIPPED:
            print(f"    - [{key}] {call}  —— {reason}")
    if bad:
        print("\n  失败明细：")
        for key, call, got, _, brief in bad:
            print(f"    ✗ [{key}] {call}\n        {got}  {brief}")
    return not bad and covered


def test_api_smoke():
    """pytest 入口。"""
    assert run_all(), "接口冒烟未通过，见上方失败明细"


if __name__ == "__main__":
    ok = run_all()
    print("\n总判定：" + ("通过 ✓" if ok else "未通过 ✗"))
    sys.exit(0 if ok else 1)
