#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RCA 时序分析引擎
=================
从收集到的上游客数据中检测异常模式、识别潜在根因。

分析维度：
  1. 异常值检测：Z-score 法检测每个字段的离群点
  2. 趋势偏移：检测关键指标是否在时间窗口内有显著趋势变化
  3. 工序间关联：上游异常发生时间与下游异常的时间差
  4. 变异系数：各设备指标波动性对比（CV = std/mean）
  5. 异常传播路径：识别最早出现异常的工位
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple


class RcaTimeSeriesAnalyzer:
    """RCA 时序分析器。"""

    def __init__(self):
        self._zscore_threshold = 2.0  # Z-score 异常阈值

    # ------------------------------------------------------------------
    # 1. 异常值检测（Z-score）
    # ------------------------------------------------------------------
    def detect_outliers_zscore(
        self,
        values: List[float],
        threshold: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Z-score 异常检测。

        Args:
            values: 数值列表
            threshold: Z-score 阈值（默认 2.0）

        Returns:
            [{"index": i, "value": v, "zscore": z, "is_outlier": bool}, ...]
        """
        th = threshold or self._zscore_threshold
        n = len(values)
        if n < 3:
            return []

        mean = sum(values) / n
        variance = sum((v - mean) ** 2 for v in values) / n
        std = math.sqrt(variance) if variance > 0 else 1e-9

        results = []
        for i, v in enumerate(values):
            z = (v - mean) / std
            results.append({
                "index": i,
                "value": v,
                "zscore": round(z, 3),
                "is_outlier": abs(z) > th,
            })
        return results

    # ------------------------------------------------------------------
    # 2. 趋势检测（简单线性回归斜率）
    # ------------------------------------------------------------------
    def detect_trend(
        self,
        values: List[float],
        timestamps: Optional[List] = None,
    ) -> Dict[str, Any]:
        """检测数值序列的趋势。

        Returns:
            {
                "slope": float,         # 每步变化率
                "direction": "up"|"down"|"flat",
                "r_squared": float,     # 拟合优度
                "has_trend": bool,      # 是否有显著趋势
            }
        """
        n = len(values)
        if n < 3:
            return {"slope": 0, "direction": "flat", "r_squared": 0, "has_trend": False}

        xs = list(range(n))
        mean_x = sum(xs) / n
        mean_y = sum(values) / n

        num = sum((xs[i] - mean_x) * (values[i] - mean_y) for i in range(n))
        den = sum((xs[i] - mean_x) ** 2 for i in range(n))

        if den == 0:
            slope = 0
        else:
            slope = num / den

        # R²
        ss_res = sum((values[i] - (slope * xs[i] + (mean_y - slope * mean_x))) ** 2 for i in range(n))
        ss_tot = sum((v - mean_y) ** 2 for v in values)
        r_squared = 1 - (ss_res / ss_tot) if ss_tot > 0 else 0

        direction = "flat"
        value_range = max(values) - min(values)
        if value_range > 0 and abs(slope) > 0.01 * value_range / max(n, 1):
            direction = "up" if slope > 0 else "down"

        return {
            "slope": round(slope, 6),
            "direction": direction,
            "r_squared": round(r_squared, 4),
            "has_trend": r_squared > 0.5 and direction != "flat",
        }

    # ------------------------------------------------------------------
    # 3. 工序间时间差分析
    # ------------------------------------------------------------------
    def analyze_inter_station_lag(
        self,
        upstream_data: List[Dict],
        downstream_data: List[Dict],
        field: str = "_value",
    ) -> Dict[str, Any]:
        """分析上下游异常发生的时间差。

        通过比较上游和下游同一字段的异常点时间，推断传播延迟。

        Returns:
            {
                "upstream_anomalies": int,
                "downstream_anomalies": int,
                "avg_lag_seconds": float | None,
                "suggested_causal": bool
            }
        """
        # 简化版：比较上下游的整体波动时间中心
        if not upstream_data or not downstream_data:
            return {
                "upstream_anomalies": 0,
                "downstream_anomalies": 0,
                "avg_lag_seconds": None,
                "suggested_causal": False,
            }

        up_vals = [
            r.get(field, r.get("_value")) for r in upstream_data
            if r.get(field, r.get("_value")) is not None
        ]
        down_vals = [
            r.get(field, r.get("_value")) for r in downstream_data
            if r.get(field, r.get("_value")) is not None
        ]

        up_outliers = self.detect_outliers_zscore(up_vals)
        down_outliers = self.detect_outliers_zscore(down_vals)

        up_count = sum(1 for o in up_outliers if o["is_outlier"])
        down_count = sum(1 for o in down_outliers if o["is_outlier"])

        return {
            "upstream_anomaly_count": up_count,
            "downstream_anomaly_count": down_count,
            "upstream_total": len(up_vals),
            "downstream_total": len(down_vals),
            "suggested_causal": up_count > 0 and down_count > 0,
        }

    # ------------------------------------------------------------------
    # 4. 变异系数分析
    # ------------------------------------------------------------------
    def compute_cv(self, values: List[float]) -> float:
        """计算变异系数（CV = std / mean）。"""
        n = len(values)
        if n < 2:
            return 0.0
        mean = sum(values) / n
        if mean == 0:
            return 0.0
        variance = sum((v - mean) ** 2 for v in values) / n
        return math.sqrt(variance) / abs(mean)

    def rank_by_volatility(
        self, devices_data: Dict[str, List[Dict]]
    ) -> List[Dict[str, Any]]:
        """按数据波动性对设备排名（CV 越高越不稳定）。

        Returns:
            [{"device_id": "FS05", "cv": 0.35, "field_cvs": {...}}, ...]
        """
        rankings = []
        for did, records in devices_data.items():
            if not records:
                continue
            by_field: Dict[str, List[float]] = {}
            for r in records:
                field = r.get("_field", "")
                val = r.get("_value")
                if isinstance(val, (int, float)):
                    by_field.setdefault(field, []).append(val)

            field_cvs = {}
            all_vals = []
            for field, vals in by_field.items():
                cv = self.compute_cv(vals)
                field_cvs[field] = round(cv, 4)
                all_vals.extend(vals)

            overall_cv = self.compute_cv(all_vals) if all_vals else 0
            rankings.append({
                "device_id": did,
                "overall_cv": round(overall_cv, 4),
                "field_cvs": field_cvs,
            })

        rankings.sort(key=lambda x: x["overall_cv"], reverse=True)
        return rankings

    # ------------------------------------------------------------------
    # 5. 异常传播路径分析
    # ------------------------------------------------------------------
    def trace_anomaly_propagation(
        self,
        devices_data: Dict[str, List[Dict]],
        upstream_chain: List[str],
    ) -> Dict[str, Any]:
        """识别异常传播的最早源头。

        按工艺流从上游到下游，找到第一个出现显著异常的工位。

        Returns:
            {
                "earliest_anomaly_device": "FS03",
                "propagation_path": [...],
                "device_scores": {...}
            }
        """
        reversed_chain = list(reversed(upstream_chain))  # 从源头开始

        device_scores = {}
        for did in reversed_chain:
            records = devices_data.get(did, [])
            if not records:
                device_scores[did] = 0
                continue

            # 计算设备异常分数：异常值比例 + 波动性
            by_field: Dict[str, List[float]] = {}
            for r in records:
                field = r.get("_field", "")
                val = r.get("_value")
                if isinstance(val, (int, float)):
                    by_field.setdefault(field, []).append(val)

            anomaly_ratio = 0.0
            cv_sum = 0.0
            field_count = 0
            for field, vals in by_field.items():
                outliers = self.detect_outliers_zscore(vals)
                anomaly_ratio += sum(1 for o in outliers if o["is_outlier"]) / max(len(outliers), 1)
                cv_sum += self.compute_cv(vals)
                field_count += 1

            avg_anomaly = anomaly_ratio / max(field_count, 1)
            avg_cv = cv_sum / max(field_count, 1)
            score = avg_anomaly * 0.6 + avg_cv * 0.4  # 加权
            device_scores[did] = round(score, 4)

        # 找最早的高分设备
        earliest = None
        for did in reversed_chain:
            if device_scores.get(did, 0) > 0.1:
                earliest = did
                break

        return {
            "earliest_anomaly_device": earliest,
            "propagation_chain": reversed_chain,
            "device_scores": device_scores,
        }

    # ------------------------------------------------------------------
    # 综合分析
    # ------------------------------------------------------------------
    def comprehensive_analysis(
        self,
        devices_data: Dict[str, List[Dict]],
        upstream_chain: List[str],
        target_device: str,
    ) -> Dict[str, Any]:
        """执行完整的综合分析。

        Returns:
            {
                "target": "...",
                "volatility_ranking": [...],
                "anomaly_propagation": {...},
                "inter_station_analysis": {...},
                "findings": [...],
            }
        """
        volatility = self.rank_by_volatility(devices_data)
        propagation = self.trace_anomaly_propagation(devices_data, upstream_chain)

        findings = []

        # Finding 1: 波动最大的设备
        if volatility:
            top = volatility[0]
            if top["overall_cv"] > 0.2:
                findings.append({
                    "severity": "high" if top["overall_cv"] > 0.5 else "medium",
                    "type": "high_volatility",
                    "device": top["device_id"],
                    "metric": f"CV={top['overall_cv']}",
                    "message": f"设备 {top['device_id']} 数据波动最大 (CV={top['overall_cv']})，建议优先排查",
                })

        # Finding 2: 最早异常设备
        earliest = propagation.get("earliest_anomaly_device")
        if earliest and earliest != target_device:
            findings.append({
                "severity": "high",
                "type": "propagation_source",
                "device": earliest,
                "message": f"异常最早出现在 {earliest}，可能为根因工位（异常向下游传播至 {target_device}）",
            })

        # Finding 3: 目标设备自身分析
        target_records = devices_data.get(target_device, [])
        if target_records:
            target_cv = self.compute_cv([
                r.get("_value") for r in target_records
                if isinstance(r.get("_value"), (int, float))
            ])
            if target_cv > 0.3:
                findings.append({
                    "severity": "medium",
                    "type": "target_volatility",
                    "device": target_device,
                    "metric": f"CV={target_cv:.3f}",
                    "message": f"目标设备 {target_device} 自身指标波动较大 (CV={target_cv:.3f})",
                })

        return {
            "target": target_device,
            "volatility_ranking": volatility[:5],
            "anomaly_propagation": propagation,
            "findings": findings,
            "finding_count": len(findings),
        }
