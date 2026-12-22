# 06-电池集群

> 市场最大增量 + 安全刚需

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 27 | 电池涂布质量Agent | P0 | 极片涂布 | `battery_coating` |
| 28 | 极耳焊接Agent | P0 | 极耳/顶盖焊接 | `tab_weld` |
| 29 | 卷绕对齐Agent | P0 | 卷绕/叠片 | `winding_process` |
| 30 | 化成析锂预警Agent | P1 | 化成工序 | `formation_curve` |
| 31 | 分容一致性Agent | P1 | 分容配组 | `capacity_test` |
| 32 | 电池全链路追溯Agent | P1 | 电芯到PACK到整车 | `battery_trace` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
