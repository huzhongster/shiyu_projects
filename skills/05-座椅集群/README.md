# 05-座椅集群

> 创始人 20 年根据地，焊接 Agent 复用

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 22 | 座椅骨架焊接Agent | P0 | 骨架焊接 | `seat_weld` |
| 23 | 座椅发泡工艺Agent | P0 | 发泡成型 | `seat_foam` |
| 24 | 座椅缝纫质量Agent | P1 | 面套缝纫 | `seat_sewing` |
| 25 | 座椅异响诊断Agent | P1 | 总装/检测 | `seat_noise` |
| 26 | 座椅舒适性数据Agent | P2 | 客诉归因 | `seat_comfort` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
