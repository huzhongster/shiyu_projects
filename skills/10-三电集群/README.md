# 10-三电集群

> 跟随新能源扩张

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 44 | 电机绕线质量Agent | P2 | 定子绕线 | `motor_winding` |
| 45 | 功率模块焊接Agent | P2 | IGBT/功率模块 | `power_module_weld` |
| 46 | 三电EOL测试归因Agent | P2 | 电机/电控EOL | `eol_test` |
| 47 | 三电一致性Agent | P3 | 电芯/模组/系统 | `epowertrain_consistency` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
