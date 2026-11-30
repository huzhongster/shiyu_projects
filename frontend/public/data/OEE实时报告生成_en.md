# OEE Capacity & Efficiency Comprehensive Assessment Report

> **Report Type**: E1 — OEE Overview Statistics
> **Analysis Period**: 2026-05-24 ~ 2026-05-30 (Past 7 Days)
> **Equipment Scope**: All Equipment (CNC-01, CNC-02, INJ-01, STP-01, ASM-01)
> **Generated**: 2026-05-31
> **Data Source**: `oee_daily_summary` Table

---

## 1. Overall OEE Overview

| Metric | Value |
|------|------|
| **Plant-wide Weighted Average OEE** | **87.4%** 🟢 World-Class |
| Weighted Avg. Availability (A) | 94.1% |
| Weighted Avg. Performance (P) | 95.2% |
| Weighted Avg. Quality (Q) | 97.5% |
| 7-Day Total Output | 130,638 units |
| 7-Day Good Output | 126,014 units |
| 7-Day Defect Output | 4,624 units |
| Overall Yield Rate | 96.46% |

> **Rating**: 🟢 **World-Class Level** (OEE ≥ 85%), overall equipment efficiency performance is excellent.

---

## 2. Equipment OEE Ranking

| Rank | Equipment ID | Equipment Name | Avg OEE | Availability (A) | Performance (P) | Quality (Q) | Rating | 7-Day Output |
|:----:|---------|----------|:--------:|:---------:|:---------:|:---------:|------|--------:|
| 🥇 1 | CNC-01 | CNC Machining Center #1 | **93.0%** | 97.1% | 97.4% | 98.3% | 🟢 World-Class | 6,675 |
| 🥈 2 | STP-01 | Stamping Press #1 | **88.9%** | 94.6% | 96.1% | 97.9% | 🟢 World-Class | 104,748 |
| 🥉 3 | CNC-02 | CNC Machining Center #2 | **81.5%** | 93.1% | 94.2% | 92.8% | 🟡 Good | 6,105 |
| 4 | INJ-01 | Injection Molding Machine #1 | **72.2%** | 93.5% | 89.6% | 86.2% | 🟡 Good | 11,261 |
| 5 | ASM-01 | Assembly Line #1 | **53.5%** | 78.2% | 81.5% | 84.5% | 🔴 Poor | 1,849 |

---

## 3. Equipment OEE Volatility Analysis

| Equipment | Avg OEE | Max OEE | Min OEE | Std Dev | Volatility Assessment |
|------|:--------:|:--------:|:--------:|:------:|----------|
| CNC-01 | 93.0% | 96.4% | 90.3% | 2.09 | ✅ Stable |
| STP-01 | 88.9% | 93.4% | 82.1% | 3.45 | ✅ Fairly Stable |
| CNC-02 | 81.5% | 91.1% | 74.8% | 5.56 | ⚠️ Fluctuating |
| INJ-01 | 72.2% | 74.4% | 67.8% | 2.46 | ✅ Stable (Low Level) |
| ASM-01 | 53.5% | 67.5% | 34.6% | 11.64 | 🔴 Highly Volatile |

---

## 4. Daily OEE Trend

| Date | Daily Avg OEE | Daily Avg Availability | Daily Avg Performance | Daily Avg Quality | Daily Total Output | Daily Good Output |
|------|:--------:|:----------:|:----------:|:----------:|:--------:|:--------:|
| 05-24 (Sat) | 75.6% | 84.6% | 94.7% | 92.6% | 11,566 | 11,081 |
| 05-25 (Sun) | 80.7% | 94.8% | 92.3% | 91.6% | 22,131 | 21,370 |
| 05-26 (Mon) | 79.7% | 95.0% | 91.3% | 91.4% | 22,293 | 21,546 |
| 05-27 (Tue) | 73.5% | 84.9% | 91.4% | 92.7% | 22,294 | 21,564 |
| 05-28 (Wed) | 76.4% | 89.7% | 91.2% | 92.5% | 20,365 | 19,669 |
| 05-29 (Thu) | 78.0% | 92.9% | 90.6% | 92.0% | 21,387 | 20,651 |
| 05-30 (Fri) | 76.5% | 98.7% | 88.2% | 87.7% | 10,602 | 10,133 |

**Trend Analysis**:
- Daily average OEE fluctuated between **73.5% ~ 80.7%**, overall in the "Good" range
- **May 27 (Tuesday)** was the lowest point (73.5%), primarily impacted by severe ASM-01 assembly line downtime (availability only 57.9%)
- **May 25 (Sunday)** was the highest point (80.7%), with all equipment operating in good condition
- May 30 (Friday) output halved due to only a half-day production schedule (planned time: 480 min vs. weekday norm: 960 min)

---

## 5. Six Big Losses Analysis

| Loss Category | ASM-01 | INJ-01 | STP-01 | CNC-02 | CNC-01 | Plant Avg |
|----------|:------:|:------:|:------:|:------:|:------:|:--------:|
| 🔴 Breakdown Loss | 16.2% | 3.1% | 2.9% | 1.8% | 0.0% | **4.8%** |
| 🟠 Setup & Adjustment | 2.4% | 1.5% | 0.6% | 2.6% | 0.3% | **1.5%** |
| 🟡 Minor Stops | 9.3% | 1.8% | 0.0% | 1.3% | 0.6% | **2.6%** |
| 🟢 Reduced Speed | 13.2% | 9.2% | 2.6% | 5.4% | 2.9% | **6.7%** |
| 🔵 Startup Defects | 2.2% | 3.2% | 0.5% | 1.4% | 0.4% | **1.5%** |
| 🟣 Process Defects | 8.1% | 8.3% | 1.5% | 5.0% | 1.3% | **4.8%** |

### Key Findings

1. **ASM-01 (Assembly Line #1)** is the biggest problem equipment:
   - Breakdown loss as high as **16.2%** (7-day cumulative breakdown downtime: 891 minutes ≈ 14.9 hours)
   - Reduced speed loss **13.2%**, minor stops **9.3%**
   - **Recommendation**: Prioritize root cause investigation of assembly line equipment aging/failures; establish a preventive maintenance plan

2. **INJ-01 (Injection Molding Machine #1)** — reduced speed + defect issues are prominent:
   - Reduced speed loss **9.2%**, process defects **8.3%**
   - **Recommendation**: Check injection molding process parameter stability; optimize mold temperature control

3. **CNC-01 (Machining Center #1)** — best performer:
   - Zero breakdown downtime; all losses controlled within 3%
   - Can serve as a benchmark equipment for promoting operational best practices

---

## 6. Target Achievement Analysis

| Equipment | Avg OEE | Target OEE | Gap | Days On Target | Achievement Rate |
|------|:--------:|:--------:|:----:|:--------:|:------:|
| CNC-01 | 93.0% | 85.0% | +8.0% ✅ | 7/7 | **100%** |
| STP-01 | 88.9% | 90.0% | -1.1% ⚠️ | 4/7 | 57.1% |
| CNC-02 | 81.5% | 85.0% | -3.5% ⚠️ | 2/7 | 28.6% |
| INJ-01 | 72.2% | 80.0% | -7.8% 🔴 | 0/7 | **0%** |
| ASM-01 | 53.5% | 75.0% | -21.5% 🔴 | 0/7 | **0%** |

- **CNC-01** is the only equipment with 100% target achievement, outstanding performance
- **INJ-01** and **ASM-01** never met their targets in the 7-day period, requiring focused attention
- Plant-wide achievement rate is only **37.1%** (13/35 equipment-days), significant room for improvement

---

## 7. Comprehensive Assessment & Recommendations

### Overall Assessment
The plant-wide weighted OEE is **87.4%**, reaching world-class level, but this is mainly driven by the high-output STP-01 (Stamping Press) pulling up the weighted average. There is significant variation among equipment, showing a clear polarization phenomenon.

### Priority Improvement Directions

| Priority | Equipment | Issue | Expected Benefit |
|:------:|------|------|----------|
| 🔴 P0 | ASM-01 | Breakdown downtime (16.2%) + reduced speed (13.2%) | OEE can improve by 20%+ |
| 🟠 P1 | INJ-01 | Reduced speed (9.2%) + process defects (8.3%) | OEE can improve by 10%+ |
| 🟡 P2 | CNC-02 | Setup & adjustment (2.6%) + process defects (5.0%) | OEE can improve by 5%+ |
| 🟢 P3 | STP-01 | Occasional fluctuations, 1.1% target gap | Stabilize at 90%+ |

### Specific Recommendations

1. **ASM-01 Emergency Maintenance**: Schedule comprehensive overhaul, prioritize investigation of root causes behind the 891 minutes of breakdown downtime; establish critical spare parts inventory
2. **INJ-01 Process Optimization**: Analyze injection molding temperature/pressure curves to reduce speed loss; strengthen first-piece inspection to reduce startup defects
3. **CNC-02 Setup Standardization**: Implement SMED (Single-Minute Exchange of Die) methodology to reduce setup & adjustment time by 50%
4. **Benchmark Promotion**: Codify CNC-01's zero-failure operational experience into SOPs and promote to other equipment

---

*Report auto-generated by OEE Capacity & Efficiency Analysis System*
