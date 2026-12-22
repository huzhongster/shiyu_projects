# 03-运营管理

> 管理层日常高频使用，粘性最强

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 15 | 会议体系Agent | P0 | 晨会/周会/经营会 | `meeting_action` |
| 16 | OEE管理Agent | P0 | OEE指标管理 | `oee_daily` |
| 17 | 精益改善Kaizen Agent | P1 | 改善提案/精益项目 | `kaizen_project` |
| 18 | 人员人效管理Agent | P1 | 人效分析/AI原生组织 | `workforce_eff` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
