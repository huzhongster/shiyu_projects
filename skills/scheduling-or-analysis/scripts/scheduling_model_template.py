# -*- coding: utf-8 -*-
"""
排产影响分析 MILP 模板（PuLP + CBC）
=================================================
适用数据结构（与 POC 模拟数据.xlsx 同构）:
  - 需求:  产品 × 12个月 的订单量
  - 产能:  产品→产线分配、单产品开线所需人数、产线日产能、共享测试资源、人员池总量
  - 换型:  同线切换产品的停线损失
若实际数据字段与本模板不同构，不要硬套——按 references/modeling-guide.md
动态生成新的建模脚本（本文件仅作结构参考）。

决策变量: x[产品,产线,月] 产量(连续); act[产品,产线,月] 是否排产(0/1)
目标:     最大化各月累计交付之和(=最小化累计欠产, 越早交付越优)
关键坑:   单线同一时刻只生产一种产品 → 单线人力=当月品种人数最大值(线性化见下),
          两线求和 ≤ 人员池。勿对品种人数求和。
"""
import sys, io, json, calendar
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import pulp

# ============ DATA 区: 按实际数据修改（或改为从 JSON/DB 读入） ============
YEAR = 2027
MONTHS = list(range(12))
DEMAND = {  # 产品 -> 12个月需求
    "A": [16, 0,12, 5,14,14,15,36,40,15,28,36],
    "B": [18,14,22,29,20,20,22,15,11,22,23,15],
    "D": [ 8,16,28,24,28,38, 9,10, 0, 9,14, 8],
    "E": [15,15,40,14,30,20,15,14, 0,15,16,20],
    "F": [47,32, 2,32,15,20,12,46,10,12,15,17],
}
PRODUCTS = list(DEMAND.keys())
ASSIGN = {  # 产品 -> [(产线, 开线所需人数, 共享测试资源)]; 柔性产品可有多行
    "A": [("line1", 10, "T1")],
    "B": [("line1", 10, "T2")],
    "D": [("line2", 15, "T1")],
    "E": [("line2", 15, "T1"), ("line1", 10, "T1")],
    "F": [("line1", 10, "T2")],
}
LINES = ["line1", "line2"]
LINE_DAILY_CAP = {"line1": 2, "line2": 2}
BENCH_DAILY_CAP = {"T1": 2.0, "T2": 2.0}   # 无共享资源则置空 {} 并删除相关约束
CO_LOSS = 2.0        # 同线当月每多一个品种的换型产能损失(台)
BASE_WORKERS = 40    # 人员池基准
# ========================================================================

def workdays(year):
    return [sum(1 for d in range(1, calendar.monthrange(year, m)[1] + 1)
                if calendar.weekday(year, m, d) < 5) for m in range(1, 13)]

DAYS = workdays(YEAR)
LINE_CAP = {l: [LINE_DAILY_CAP[l] * DAYS[m] for m in MONTHS] for l in LINES}
BENCH_CAP = {b: [BENCH_DAILY_CAP[b] * DAYS[m] for m in MONTHS] for b in BENCH_DAILY_CAP}

def solve(workers, label="", bench_mult=1.0, line_mult=None, fair_floor=None):
    """单情景求解。bench_mult/line_mult 用于资源扩容对照; fair_floor 用于均衡交付。"""
    prob = pulp.LpProblem("sched_" + label, pulp.LpMaximize)
    line_mult = line_mult or {}
    lcap = {l: [LINE_CAP[l][m] * line_mult.get(l, 1.0) for m in MONTHS] for l in LINES}
    bcap = {b: [BENCH_CAP[b][m] * bench_mult for m in MONTHS] for b in BENCH_CAP}
    x, act, staff = {}, {}, {}
    for p in PRODUCTS:
        for (l, w, b) in ASSIGN[p]:
            for m in MONTHS:
                x[p, l, m] = pulp.LpVariable(f"x_{p}_{l}_{m}", lowBound=0)
                act[p, l, m] = pulp.LpVariable(f"a_{p}_{l}_{m}", cat="Binary")
    for l in LINES:
        for m in MONTHS:
            staff[l, m] = pulp.LpVariable(f"s_{l}_{m}", lowBound=0)
    cum = {p: {m: pulp.lpSum(x[p, l, mm] for (l, w, b) in ASSIGN[p] for mm in range(m + 1))
               for m in MONTHS} for p in PRODUCTS}
    prob += pulp.lpSum(cum[p][m] for p in PRODUCTS for m in MONTHS)
    for p in PRODUCTS:
        cumdem = 0
        for m in MONTHS:
            cumdem += DEMAND[p][m]
            prob += cum[p][m] <= cumdem
            for (l, w, b) in ASSIGN[p]:
                prob += x[p, l, m] <= lcap[l][m] * act[p, l, m]
        if fair_floor:
            prob += pulp.lpSum(x[p, l, mm] for (l, w, b) in ASSIGN[p] for mm in MONTHS) \
                    >= fair_floor * sum(DEMAND[p])
    for l in LINES:
        for m in MONTHS:
            acts = [act[p, l, m] for p in PRODUCTS for (ll, w, b) in ASSIGN[p] if ll == l]
            xs = [x[p, l, m] for p in PRODUCTS for (ll, w, b) in ASSIGN[p] if ll == l]
            prob += pulp.lpSum(xs) + CO_LOSS * (pulp.lpSum(acts) - 1) <= lcap[l][m]
            for p in PRODUCTS:
                for (ll, w, b) in ASSIGN[p]:
                    if ll == l:
                        prob += staff[l, m] >= w * act[p, l, m]  # 单线人力=max(品种人数)
    for m in MONTHS:
        prob += pulp.lpSum(staff[l, m] for l in LINES) <= workers
    for bch in BENCH_CAP:
        for m in MONTHS:
            prob += pulp.lpSum(x[p, l, m] for p in PRODUCTS
                               for (l, w, b) in ASSIGN[p] if b == bch) <= bcap[bch][m]
    prob.solve(pulp.PULP_CBC_CMD(msg=0))

    prod = {p: sum(pulp.value(x[p, l, m]) or 0 for (l, w, b) in ASSIGN[p] for m in MONTHS) for p in PRODUCTS}
    dem = {p: sum(DEMAND[p]) for p in PRODUCTS}
    return {
        "workers": workers, "label": label, "status": pulp.LpStatus[prob.status],
        "total_demand": sum(dem.values()),
        "total_prod": round(sum(prod.values()), 1),
        "fulfillment": round(100 * sum(prod.values()) / sum(dem.values()), 1),
        "prod": {p: round(prod[p], 1) for p in PRODUCTS},
        "backlog": {p: round(dem[p] - prod[p], 1) for p in PRODUCTS},
        "line_use": {l: [round(sum(pulp.value(x[p, l, m]) or 0
                     for p in PRODUCTS for (ll, w, b) in ASSIGN[p] if ll == l), 1)
                     for m in MONTHS] for l in LINES},
        "bench_use": {bch: [round(sum(pulp.value(x[p, l, m]) or 0
                      for p in PRODUCTS for (l, w, b) in ASSIGN[p] if b == bch), 1)
                      for m in MONTHS] for bch in BENCH_CAP},
        "staff_use": [round(sum(pulp.value(staff[l, m]) or 0 for l in LINES), 0) for m in MONTHS],
        "peak_staff": max(round(sum(pulp.value(staff[l, m]) or 0 for l in LINES), 0) for m in MONTHS),
        "monthly_prod": [round(sum(pulp.value(x[p, l, m]) or 0
                         for p in PRODUCTS for (l, w, b) in ASSIGN[p]), 1) for m in MONTHS],
    }

def run_scenarios(worker_list, extra=None, out_json="scenario_results.json"):
    """人员梯度扫描 + 可选扩容/均衡对照，结果写 JSON 供图表脚本复用。"""
    results = [solve(w, f"{w}人") for w in worker_list]
    for r in results:
        print(f"[{r['label']}] 交付率 {r['fulfillment']}%  欠产 {r['backlog']}  峰值用人 {r['peak_staff']:.0f}")
    for kw in (extra or []):
        r = solve(**kw)
        print(f"[{r['label']}] {r['status']} 交付率 {r['fulfillment']}%  欠产 {r['backlog']}")
        results.append(r)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"days": DAYS, "demand": DEMAND, "line_cap": LINE_CAP,
                   "bench_cap": BENCH_CAP, "results": results}, f, ensure_ascii=False, indent=1)
    print(f"结果已保存 {out_json}")
    return results

if __name__ == "__main__":
    # 标准用法: 人员梯度 ±、再找断崖点；然后做扩容/均衡对照证明瓶颈所在
    run_scenarios(
        worker_list=[45, 40, 35, 30, 25, 20, 15, 10],
        extra=[
            dict(workers=BASE_WORKERS, label="测试台扩容x2", bench_mult=2.0),
            dict(workers=BASE_WORKERS, label="line1+50%", line_mult={"line1": 1.5}),
            dict(workers=BASE_WORKERS, label="均衡交付60%", fair_floor=0.6),
        ],
    )
