# 09-座舱集群

> 电子制造逻辑，进入 3C 跳板

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 40 | SMT贴片质量Agent | P2 | PCBA制造 | `smt_process` |
| 41 | 屏幕贴合Agent | P2 | 屏幕贴合 | `screen_bonding` |
| 42 | 软件版本管理Agent | P2 | 固件刷写 | `firmware_flash` |
| 43 | 座舱测试数据Agent | P2 | 功能测试 | `cockpit_test` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
