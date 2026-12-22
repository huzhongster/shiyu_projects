# 11-长尾集群

> 成熟后自然覆盖

| 序号 | Agent | 优先级 | 场景 | 数据表 |
|---|---|---|---|---|
| 48 | 车灯注塑参数Agent | P3 | 透镜注塑 | `lamp_injection` |
| 49 | 车灯光学检测Agent | P3 | 光学检测 | `lamp_optical` |
| 50 | 密封泄漏Agent | P3 | 车灯/热管理密封 | `seal_leak` |
| 51 | 换热器钎焊Agent | P3 | 热管理钎焊 | `brazing_process` |
| 52 | 线束压接力监控Agent | P3 | 端子压接 | `crimp_process` |
| 53 | 端子焊接Agent | P3 | 端子焊接 | `terminal_weld` |

## 快速开始

```bash
cd <agent>/
python scripts/gen_sample.py
python scripts/run.py --table <table> --out out/
```
