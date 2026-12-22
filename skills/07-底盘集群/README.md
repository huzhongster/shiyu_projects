# 07-底盘集群

> 安全件合规刚需，Tier1 付费强

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 33 | CNC机加工过程Agent | P1 | 转向节/卡钳/控制臂机加 | `cnc_process` |
| 34 | 底盘安全件力矩Agent | P1 | 制动/转向紧固 | `chassis_torque` |
| 35 | 底盘泄漏测试Agent | P1 | 卡钳/助力器测试 | `leak_test` |
| 36 | 底盘动平衡Agent | P2 | 传动轴/轮毂动平衡 | `balancing_test` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
