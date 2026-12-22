# 01-基础平台

> 平台底座，全场景复用，已部署

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 1 | 产线分析Agent | P0 | 产线实时监控/停线诊断 | `line_telemetry` |
| 2 | 质量诊断Agent | P0 | 过程参数漂移/质量根因 | `quality_measurement` |
| 3 | 设备监控Agent | P0 | 预测性维护/设备健康 | `equipment_sensor` |
| 4 | 供应链Agent | P1 | 齐套检查/缺料预警 | `supply_material` |
| 5 | 决策验证Agent | P0 | AI决策自校验 | `decision_record` |
| 6 | 合规留痕Agent | P0 | IATF16949合规 | `compliance_event` |
| 7 | 数据洞察Agent | P0 | 自然语言查询 | `kpi_snapshot` |
| 8 | 报告生成Agent | P1 | 日报/周报/月报 | `report_metric` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
