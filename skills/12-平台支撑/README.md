# 12-平台支撑

> 覆盖 Tier2/3 下沉市场

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 54 | Token算力调度Agent | P0 | 算力弹性调度 | `token_usage` |
| 55 | 客户自助接入Agent | P0 | Tier2/3轻量化接入 | `tenant_onboarding` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
