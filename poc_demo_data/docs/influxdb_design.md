# InfluxDB 时序库设计（bucket: poc_ts）

## measurement 一览

| measurement | 内容 | 默认规模 |
|---|---|---|
| `mes_tool_metric` | 拧紧轴 / 焊枪 / 喷涂机器人运行参数 | ~119.5 万点 |
| `mes_env_metric` | 车间温湿度 | ~7.3 万点 |
| `tightening_result` | 每次拧紧的最终扭矩/角度（SPC/CPK 取数源） | ~23.0 万点 |

采样间隔默认 300s（`generate_data.py` 中 `CFG['ts_interval_sec']`，演示高频采集可改为 60）。
时间窗：2026-08-13 ~ 2026-11-12（近 3 个月）。生产时段：06:00–14:00 / 14:30–22:30（两班），周日停产（仅环境数据）。

## mes_tool_metric

| 类型 | 名称 | 取值 |
|---|---|---|
| tag | line | 总装-车门线 / 焊装-车身线 / 涂装-面漆线 |
| tag | station | LH-MOUNT-01、LH-SUB-02 … P-PAIN-01 |
| tag | equipment | TQ-011…TQ-026 / WD-011…014 / PT-011…014 |
| tag | param_code | P-SPD / P-CUR / P-TMP / P-CURW / P-FORC / P-CYC / P-FLOW / P-HV … |
| tag | param_name | 主轴转速 / 电机电流 / 轴端温度 / 焊接电流 / 电极压力 … |
| field | value (float) | 实时值 |
| field | status (int) | 0=正常 1=报警 |
| field | alarm_code (string, 可选) | 报警时代码，如 A-TMP-H |

参数与量程：
- 拧紧轴：主轴转速 ~325 rpm、电机电流 ~3.4 A、轴端温度 ~38 ℃（TQ-026 全窗口缓升至 47 ℃，越过 45 ℃ 阈值后 status=1）
- 焊枪：焊接电流 ~9.5 kA、电极压力 ~3.2 kN、焊接周波 ~12 cyc
- 喷涂机器人：烘箱温度 ~145 ℃、湿度 ~55 %RH、涂料流量 ~380 mL/min、静电电压 ~85 kV

## mes_env_metric

| tag | equipment | ENV-01 / ENV-02 |
| tag | param_code | P-TMT（环境温度 ~22℃）/ P-HMT（环境湿度 ~50%RH） |

## tightening_result

| 类型 | 名称 | 取值 |
|---|---|---|
| tag | line / station / point_id / tool_id / shift | 与 MySQL `mes_tightening_result` 一致 |
| field | final_torque / final_angle / peak_torque (float) | 拧紧结果 |
| field | ok (int) | 1=OK 0=NOK |
| field | vin (string) | 高基数，故意放 field 避免 tag 基数膨胀 |

## 查询示例（Flux）

```flux
// LH-09 锁体点最终扭矩序列（SPC I-MR 控制图数据源）
from(bucket: "poc_ts")
  |> range(start: 2026-08-13T00:00:00+08:00, stop: 2026-11-13T00:00:00+08:00)
  |> filter(fn: (r) => r._measurement == "tightening_result" and r.point_id == "LH-09")
  |> filter(fn: (r) => r._field == "final_torque")

// TQ-026 轴端温度趋势（预测维护预警演示）
from(bucket: "poc_ts")
  |> range(start: -90d)
  |> filter(fn: (r) => r._measurement == "mes_tool_metric" and r.equipment == "TQ-026" and r.param_code == "P-TMP")
  |> aggregateWindow(every: 1h, fn: mean)
```
