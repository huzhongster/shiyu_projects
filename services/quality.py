# -*- coding: utf-8 -*-
"""services.quality —— 工序能力（Cpk / Ppk）计算，overview 与 spc 共用同一份缓存。

## 为什么单独一层

``Cpk`` 在库里**没有任何存储**（``jac_capability_index`` 是空的，Phase C 才回填）。
它必须现算：``Cpk = min(USL-μ, μ-LSL) / (3σ)``，其中 μ/σ 来自
``mes_paint_param_result.measure_value``，LSL/USL 来自 ``conf/jac_spec_limits.json``。

overview 要"全点位 Cpk 均值 + 低于 1.33 的点"，spc 要"单点 Cpk"，
两者若各写一条 SQL，就会出现**同一点位两个 Cpk** 的口径分裂。
因此统一到 ``point_stats()``：一条 ``GROUP BY point_id`` 的聚合，
全点位算完缓存 300s，单点请求直接从缓存切片。

## 两种 σ（以前这里只算了一种，但叫了两份名）

能力指数除以 3σ，而 σ 有两种取法，得出的指数不能混用：

* **组内 σ（within）** = ``MR_bar / d2``（n=2 时 d2=1.128）→ 指数叫 **Cpk / Cp**；
  只反映相邻件之间的短期波动，对"过程均值逐日漂移"不敏感。
* **整体 σ（overall）** = ``STDDEV_SAMP`` → 指数叫 **Ppk / Pp**；
  把漂移/班次间差异算进去。

旧实现只用 ``STDDEV_SAMP``，却把结果叫 ``cpk``/``cp`` —— 数学上那就是 Ppk/Pp。
后果不是"偏大偏小"这种模糊问题，而是**两个口径永远对不上**：
``skills/_shared/jac_specs.capability()``（走 ``jac_stats.describe()``）算的是
d2 口径的 Cpk，同一个点位在问答/巡检报告里和在首页卡片上给出不同数字。
实测这批涂装数据 ``σ_within / σ_overall`` 只有 0.44～0.71（逐日漂移很大），同一个
点位``Cpk=2.25`` 而 ``Ppk=1.01`` —— 相差一倍多，红灯到底亮不亮完全取决于用哪个。

现在的口径：

* ``cpk`` / ``cp`` / ``cpl`` / ``cpu`` → **组内**（Cpk/Cp，真名）；
* ``ppk`` / ``pp`` / ``ppl`` / ``ppu`` → **整体**（Ppk/Pp）；
* ``cpk`` 对外"决策值"取的仍是**两者中更保守的那个**，且用 ``basis`` 说明
  取到了谁。这样门禁与页面上的红/绿灯**口径不变**（本数据集恒为 Ppk 更小），
  但不再把一个叫 Cpk 的数当 Ppk 用。

## 代价

一次 ``GROUP BY point_id`` 要扫 23 万条涂装参数记录（``idx_point_ts(point_id, ts)``
可以走松散索引扫描）。为了拿组内 σ 必须把窗口函数 ``LAG`` 叠上去，
实测默认 14 天窗口 190ms、全量 92 天窗口 1.6s（旧聚合约 0.4s）——
这就是必须缓存 300s 的原因：``Overview.vue`` 和 ``Spc.vue`` 首屏会同时打这两个接口。

## 红线

* 规格限**只**来自 ``services.points``（其背后是 ``conf/jac_spec_limits.json``），
  **绝不**用 ``μ ± 3σ`` 反推 —— 那样 Cpk 恒等于 1.0，能力指数失去意义。
* ``limits_valid=false`` 的点返回 ``cpk=None``，不给凑合值。
* σ 无定义（n<2 或全等值）→ ``None``，不要拿 0 当分母。
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, fmt_time, nn, now, parse_time, round_or_none

from services import points as points_service

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_db, jac_specs
except ImportError:  # pragma: no cover
    import jac_db  # type: ignore[no-redef]
    import jac_specs  # type: ignore[no-redef]

__all__ = [
    "CPK_ADEQUATE",
    "DEFAULT_CPK_DAYS",
    "cpk_window",
    "point_stats",
    "cpk_map",
    "cpk_of",
    "summary",
]

#: 工序能力充足门槛（IATF 16949 惯例，与 ``jac_specs.CMK_THRESHOLDS["adequate"]`` 一致）
CPK_ADEQUATE = 1.33

#: Cpk 的默认统计窗口（自然日）。
#:
#: Cpk 是**滚动能力指数**，不是终身指标：拿 92 天全窗算，11 月才出现的
#: 参数漂移会被前两个月的"好日子"稀释掉 —— 实测全窗最低 Cpk 是 1.647
#: （看着全部优秀），而近 14 天已有 7 个点位掉到 0.95–1.11。
#: 后者才是产线工程师想看的数，也正是 ``mes_spc_event`` 里 11-03 那批红灯
#: （MQ-01/MQ-03/MQ-06）的由来，两者必须对得上，否则页面自相矛盾。
DEFAULT_CPK_DAYS = 14


def cpk_window(days: int = 0, start: Any = None, end: Any = None) -> tuple[str, str, int]:
    """Cpk 统计窗口 ``(start, end, days)``，按**整天边界**对齐。

    显式给了 ``start``/``end`` 就原样用；否则取"最近 ``days`` 个自然日"，
    ``start`` 落在 00:00:00、``end`` 落在 23:59:59 —— 否则 ``ts <= '2026-11-13'``
    会被 MySQL 隐式转成 ``00:00:00``，把最后一天整天切掉。
    """
    if nn(start) or nn(end):
        return (
            fmt_time(parse_time(start)) or "",
            fmt_time(parse_time(end, end_of_day=True)) or "",
            0,
        )
    n = max(1, min(int(days or 0) or DEFAULT_CPK_DAYS, 365))
    stop = now().date()
    begin = stop - timedelta(days=n - 1)
    return (f"{begin}", f"{stop} 23:59:59", n)


#: ``d2`` 常数（移动极差子组大小 n=2）。
#: 与 ``skills/_shared/jac_stats.py::_D2_N2`` **必须相等** ——
#: 两处各写一份是历史原因（一个给 SQL 聚合用、一个给 Python 列表用），
#: ``tests/test_capability.py`` 里有断言钉住它们一致，改一处不改另一处会红。
_D2_N2 = 1.128

_SQL_ALL = (
    "SELECT point_id, "
    "       COUNT(*) AS n, "
    "       AVG(measure_value) AS mu, "
    "       STDDEV_SAMP(measure_value) AS sd, "
    "       MIN(measure_value) AS vmin, "
    "       MAX(measure_value) AS vmax, "
    "       SUM(status_code = 'OK') AS n_ok, "
    "       SUM(status_code = 'NOK') AS n_nok, "
    "       AVG(ABS(measure_value - prev)) AS mr_bar "
    "FROM ("
    "  SELECT point_id, ts, measure_value, status_code, "
    "         LAG(measure_value) OVER (PARTITION BY point_id ORDER BY ts) AS prev "
    "  FROM mes_paint_param_result{w}"
    ") t"
)


def _capability(pid: str, row: dict[str, Any]) -> dict[str, Any]:
    """把一行聚合结果 + 规格限合成单点能力报告。

    ``row`` 需带 ``n/mu/sd/vmin/vmax/n_nok/mr_bar``（见 :data:`_SQL_ALL`）。
    """
    point = points_service.get_point(pid) or {}
    n = int(row.get("n") or 0)
    mu = as_float(row.get("mu"))
    sd = as_float(row.get("sd"))
    mr_bar = as_float(row.get("mr_bar"))
    lsl = as_float(point.get("lsl"))
    usl = as_float(point.get("usl"))

    # 组内 σ：MR_bar / d2；一个样本或全等值时无定义。
    # 拿不到组内 σ 就退回整体 σ（与 ``jac_stats.describe()`` 的 `sw or sigma_overall` 一致），
    # 否则 n=2 以上的点位会因为 MR_bar 缺失而整列 Cpk 变空。
    sd_within = (mr_bar / _D2_N2) if mr_bar else sd

    def _idx(sigma: float | None) -> tuple[float | None, float | None, float | None, float | None]:
        """返回 ``(index, cp, lsl侧, usl侧)``；sigma 不可用时全 None。"""
        if not (point.get("limits_valid") and n >= 2 and sigma and sigma > 0
                and mu is not None and lsl is not None and usl is not None):
            return None, None, None, None
        low = (mu - lsl) / (3.0 * sigma)
        high = (usl - mu) / (3.0 * sigma)
        return min(low, high), (usl - lsl) / (6.0 * sigma), low, high

    cpk, cp, cpl, cpu = _idx(sd_within)
    ppk, pp, ppl, ppu = _idx(sd)

    # 决策值：两个口径取**更保守**的那个。
    # 为什么不用"Cpk 优先"：过程不处于统计受控状态时（本数据集 σ_within 只有
    # σ_overall 的 44%~71%，逐日漂移显著）Cpk 会虚高 —— 本数据集 14 天窗口里
    # 全部 56 个涂装参数点在 Cpk 口径下都 ≥ 2.0（一个红灯都没有），而 Ppk 口径下有 7 点 < 1.33。
    # 红灯的意义就是"别让漂移溜过去"，所以取 min。
    cand = [(v, name) for v, name in ((cpk, "within"), (ppk, "overall")) if v is not None]
    if not cand:
        index, basis = None, None
    else:
        index, basis = min(cand, key=lambda t: t[0])

    return {
        "point": pid,
        "n": n,
        "mean": round_or_none(mu, 4),
        "sd": round_or_none(sd, 4),
        "sdWithin": round_or_none(sd_within, 4),
        "min": round_or_none(row.get("vmin"), 3),
        "max": round_or_none(row.get("vmax"), 3),
        "nok": int(row.get("n_nok") or 0),
        "lsl": lsl,
        "usl": usl,
        "target": as_float(point.get("target")),
        "cp": round_or_none(cp, 3),
        "cpk": round_or_none(cpk, 3),
        "cpl": round_or_none(cpl, 3),
        "cpu": round_or_none(cpu, 3),
        "pp": round_or_none(pp, 3),
        "ppk": round_or_none(ppk, 3),
        "ppl": round_or_none(ppl, 3),
        "ppu": round_or_none(ppu, 3),
        "index": round_or_none(index, 3),
        "basis": basis,
        "grade": jac_specs.grade(index),
        "acceptable": bool(index is not None and index >= CPK_ADEQUATE),
    }


@ttl_cache(300, name="services.quality.point_stats")
def point_stats(
    *,
    start: Any = None,
    end: Any = None,
    days: int = 0,
    shift: str | None = None,
    point: str | None = None,
) -> dict[str, Any]:
    """计算点位的均值 / 标准差 / Cp / Cpk。

    Args:
        start / end: ``YYYY-MM-DD[ HH:mm:ss]`` 本地时间窗。
        days: 未给 ``start``/``end`` 时取最近 N 个自然日；``0`` → :data:`DEFAULT_CPK_DAYS`。
            **不存在"全量口径"的默认值** —— 见 :data:`DEFAULT_CPK_DAYS` 的说明。
        shift: ``A`` / ``B``，``None`` 表示不分班次。
        point: 指定点位时只算这一个（走 ``idx_point_ts`` 前缀，比全表快 50 倍）。

    Returns:
        ``{point_id: {point,n,mean,sd,sdWithin,min,max,nok,lsl,usl,target,
        cp,cpk,cpl,cpu,pp,ppk,ppl,ppu,index,basis,grade,acceptable}}``

        * ``cpk``/``cp`` 是**组内**（within，MR_bar/d2）口径；
        * ``ppk``/``pp`` 是**整体**（overall，STDDEV_SAMP）口径；
        * ``index`` 是两者中更保守的那个，``basis`` 说明取自谁
          （``"within"`` / ``"overall"`` / ``None``）；
        * 所有阈值判断（``acceptable`` / ``grade`` / ``summary()``）都用 ``index``。

    Note:
        ``refresh`` 关键字会被 ``ttl_cache`` 吞掉（用于 ``?refresh=1`` 绕过缓存）。
    """
    w_start, w_stop, _ = cpk_window(days, start, end)

    where: list[str] = []
    params: list[Any] = []

    pid = nn(point)
    if pid:
        where.append("point_id = %s")
        params.append(pid)
    if w_start:
        where.append("ts >= %s")
        params.append(w_start)
    if w_stop:
        where.append("ts <= %s")
        params.append(w_stop)
    sh = (nn(shift) or "").strip().upper()
    if sh in ("A", "B"):
        where.append("shift = %s")
        params.append(sh)

    sql = _SQL_ALL
    # 过滤必须在**子查询内**：``LAG`` 要在"已过滤的行"上算移动极差，
    # 否则窗口会跨出时间范围（窗口外的上一件会被拉进来），
    # MR_bar 就不是"窗口内相邻件极差"了。
    sql = sql.format(w=(f" WHERE {' AND '.join(where)}" if where else ""))
    sql = f"{sql} GROUP BY point_id"

    rows = jac_db.query(sql, params)
    out: dict[str, Any] = {}
    for row in rows:
        row_pid = nn(row.get("point_id")) or ""
        if not row_pid:
            continue
        out[row_pid] = _capability(row_pid, row)

    # 有主数据但窗口内无记录的点也返回一行（cpk=None），前端下拉才不会"点进去空白"
    for pid_all in points_service.POINT_IDS:
        if pid_all not in out:
            out[pid_all] = _capability(pid_all, {"n": 0})
    return out


def cpk_map(**kwargs: Any) -> dict[str, float]:
    """``{point_id: index}``（前端 ``S.cpk`` 的形状）。

    用 ``index``（Cpk/Ppk 取保守值）而不是只看 ``cpk``：页面上的
    "Cpk = x（能力充足/不足）" 与首页红灯列表必须用**同一个数**，
    否则同一点位会在两个页面上一个绿一个红。
    """
    return {
        pid: float(item["index"])
        for pid, item in point_stats(**kwargs).items()
        if item.get("index") is not None
    }


def cpk_of(point_id: str, **kwargs: Any) -> dict[str, Any]:
    """单点能力报告；点号不存在抛 ``UNKNOWN_POINT``。"""
    point = points_service.require_point(point_id)
    stats = point_stats(point=point["point_id"], **kwargs)
    return stats.get(point["point_id"]) or _capability(point["point_id"], {"n": 0})


def summary(
    *,
    start: Any = None,
    end: Any = None,
    days: int = 0,
    shift: str | None = None,
) -> dict[str, Any]:
    """overview / spc 用的聚合：``{cpkAvg, cpkLow, cpkLowCount, cpkGrade{}, worst, window}``。

    * ``cpkAvg`` —— 全部**算得出 Cpk** 的点位的算术平均（算不出时不参与）。
    * ``cpkLow`` —— ``Cpk < 1.33`` 的点 ``{point: cpk}``，按 Cpk 升序。
      前端直接展开成对象遍历，**必须**是 ``{}`` 而不是 ``null``。
    * ``worst`` —— Cpk 最低的那个点的完整报告（首页"最差点位"卡片用）。
    * ``window`` —— 实际使用的窗口 ``{start, stop, days}``，页面标题要写清楚
      "近 N 天 Cpk"，否则读者会以为是终身指标。

    未显式给 ``start``/``end`` 时退化为"最近 ``days`` 个自然日"
    （``days=0`` → :data:`DEFAULT_CPK_DAYS`）。
    """
    w_start, w_stop, w_days = cpk_window(days, start, end)
    # 传**原始**参数而不是已归一化的 w_start/w_stop：``point_stats`` 自己会调
    # ``cpk_window``，而缓存键是函数参数。如果这里传格式化后的字符串、
    # ``cpk_map(days=...)`` 传 days，两条路径就会各查一次 190ms 的全点位聚合 ——
    # ``spc.package()`` 正好两个都调，白白多扫一遍 3.5 万行。
    stats = point_stats(start=start, end=end, days=days, shift=shift)
    # 口径：拿 ``index``（Cpk/Ppk 保守值），**不是**只看 ``cpk`` —— 见 ``_capability``。
    # 键名沿用 ``cpkAvg``/``cpkLow``（前端 ``Overview.vue`` 与 ``tools/contract_check.py``
    # 都依赖这两个名字），但语义是"决策能力指数"。
    graded = {pid: item for pid, item in stats.items() if item.get("index") is not None}

    # 平均能力：用原始值算，避免 56 个 3 位小数再平均的舍入累积
    raw = [item["index"] for item in graded.values()]
    cpk_avg = round(sum(raw) / len(raw), 3) if raw else None

    low = sorted(
        ((pid, float(item["index"])) for pid, item in graded.items() if item["index"] < CPK_ADEQUATE),
        key=lambda kv: kv[1],
    )

    grades: dict[str, int] = {}
    for item in graded.values():
        key = item.get("grade") or "unknown"
        grades[key] = grades.get(key, 0) + 1

    worst_pid = low[0][0] if low else None
    return {
        "cpkAvg": cpk_avg,
        "cpkLow": {pid: cpk for pid, cpk in low},
        "cpkLowCount": len(low),
        "cpkGrade": grades,
        "cpkPoints": len(graded),
        "worst": graded.get(worst_pid) if worst_pid else None,
        "window": {"start": w_start, "stop": w_stop, "days": w_days},
    }
