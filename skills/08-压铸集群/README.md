# 08-压铸集群

> 工艺 Know-how 变现最强

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 37 | 压铸参数Agent | P1 | 一体化压铸 | `die_casting` |
| 38 | 压铸模具寿命Agent | P1 | 模具管理 | `die_temperature` |
| 39 | X-Ray智能判读Agent | P1 | 铸件无损检测 | `xray_inspection` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
