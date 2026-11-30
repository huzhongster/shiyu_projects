# -*- coding: utf-8 -*-
"""质量与过程能力接口 —— 对应源项目 ``routes/quality_routes.py`` 的等价能力。

迁移时的四处刻意差异
--------------------
1. **``?line=`` 消失，``device_id``/``metric_field`` 走路径**。长城只有一条
   压铸线，设备号自带线别；源项目那套 "bucket + line" 双轴选择器没有意义。
   ``bucket`` 仍然保留为**可选查询参数**，只为落库标注兼容。
2. **没有规范限不再返回 400**。源项目 ``calculate_capability`` 在缺规范限时
   ``raise ValueError`` → 400；本项目规范限以 ``conf/cc_spec_limits.json`` 为准，
   可能没有可用的已复核限（也可能只有派生/试运行限），照搬会让接口在配置完成前
   100% 不可用。现在统一 **HTTP 200 + ``status``**：
   ``ok`` / ``spec_missing`` / ``insufficient_samples`` / ``not_analyzable``。
   只有**真正的参数/寻址错误**（未知设备、未知点位、时间格式错）才 4xx。
3. **``metric_field`` 与 ``param`` 双名**。源项目叫 ``metric_field``（它当时是
   InfluxDB 的 ``_field``），长城底座里点位轴是 tag ``paramCode``，因此响应里
   两个键都给，值相同。
4. **没有 SPC 告警表**。源项目有 ``spc_alarms`` / ``acknowledge`` 闭环；
   本项目不做告警工单（两级预警只作为分析输出），因此没有
   ``/spc/alarms*`` 端点。

端点总览（19 个）
-----------------
元信息   ``GET /storage`` ``GET /overview``
规范限   ``GET|POST /specifications``
         ``GET|PUT|DELETE /specifications/{device_id}/{metric_field}``
         ``GET /specifications/meta/{device_id}``
SPC      ``GET /spc/control-limits/{device_id}/{metric_field}``
         ``GET /spc/history/{device_id}/{metric_field}``
         ``GET /spc/chart-data/{device_id}/{metric_field}``
         ``POST /spc/calculate/{device_id}/{metric_field}``
         ``GET /spc/rules``
能力     ``GET /capability/index/{device_id}/{metric_field}``
         ``GET /capability/trend/{device_id}/{metric_field}``
         ``GET /capability/distribution/{device_id}/{metric_field}``
         ``POST /capability/calculate/{device_id}/{metric_field}``
         ``POST /capability/calculate-all``
         ``GET /capability/dashboard``

关于残差图的落库口径
--------------------
``cc_spc_limits`` 没有自由文本列，而 ``chart_for`` 可能给出 **残差图**
（``kind=residual``，先扣线性趋势再建控制限）。此时 ``cl`` 恒为 0，
``ucl/lcl`` 是**残差空间**的值，不是原始工程量。
落库时 ``chart_type`` 统一写 ``individual``，靠 ``sigma_method``
（``residual_local`` / ``robust_mad`` / ``moving_range``）区分 —— 读取方
必须看 ``sigma_method`` 才知道控制限属于哪个空间，本文件在响应里用
``limits_space`` 明确标出。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, HTTPException, Query

from core import samples as _samples
from core import ts_source
from core.ts_source import TsError
from quality_control import capability_calculator as cap
from quality_control import quality_repo as repo
from quality_control import spc_calculator as spc_calc
from quality_control import spc_rule_engine as rules_engine

logger = logging.getLogger("changcheng_plc.quality")

router = APIRouter(prefix="/api/quality", tags=["质量与过程能力"])

#: ``sigma_method`` → 控制限所处的数值空间
_LIMITS_SPACE = {
    "residual_local": "residual",
    "robust_mad": "original",
    "moving_range": "original",
    "range_A2_D2": "original",
    "xbar_r": "original",
}

#: 允许的 ``index_type``。前端下拉框早就提供 CP/PP/PPK，但路由原先只收 CPK/CMK，
#: 选中后直接被 422 拒掉（缺陷 D8）。这里一次性放开并显式列全小写别名，
#: 避免依赖正则引擎的 ``(?i)`` 行为。
_IT = "CPK|CMK|CP|PP|PPK|cpk|cmk|cp|pp|ppk"
_IT_PATTERN = f"^({_IT})$"

#: 这些口径没有独立的快照列，读快照没意义 → 一律现算且不落库
_IT_NO_SNAPSHOT = ("CP", "PP", "PPK")


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, TsError):
        return HTTPException(
            status_code=exc.status,
            detail={"error": exc.code, "message": str(exc)},
        )
    if isinstance(exc, ValueError):
        return HTTPException(
            status_code=400,
            detail={"error": "bad_argument", "message": str(exc)},
        )
    logger.exception("质量接口内部异常")
    return HTTPException(
        status_code=500,
        detail={"error": "internal_error",
                "message": f"{type(exc).__name__}: {exc}"},
    )


def _space_of(sigma_method: Optional[str]) -> str:
    return _LIMITS_SPACE.get(str(sigma_method or ""), "original")


def _spec_payload(device_id: str, metric_field: str,
                  bucket: Optional[str] = None) -> Dict[str, Any]:
    """一个点位的规范限 + 当前是否可算 CPK。"""
    spec = repo.get_specification_for_calc(device_id, metric_field, bucket)
    return {
        "success": True,
        "device_id": device_id,
        "param": metric_field,
        "metric_field": metric_field,
        "spec": spec,
        "has_spec": bool(spec.get("has_spec")),
        "cpk_computable": bool(spec.get("has_spec")),
        "note": spec.get("note"),
    }


# ---------------------------------------------------------------------------
# 元信息
# ---------------------------------------------------------------------------
@router.get("/storage", summary="质量数据落库概况 + 规范限配置元信息")
def quality_storage() -> Dict[str, Any]:
    return {
        "success": True,
        "storage": repo.describe_storage(),
        "spec": repo.spec_meta(),
        "note": (
            "规范限**只**存在 conf/cc_spec_limits.json（唯一可写口）；"
            "dict/*.json 是 mqtt_project/build_dictionary.py 的生成产物，"
            "接口不会写它。能力指数与控制限快照落在 MySQL，"
            "各自保留每次计算的历史，用 trend/history 端点取。"
        ),
    }


@router.get("/overview", summary="整线质量概览（规范限覆盖率 + 最近计算情况）")
def quality_overview(device: Optional[str] = Query(None, description="只看某台设备")) -> Dict[str, Any]:
    try:
        devices = ([ts_source.resolve_device(device)] if device
                   else (ts_source.list_devices().get("devices") or []))
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc

    specs = {(s.get("device_id"), s.get("param")): s for s in repo.list_enabled_specs()}
    rows: List[Dict[str, Any]] = []
    total_points = 0
    total_analyzable = 0
    with_spec = 0

    for d in devices:
        dev = d.get("deviceId")
        try:
            all_pts = ts_source.list_points(dev).get("points") or []
        except Exception:  # noqa: BLE001
            all_pts = []
        try:
            pts = _samples.measurable_points(dev)
        except Exception:  # noqa: BLE001
            pts = []
        dev_with = sum(1 for p in pts
                       if (dev, p.get("paramCode") or p.get("param")) in specs)
        total_points += len(all_pts)
        total_analyzable += len(pts)
        with_spec += dev_with
        rows.append({
            "device_id": dev,
            "device_name": d.get("deviceName"),
            "kind": d.get("deviceKind"),
            "point_count": len(all_pts),
            "analyzable_point_count": len(pts),
            "spec_configured": dev_with,
            "spec_coverage": round(dev_with / len(pts), 4) if pts else None,
        })

    latest = repo.list_capability_dashboard(index_type="CPK", device_id=device)
    return {
        "success": True,
        "line": ts_source.line_info(),
        "device_count": len(rows),
        "point_count": total_points,
        "analyzable_point_count": total_analyzable,
        "spec_configured": with_spec,
        "spec_coverage": (round(with_spec / total_analyzable, 4)
                          if total_analyzable else 0.0),
        "devices": rows,
        "capability_snapshot_count": len(latest),
        "note": (
            "point_count 是字典里的**全部**点位；analyzable_point_count 是其中"
            "能进 SPC/能力分析的数值点位（筛除计数器、枚举、只写不读的位）。"
            "spec_coverage 的分母用后者 —— 拿不可分析的点位去要求规范限没意义。"
            "当前覆盖率为 0 属正常：图纸/工艺卡还没录入，质量能力分析会以 "
            "spec_missing 软失败并给出实测参考限，不会编造 CPK。"
        ),
    }


# ---------------------------------------------------------------------------
# 规范限 CRUD
# ---------------------------------------------------------------------------
@router.get("/specifications", summary="规范限列表（分页）")
def list_specifications(
    device: Optional[str] = Query(None, description="设备号过滤"),
    param: Optional[str] = Query(None, description="点位过滤"),
    field: Optional[str] = Query(None, description="等于 param，兼容源项目参数名"),
    enabled_only: bool = Query(False, description="只返回启用的"),
    keyword: Optional[str] = Query(None, description="设备号/点位模糊匹配"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    bucket: Optional[str] = Query(None, description="仅为兼容保留，单产线无意义"),
) -> Dict[str, Any]:
    items, total = repo.list_specifications(
        device_id=device, metric_field=param or field, bucket=bucket,
        enabled_only=enabled_only, keyword=keyword, page=page, page_size=page_size,
    )
    for it in items:
        it.setdefault("metric_field", it.get("param"))
    return {
        "success": True,
        "items": items, "total": total, "page": page, "page_size": page_size,
        "note": "只列出 conf/cc_spec_limits.json 里**显式配置**的条目；"
                "由 device_dictionary 推送的限值不在其中（用详情端点看解析结果）。",
    }


@router.get("/specifications/meta/{device_id}", summary="某设备的规范限覆盖情况")
def specification_meta(device_id: str) -> Dict[str, Any]:
    try:
        d = ts_source.resolve_device(device_id)
        pts = _samples.measurable_points(d["deviceId"])
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc

    configured, missing = [], []
    for p in pts:
        par = p.get("paramCode") or p.get("param")
        spec = repo.get_specification_for_calc(d["deviceId"], par)
        row = {
            "param": par, "metric_field": par,
            "param_name": p.get("propertyName"), "unit": p.get("unit"),
            "lsl": spec.get("lsl"), "usl": spec.get("usl"),
            "target": spec.get("target"),
            "source": spec.get("source"),
            "source_label": spec.get("source_label"),
            "requires_review": spec.get("requires_review"),
        }
        (configured if spec.get("has_spec") else missing).append(row)

    return {
        "success": True,
        "device_id": d["deviceId"],
        "device_name": d.get("deviceName"),
        "point_count": len(pts),
        "configured_count": len(configured),
        "missing_count": len(missing),
        "coverage": round(len(configured) / len(pts), 4) if pts else 0.0,
        "configured": configured,
        "missing": missing,
        "note": "missing 里的点位能算 SPC（控制图只需要过程自身数据），"
                "但不能算 Cp/Cpk（需要规范限）。",
    }


@router.get("/specifications/coverage", summary="规范限覆盖率（全公司/单设备）")
def specification_coverage(
    device: Optional[str] = Query(None, description="限定单台设备"),
) -> Dict[str, Any]:
    """回答「78 个点位里到底有几个能算 Cp/Cpk」。

    返回分设备明细 + 总计，``coverage`` 是**已配置点位数 / 点位总数**。
    注意 ``analyzable_count`` 是「本身适合做能力分析的点位数」，
    它可能小于 ``point_count``（恒定值 / 开关量点位算不出 σ）。
    """
    from quality_control import spec_bootstrap as bootstrap

    try:
        r = bootstrap.coverage(device)
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, **r}


@router.post("/specifications/bootstrap", summary="由实测基准派生试运行规范限（默认只预览）")
def specification_bootstrap(payload: Optional[Dict[str, Any]] = Body(None)) -> Dict[str, Any]:
    """把「78 个点位全都没有 LSL/USL」这件事一次性解决掉 —— 但**不造假**。

    派生规则：``LSL/USL = 基准窗口中位数 ∓ k×稳健σ``（k 默认 4.0，
    等价于目标 Cpk 1.33），并把基准窗口**冻结**进备注。之所以要冻结，是因为
    如果每次都拿当下数据重算限值，``Cpk`` 会恒等于 ``k/3``，永远「合格」——
    限值冻在历史基准上，``Cpk`` 才重新变成「相对基准漂移了多少」。

    写出去的东西长这样：``sourceType="derived"``、``limitClass="provisional"``、
    ``requiresReview=true``，且 ``acceptance_allowed`` 恒为 ``false``——
    界面上必须显示「不可用于合格判定」。

    Body（全部可选）::

        {"device_id": "SP-YZ-JQ0443",     # 不传 = 全部设备
         "params": ["PW_T_CYC"],          # 不传 = 全部可分析点位
         "start": "2026-08-01 00:00:00",  # 不传 = 库里实际可用范围
         "stop":  "2026-08-01 23:59:59",
         "k": 4.0, "target_cpk": 1.33, "min_n": 50,
         "clamp": true,                   # 按物理量程裁剪，避免负温度之类
         "keys": ["SP-YZ-JQ0443|PW_T_CYC"],  # 只应用选中的行
         "dry_run": true}                 # 默认 true：只预览
    """
    from quality_control import spec_bootstrap as bootstrap

    body = payload or {}
    dry_run = bool(body.get("dry_run", True))
    try:
        plan = bootstrap.plan(
            body.get("device_id") or body.get("device"),
            body.get("params"),
            start=body.get("start"), stop=body.get("stop"),
            k=body.get("k"), target_cpk=body.get("target_cpk"),
            min_n=int(body.get("min_n") or 50),
            clamp=bool(body.get("clamp", True)),
        )
        if dry_run:
            return {"success": True, "applied": False, "plan": plan,
                    "note": "dry_run=true，只预览未写入。确认无误后传 dry_run=false。"}
        res = bootstrap.apply(plan, keys=body.get("keys"),
                              actor=body.get("actor") or "api",
                              force=bool(body.get("force", False)),
                              dry_run=False)
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, "applied": True, "plan": plan, "result": res}


@router.get("/specifications/{device_id}/{metric_field}", summary="单点位规范限（含字典回落）")
def get_specification(
    device_id: str,
    metric_field: str,
    raw: bool = Query(False, description="true 则只返回 conf 里的原始配置，不回落字典"),
    bucket: Optional[str] = Query(None),
) -> Dict[str, Any]:
    try:
        ts_source.point_meta(device_id, metric_field)  # 校验存在
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    if raw:
        got = repo.get_specification(device_id, metric_field, bucket)
        return {
            "success": True, "device_id": device_id,
            "param": metric_field, "metric_field": metric_field,
            "spec": got, "configured": got is not None,
        }
    return _spec_payload(device_id, metric_field, bucket)


@router.post("/specifications", summary="新建规范限")
def create_specification(payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    dev = payload.get("device_id") or payload.get("deviceId")
    par = payload.get("metric_field") or payload.get("param") or payload.get("paramCode")
    if not dev or not par:
        raise HTTPException(422, detail={"error": "bad_argument",
                                         "message": "device_id 与 metric_field 必填"})
    try:
        ts_source.point_meta(dev, par)  # 不允许给不存在的点位建规范限
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    r = repo.create_specification(payload)
    if not r.get("success"):
        raise HTTPException(409, detail={"error": "spec_conflict",
                                         "message": r.get("error") or "创建失败"})
    return {"success": True, **r}


@router.put("/specifications/{device_id}/{metric_field}", summary="更新规范限（局部）")
def update_specification(device_id: str, metric_field: str,
                         payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    try:
        ts_source.point_meta(device_id, metric_field)
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    r = repo.update_specification(device_id, metric_field, payload)
    if not r.get("success"):
        code = 404 if "不存在" in str(r.get("error")) else 400
        raise HTTPException(code, detail={"error": "spec_error",
                                          "message": r.get("error")})
    return {"success": True, **r}


@router.delete("/specifications/{device_id}/{metric_field}", summary="删除规范限（幂等）")
def delete_specification(device_id: str, metric_field: str,
                         bucket: Optional[str] = Query(None)) -> Dict[str, Any]:
    r = repo.delete_specification(device_id, metric_field, bucket)
    return {"success": bool(r.get("success")), **r}


# ---------------------------------------------------------------------------
# SPC 控制图
# ---------------------------------------------------------------------------
@router.get("/spc/rules", summary="判异规则清单（WE1-WE8 + 两级业务预警 9-12）")
def spc_rules() -> Dict[str, Any]:
    return {"success": True, **rules_engine.describe_engine()}


@router.get("/spc/control-limits/{device_id}/{metric_field}",
            summary="控制限（默认现算，可切换读落库快照）")
def get_control_limits(
    device_id: str,
    metric_field: str,
    source: str = Query("live", pattern="^(live|db)$",
                        description="live=现算；db=读最近一次落库快照"),
    chart_type: Optional[str] = Query(None, description="individual / xbar-r"),
    k: Optional[float] = Query(None, description="建议限的 σ 倍数，默认取阈值配置"),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    save: bool = Query(False, description="true 则把这次结果落库"),
    with_violations: bool = Query(True),
) -> Dict[str, Any]:
    if source == "db":
        row = repo.get_latest_spc_control_limit(device_id, metric_field,
                                                chart_type=chart_type)
        if not row:
            raise HTTPException(404, detail={
                "error": "no_snapshot",
                "message": f"{device_id}|{metric_field} 还没有落库的控制限快照；"
                           f"用 source=live 现算，或加 save=true 落库。"})
        return {
            "success": True, "source": "db", "device_id": device_id,
            "param": metric_field, "metric_field": metric_field,
            "limits": row, "limits_space": _space_of(row.get("sigma_method")),
            "note": "落库快照只保留数值；points/violations 请用 "
                    "/spc/chart-data 现算。",
        }

    try:
        calc = spc_calc.calculate_control_limits(
            device_id, metric_field, start=start, stop=end,
            chart_type=chart_type, k=k, with_violations=with_violations,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc

    out = {"success": True, "source": "live", **calc,
           "limits_space": _space_of(calc.get("sigma_method"))}
    if save:
        if calc.get("status") == spc_calc.STATUS_OK and (calc.get("sigma") or 0) > 0:
            out["saved"] = spc_calc.save_control_limits(device_id, metric_field, calc)
        else:
            out["saved"] = {"success": False, "saved": False,
                            "reason": f"状态 {calc.get('status')} 不落库"}
    return out


@router.get("/spc/chart-data/{device_id}/{metric_field}",
            summary="控制图数据（点 + 控制限，不含判异明细，体积更小）")
def get_chart_data(
    device_id: str,
    metric_field: str,
    chart_type: Optional[str] = Query(None),
    k: Optional[float] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
) -> Dict[str, Any]:
    try:
        calc = spc_calc.calculate_chart_data(
            device_id, metric_field, start=start, stop=end,
            chart_type=chart_type, k=k,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, **calc,
            "limits_space": _space_of(calc.get("sigma_method"))}


@router.post("/spc/calculate/{device_id}/{metric_field}",
             summary="现算控制限 + 判异（可选落库）")
def post_spc_calculate(
    device_id: str,
    metric_field: str,
    chart_type: Optional[str] = Query(None),
    k: Optional[float] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    save: bool = Query(False),
) -> Dict[str, Any]:
    try:
        calc = spc_calc.calculate_control_limits(
            device_id, metric_field, start=start, stop=end,
            chart_type=chart_type, k=k, with_violations=True,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    out = {"success": True, **calc,
           "limits_space": _space_of(calc.get("sigma_method"))}
    if save and calc.get("status") == spc_calc.STATUS_OK and (calc.get("sigma") or 0) > 0:
        out["saved"] = spc_calc.save_control_limits(device_id, metric_field, calc)
    return out


@router.get("/spc/history/{device_id}/{metric_field}", summary="控制限快照历史")
def spc_history(
    device_id: str,
    metric_field: str,
    chart_type: Optional[str] = Query(None),
    limit: int = Query(30, ge=1, le=365),
) -> Dict[str, Any]:
    rows = repo.list_spc_control_limits(device_id, metric_field,
                                        chart_type=chart_type, limit=limit)
    return {
        "success": True, "device_id": device_id, "param": metric_field,
        "metric_field": metric_field, "count": len(rows), "items": rows,
        "note": "每次 save=true 或调度计算都会留一条；按计算时间倒序。",
    }


@router.get("/spc/describe/{device_id}/{metric_field}",
            summary="点位准备度（样本清洗结果 + 基础统计，不建控制图）")
def spc_describe(device_id: str, metric_field: str) -> Dict[str, Any]:
    try:
        d = spc_calc.describe_param(device_id, metric_field)
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, **d}


# ---------------------------------------------------------------------------
# 过程能力
# ---------------------------------------------------------------------------
@router.get("/capability/point-profile/{device_id}/{metric_field}",
            summary="单点位画像：分布 + 正态拟合 + CPK/CMK + 控制线 + 超限统计")
def get_point_profile(
    device_id: str,
    metric_field: str,
    start: Optional[str] = Query(None, description="窗口起点（滑动选择器用）"),
    end: Optional[str] = Query(None, description="窗口终点"),
    stop: Optional[str] = Query(
        None,
        description="窗口终点（`end` 的别名；前端滑动选择器按 start/stop 成对发送）",
    ),
    window: Optional[str] = Query(None, description="相对窗口，如 -24h；与 start/end 互斥"),
    bins: Optional[int] = Query(None, ge=2, le=200, description="直方图桶数，不传自动"),
    with_series: bool = Query(True, description="是否返回原始序列（画时序图用）"),
    series_limit: int = Query(2000, ge=50, le=20000, description="序列抽稀上限"),
    index_types: str = Query("CPK,CMK", description="要算的口径，逗号分隔"),
    persist: bool = Query(False, description="是否落库快照（看图不应产生数据）"),
) -> Dict[str, Any]:
    """「点开一个点位，看它这段时间的 Cpk / Cmk 和分布」—— 一次请求全给。

    为什么单独做一个端点而不是让前端拼三个接口：

    * 拼三个接口会把同一份样本从 InfluxDB 取三遍；
    * ``Cpk`` 与 ``Cmk`` 必须是**同一窗口、同一份样本**下的两个口径，否则两个数
      不可比，用户会以为是数据不一致；
    * 分布、控制线、超限统计都依赖同一份样本，拆开就必然对不齐。

    响应结构::

        {"device_id","param","point":{...},
         "window":{"start","end","n","window_fallback","requested","pipeline_info"},
         "spec":{lsl,usl,target,source,has_spec,limit_class,acceptance_allowed,...},
         "status":"ok|spec_missing|insufficient_samples|not_analyzable|error",
         "capability":{cp,cpk,cpu,cpl,pp,ppk,cpm,mean,sigma_short,sigma_long,
                       sigma_method_short,sigma_method_long,sigma_degraded,
                       sigma_note,subgroup_size,n_subgroups,n,level,level_label,
                       grade,caveats,checks},
         "capability_cmk":{cm,cmk,cmk_acceptance,cmk_verdict,sigma_short,
                           sigma_method_short,n,short_term},
         "distribution":{"histogram":{edges,counts,centers,bin_width},
                         "fit":{mu,sigma,pdf},"normality":{...},"stats":{...}},
         "control_limits":{cl,ucl,lcl,sigma,kind,label,chart_kind},
         "out_of_spec":{count,above,below,ratio,lsl,usl},
         "suggested_limits":{...}|null,
         "series":[{"t":ms,"v":val}]|null, "series_stride":int,
         "notes":[str]}

    ``capability.cp == null`` 是**正常**的 —— 单边规格（只有 USL）算不出 Cp，
    界面上必须显示「—」而不是 0。
    """
    its = [s.strip().upper() for s in (index_types or "").split(",") if s.strip()]
    # start 必须与终点**成对**出现，否则 point_profile 会退回库里实际可用范围。
    # 前端历史上发的是 stop，这里两个名字都收，避免默默变成“全量窗口”。
    stop_at = stop or end
    try:
        r = cap.point_profile(
            device_id, metric_field,
            start=start, stop=stop_at, window=window, bins=bins,
            with_series=with_series, series_limit=series_limit,
            index_types=its or None, persist=persist,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, **r}


@router.get("/capability/index/{device_id}/{metric_field}",
            summary="能力指数（默认读快照，calculate=1 现算）")
def get_capability_index(
    device_id: str,
    metric_field: str,
    index_type: str = Query("CPK", pattern=_IT_PATTERN),
    phase: Optional[str] = Query(None),
    calculate: bool = Query(False, description="true 则现算（并可落库）"),
    persist: bool = Query(True, description="现算时是否落库"),
    window: Optional[str] = Query("-30d"),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
) -> Dict[str, Any]:
    it = index_type.upper()
    if it in _IT_NO_SNAPSHOT:
        calculate = True  # 没有 CP/PP/PPK 的快照列，只能现算

    if not calculate:
        row = repo.get_latest_capability_index(device_id, metric_field,
                                               index_type=it, phase=phase)
        if row:
            return {
                "success": True, "source": "snapshot",
                "device_id": device_id, "param": metric_field,
                "metric_field": metric_field, "index_type": it,
                "status": "ok", "reference_only": False,
                "cpk_value": row.get("cpk_value"), "cp_value": row.get("cp_value"),
                "cpu_value": row.get("cpu_value"), "cpl_value": row.get("cpl_value"),
                "pp_value": row.get("pp_value"), "ppk_value": row.get("ppk_value"),
                "cpm_value": row.get("cpm_value"),
                "cm_value": row.get("cm_value"), "cmk_value": row.get("cmk_value"),
                "mean_value": row.get("mean_value"),
                "sigma_value": row.get("sigma_value"),
                "sigma_short": row.get("sigma_short"),
                "sigma_long": row.get("sigma_long"),
                "sigma_method": row.get("sigma_method"),
                "lsl": row.get("lsl"), "usl": row.get("usl"),
                "target": row.get("target"),
                "sample_size": row.get("sample_size"),
                "capability_level": row.get("capability_level"),
                "spec_source": row.get("spec_source"),
                "record_id": row.get("id"),
                "calculated_at": row.get("calculated_at"),
                "window_start": row.get("window_start"),
                "window_end": row.get("window_end"),
                "snapshot": row,
                "note": "这是历史快照，不代表当前过程状态；"
                        "要最新结论请加 calculate=1。",
            }
        # 没快照 → 直接现算（而不是 404），否则首次调用永远拿不到东西
        calculate = True

    try:
        r = cap.calculate_capability_index(
            device_id, metric_field, index_type=it, window=window,
            start=start, stop=end, phase=phase or "production",
            source="api", persist=persist,
        )
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    body = dict(r)
    ok = body.pop("success", False)
    return {"success": True, "calculated_ok": bool(ok), "source": "live", **body}


@router.get("/capability/trend/{device_id}/{metric_field}", summary="能力指数趋势")
def get_capability_trend(
    device_id: str,
    metric_field: str,
    index_type: str = Query("CPK", pattern=_IT_PATTERN),
    phase: Optional[str] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    limit: int = Query(90, ge=1, le=3650),
) -> Dict[str, Any]:
    it = index_type.upper()
    rows = repo.list_capability_trend(device_id, metric_field, index_type=it,
                                      phase=phase, start=start, end=end,
                                      limit=limit)
    points = [{"calculated_at": r.get("calculated_at"),
               "cpk_value": r.get("cpk_value"),
               "capability_level": r.get("capability_level"),
               "sample_size": r.get("sample_size")} for r in rows]
    note = None
    status = "ok"
    if len(points) < 2:
        status = "insufficient_history"
        note = (f"只有 {len(points)} 条 {it} 快照，画不出趋势。"
                f"趋势至少需要 2 个不同时点的计算 —— "
                f"本项目时序库目前只有单日数据，请先多次 calculate 累积快照，"
                f"或改看 /capability/distribution。")
    return {
        "success": True, "status": status,
        "device_id": device_id, "param": metric_field,
        "metric_field": metric_field, "index_type": it,
        "count": len(points), "thresholds": {
            "excellent": 1.67, "qualified": 1.33, "marginal": 1.0},
        "points": points, "note": note,
    }


@router.get("/capability/distribution/{device_id}/{metric_field}",
            summary="分布直方图 + 正态拟合 + 规范线（能力分析的作图数据）")
def get_capability_distribution(
    device_id: str,
    metric_field: str,
    window: Optional[str] = Query("-30d"),
    bins: Optional[int] = Query(None, ge=2, le=200),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    index_type: str = Query("CPK", pattern=_IT_PATTERN,
                            description="叠加在直方图上的指数口径（CPK/CMK/...）"),
) -> Dict[str, Any]:
    try:
        r = cap.capability_distribution(device_id, metric_field, window=window,
                                        bins=bins, start=start, stop=end,
                                        index_type=index_type.upper())
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, **r}


@router.post("/capability/calculate/{device_id}/{metric_field}",
             summary="现算能力指数（可落库）")
def post_capability_calculate(
    device_id: str,
    metric_field: str,
    index_type: str = Query("CPK", pattern=_IT_PATTERN),
    phase: str = Query("production", pattern="^(production|commissioning)$"),
    window: Optional[str] = Query("-30d"),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    persist: bool = Query(True),
    material_batch: Optional[str] = Query(None),
    operator_id: Optional[str] = Query(None),
) -> Dict[str, Any]:
    try:
        r = cap.calculate_capability_index(
            device_id, metric_field, index_type=index_type.upper(), phase=phase,
            window=window, start=start, stop=end, persist=persist,
            material_batch=material_batch, operator_id=operator_id, source="api",
        )
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    # spec_missing / insufficient 是**数据状态**不是请求错误 → 200
    body = dict(r)
    ok = body.pop("success", False)
    return {"success": True, "calculated_ok": bool(ok), **body}


@router.post("/capability/calculate-all", summary="批量计算（只针对已配置规范限的点位）")
def post_capability_calculate_all(
    device: Optional[str] = Query(None, description="限定单台设备"),
    index_type: str = Query("CPK", pattern=_IT_PATTERN),
    phase: str = Query("production", pattern="^(production|commissioning)$"),
    window: Optional[str] = Query("-30d"),
    persist: bool = Query(True),
    limit: int = Query(200, ge=1, le=1000),
) -> Dict[str, Any]:
    try:
        r = cap.batch_calculate(device_id=device, index_type=index_type.upper(),
                                phase=phase, window=window, source="api",
                                persist=persist, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, **r}


@router.get("/capability/dashboard", summary="能力看板（快照 + 待算清单）")
def get_capability_dashboard(
    device: Optional[str] = Query(None),
    index_type: str = Query("CPK", pattern=_IT_PATTERN),
    phase: Optional[str] = Query(None),
    include_missing: bool = Query(True),
) -> Dict[str, Any]:
    try:
        r = cap.capability_dashboard(device_id=device, index_type=index_type.upper(),
                                     phase=phase, include_missing=include_missing)
    except Exception as exc:  # noqa: BLE001
        raise _http(exc) from exc
    return {"success": True, **r}
