---
name: analysis
description: >
  Analysis skill set: production takt time, vision quality, anomaly detection,
  equipment health and productivity analysis. Includes scripts to run common
  analyses using CSV input or direct DB queries.
license: MIT
---

# Analysis Skills

This skill exposes a set of focused production analysis scripts that run
against PLC production data and export JSON reports to `/log/output/`.

Each script is designed for a specific analysis intent and should be invoked
individually based on the business question.

## Available analysis scripts

- `analysis_takt_time.py`
  - Purpose: production takt time and cycle duration analysis.
  - Use when you need station-level cycle performance, average duration,
    minimum/maximum duration, and standard deviation metrics.
  - Output: `log/output/analysis_takt_time.json`

- `analysis_vision_quality.py`
  - Purpose: vision inspection quality analysis.
  - Use when you want NG rate, abnormal offset counts, and quality metrics for
    visual inspection stations.
  - Output: `log/output/analysis_vision_quality.json`

- `analysis_anomaly_detection.py`
  - Purpose: detect offset anomalies in vision/photo stations.
  - Use when you need to identify abnormal offset values and potential
    inspection anomalies across stations.
  - Output: `log/output/analysis_anomaly_detection.json`

## 调用方式

Run the specific script for the analysis you need:

```bash
python3 skills/analysis/scripts/analysis_takt_time.py
python3 skills/analysis/scripts/analysis_vision_quality.py
python3 skills/analysis/scripts/analysis_anomaly_detection.py
```

## 运行前准备

- Ensure `db_config.py` exists in `/skills/analysis/scripts/`.
- The scripts connect to MySQL using the configuration in `db_config.py`.
- Output files are written to `/log/output/`.

## 拓展说明

- The current skill port includes the three scripts above.
- If you need scan trace, productivity, or equipment health analysis, use the
  corresponding top-level scripts under `/root/projects/shiyu_project/analysis/`
  or port them into `/skills/analysis/scripts/`.
