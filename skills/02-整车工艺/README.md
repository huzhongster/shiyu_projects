# 02-整车工艺

> 整车厂标杆价值，工艺级护城河

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 9 | 焊接质量全链路Agent | P0 | 焊装车间 | `weld_spot` |
| 10 | 扭矩装配质量Agent | P0 | 总装车间 | `torque_curve` |
| 11 | 涂装工艺质量Agent | P1 | 涂装车间 | `coating_process` |
| 12 | 冲压与模具Agent | P1 | 冲压车间 | `stamping_process` |
| 13 | 厂内物流Agent | P2 | 厂内物流 | `agv_logistics` |
| 14 | 售后质量与召回Agent | P2 | 售后/召回 | `aftersales_dtc` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
