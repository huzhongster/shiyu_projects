# 04-项目管理

> 合规刚需，Tier1/Tier2 付费意愿强

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 19 | APQP项目Agent | P0 | 新项目开发五阶段 | `apqp_task` |
| 20 | 8D问题项目Agent | P0 | 质量问题8D闭环 | `eight_d` |
| 21 | 新车型导入项目Agent | P1 | 新车型/改款导入 | `model_launch` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
