#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
复杂数据分析通用脚本
=====================
提供多种常用复杂分析方法，读取 CSV 输出图表与汇总 JSON。

用法:
    python complex_analysis.py --csv <input.csv> \
        --value-col duration_ms [--time-col full_datetime] \
        --method zscore|3sigma|iqr|iforest|rolling|corr \
        [--window 20] [--threshold 3.0] [--output-dir log/output]

方法说明:
    zscore / 3sigma — Z-Score 离群检测（threshold 默认 3.0）
    iqr             — 四分位距（1.5*IQR）离群检测
    iforest         — 孤立森林（需 scikit-learn，缺失自动回退 3sigma）
    rolling         — 滑动窗口均值±3σ 越界检测（window 默认 20）
    corr            — 多列相关性矩阵（--value-col 传逗号分隔多列）

输出:
    <output-dir>/complex_<method>.png
    <output-dir>/complex_summary.json
"""

import argparse
import csv
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def load_csv(path):
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def extract_series(rows, value_col, time_col):
    xs, ys = [], []
    for i, r in enumerate(rows):
        v = _f(r.get(value_col))
        if v is None:
            continue
        xs.append(str(r.get(time_col)) if time_col else str(i))
        ys.append(v)
    return xs, np.array(ys)


def plot_anomalies(xs, ys, mask, title, path, extra_lines=None):
    fig, ax = plt.subplots(figsize=(14, 6))
    idx = np.arange(len(ys))
    ax.plot(idx, ys, color="#2196F3", linewidth=0.8, alpha=0.8, label="数据")
    if mask.any():
        ax.scatter(idx[mask], ys[mask], color="#F44336", s=25, zorder=5,
                   label=f"异常点 ({int(mask.sum())})")
    for label, val, color in (extra_lines or []):
        ax.axhline(y=val, color=color, linestyle="--", linewidth=0.8, label=label)
    # 稀疏化 x 轴标签
    step = max(len(xs) // 12, 1)
    ax.set_xticks(idx[::step])
    ax.set_xticklabels([xs[i] for i in idx[::step]], rotation=30, ha="right", fontsize=7)
    ax.set_title(title)
    ax.legend(fontsize=8)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] 图表已保存: {path}")


def method_zscore(xs, ys, args, output_dir):
    mean, std = float(np.mean(ys)), float(np.std(ys))
    if std == 0:
        return {"error": "标准差为0，无法做Z-Score检测"}
    z = np.abs((ys - mean) / std)
    mask = z > args.threshold
    path = os.path.join(output_dir, "complex_zscore.png")
    plot_anomalies(xs, ys, mask, f"Z-Score 离群检测 (|z|>{args.threshold})", path,
                   extra_lines=[(f"均值 {mean:.1f}", mean, "gray"),
                                (f"上界 {mean + args.threshold * std:.1f}", mean + args.threshold * std, "red"),
                                (f"下界 {mean - args.threshold * std:.1f}", mean - args.threshold * std, "red")])
    return {
        "mean": mean, "std": std, "threshold": args.threshold,
        "anomaly_count": int(mask.sum()), "total": len(ys),
        "anomaly_rate_pct": float(mask.sum() / len(ys) * 100),
        "anomalies": [{"index": int(i), "time": xs[i], "value": float(ys[i]), "z": float(z[i])}
                      for i in np.where(mask)[0][:50]],
        "chart": "complex_zscore.png",
    }


def method_iqr(xs, ys, args, output_dir):
    q1, q3 = np.percentile(ys, 25), np.percentile(ys, 75)
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    mask = (ys < lo) | (ys > hi)
    path = os.path.join(output_dir, "complex_iqr.png")
    plot_anomalies(xs, ys, mask, "IQR 离群检测 (1.5×IQR)", path,
                   extra_lines=[(f"上界 {hi:.1f}", hi, "red"), (f"下界 {lo:.1f}", lo, "red")])
    return {
        "q1": float(q1), "q3": float(q3), "iqr": float(iqr),
        "lower": float(lo), "upper": float(hi),
        "anomaly_count": int(mask.sum()), "total": len(ys),
        "anomaly_rate_pct": float(mask.sum() / len(ys) * 100),
        "anomalies": [{"index": int(i), "time": xs[i], "value": float(ys[i])}
                      for i in np.where(mask)[0][:50]],
        "chart": "complex_iqr.png",
    }


def method_iforest(xs, ys, args, output_dir):
    try:
        from sklearn.ensemble import IsolationForest
    except ImportError:
        print("[WARN] scikit-learn 未安装，回退到 3sigma")
        return method_zscore(xs, ys, args, output_dir)

    model = IsolationForest(contamination=0.02, random_state=42)
    pred = model.fit_predict(ys.reshape(-1, 1))
    mask = pred == -1
    path = os.path.join(output_dir, "complex_iforest.png")
    plot_anomalies(xs, ys, mask, "孤立森林异常检测 (contamination=2%)", path)
    return {
        "algorithm": "IsolationForest", "contamination": 0.02,
        "anomaly_count": int(mask.sum()), "total": len(ys),
        "anomaly_rate_pct": float(mask.sum() / len(ys) * 100),
        "anomalies": [{"index": int(i), "time": xs[i], "value": float(ys[i])}
                      for i in np.where(mask)[0][:50]],
        "chart": "complex_iforest.png",
    }


def method_rolling(xs, ys, args, output_dir):
    w = args.window
    if len(ys) < w * 2:
        return {"error": f"数据量 {len(ys)} 不足以做窗口 {w} 的滑动分析"}
    roll_mean = np.convolve(ys, np.ones(w) / w, mode="same")
    # 滑动 std
    roll_std = np.array([np.std(ys[max(0, i - w // 2):i + w // 2 + 1]) for i in range(len(ys))])
    mask = np.abs(ys - roll_mean) > 3 * roll_std
    fig, ax = plt.subplots(figsize=(14, 6))
    idx = np.arange(len(ys))
    ax.plot(idx, ys, color="#2196F3", linewidth=0.7, alpha=0.7, label="数据")
    ax.plot(idx, roll_mean, color="#4CAF50", linewidth=1.5, label=f"滑动均值 (w={w})")
    ax.fill_between(idx, roll_mean - 3 * roll_std, roll_mean + 3 * roll_std,
                    color="#4CAF50", alpha=0.15, label="±3σ 带")
    if mask.any():
        ax.scatter(idx[mask], ys[mask], color="#F44336", s=25, zorder=5,
                   label=f"越界点 ({int(mask.sum())})")
    step = max(len(xs) // 12, 1)
    ax.set_xticks(idx[::step])
    ax.set_xticklabels([xs[i] for i in idx[::step]], rotation=30, ha="right", fontsize=7)
    ax.set_title(f"滑动窗口分析 (窗口={w}, ±3σ)")
    ax.legend(fontsize=8)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    path = os.path.join(output_dir, "complex_rolling.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] 图表已保存: {path}")
    return {
        "window": w, "anomaly_count": int(mask.sum()), "total": len(ys),
        "anomaly_rate_pct": float(mask.sum() / len(ys) * 100),
        "anomalies": [{"index": int(i), "time": xs[i], "value": float(ys[i])}
                      for i in np.where(mask)[0][:50]],
        "chart": "complex_rolling.png",
    }


def method_corr(rows, value_cols, output_dir):
    cols = [c.strip() for c in value_cols.split(",") if c.strip()]
    if len(cols) < 2:
        return {"error": "corr 方法需要至少2个列（--value-col 逗号分隔）"}
    data = {}
    for c in cols:
        vals = [_f(r.get(c)) for r in rows]
        data[c] = [v for v in vals]
    # 只保留全部列均有值的行
    n = len(rows)
    keep = [i for i in range(n) if all(data[c][i] is not None for c in cols)]
    mat = np.array([[data[c][i] for i in keep] for c in cols])
    if mat.shape[1] < 3:
        return {"error": "有效样本不足"}
    corr = np.corrcoef(mat)

    fig, ax = plt.subplots(figsize=(8, 7))
    im = ax.imshow(corr, cmap="RdBu_r", vmin=-1, vmax=1)
    ax.set_xticks(range(len(cols)))
    ax.set_yticks(range(len(cols)))
    ax.set_xticklabels(cols, rotation=30, ha="right", fontsize=8)
    ax.set_yticklabels(cols, fontsize=8)
    for i in range(len(cols)):
        for j in range(len(cols)):
            ax.text(j, i, f"{corr[i, j]:.2f}", ha="center", va="center", fontsize=9)
    fig.colorbar(im)
    ax.set_title("相关性矩阵")
    fig.tight_layout()
    path = os.path.join(output_dir, "complex_corr.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] 图表已保存: {path}")

    pairs = []
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            pairs.append({"pair": f"{cols[i]} vs {cols[j]}", "corr": float(corr[i, j])})
    pairs.sort(key=lambda p: -abs(p["corr"]))
    return {"columns": cols, "samples": len(keep), "pairs": pairs, "chart": "complex_corr.png"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--value-col", required=True)
    ap.add_argument("--time-col", default=None)
    ap.add_argument("--method", required=True,
                    choices=["zscore", "3sigma", "iqr", "iforest", "rolling", "corr"])
    ap.add_argument("--window", type=int, default=20)
    ap.add_argument("--threshold", type=float, default=3.0)
    ap.add_argument("--output-dir", default="log/output")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    rows = load_csv(args.csv)

    if args.method == "corr":
        result = method_corr(rows, args.value_col, args.output_dir)
    else:
        xs, ys = extract_series(rows, args.value_col, args.time_col)
        if len(ys) == 0:
            result = {"error": f"列 {args.value_col} 无有效数值"}
        elif args.method in ("zscore", "3sigma"):
            result = method_zscore(xs, ys, args, args.output_dir)
        elif args.method == "iqr":
            result = method_iqr(xs, ys, args, args.output_dir)
        elif args.method == "iforest":
            result = method_iforest(xs, ys, args, args.output_dir)
        else:
            result = method_rolling(xs, ys, args, args.output_dir)

    summary = {"method": args.method, "value_col": args.value_col, "result": result}
    out = os.path.join(args.output_dir, "complex_summary.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"[OK] 分析汇总已保存: {out}")
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
