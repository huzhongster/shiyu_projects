---
name: jac-tightening-spc
description: 江淮涂装车间 Atlas Copco 拧紧机（ToolsNet，SQL Server schema ACDC）的扭矩/角度实时曲线与 SPC 能力分析。当问题涉及某把枪的终拧扭矩 FinalTorque、终拧角度 FinalAngle、拧入角度 RundownAngle 是否稳定，Mk 值/角度是否漂出 Program 规格限，Cpk/Ppk 够不够，控制图有没有超 3σ 或连续 7 点单侧，采样是否被行数上限截断，或要按时间区间给出实时曲线与统计结论时使用。规格限只认 Program 限值与 conf/tightening_limits.json 四级回落，禁止用 ±3σ 反推，时间锚点必须是 MAX(ResultDateTime)。
license: internal-poc
compatibility: 只读。需要 ToolsNet（Atlas Copco SQL Server，schema ACDC）+ conf/tightening_limits.json。与涂装参数库 mes_paint_param_result 是两个系统，不可互查。
allowed-tools: toolsnet_sql run_skill
metadata:
  domain: jac-zunjie-s800
  data-source: toolsnet-acdc
  granularity: 单枪 × 单指标 × 时间窗
  owner: 涂装质量
---

# jac-tightening-spc · 拧紧扭矩/角度曲线与能力分析

## 这个技能回答什么

| 用户问法 | 用哪个子命令 |
|---|---|
| 有哪些枪？能选哪些指标/粒度？数据到什么时候？ | `filters` |
| 近 24 小时 / 某段区间的扭矩、角度实时曲线 | `series` |
| 这把枪的 Cpk / Pp / 超差率够不够 | `capability` |
| 控制图长什么样、有没有失控点 | `chart` |
| 全车间哪把枪最差 / 横向排名 | `stats` |
| 具体是哪几条结果不合格，原始明细给我 | `detail` |

## 数据源与四表联查（**唯一正确路径**）

```sql
FROM ACDC.Result r
JOIN ACDC.ResultTightening rt ON rt.ResultID = r.ID
JOIN ACDC.ResultToTool     rtt ON rtt.ResultID = r.ID
JOIN ACDC.Tool             tl  ON tl.ID = rtt.ToolID
LEFT JOIN ACDC.ResultStatusType st ON st.ID = r.ResultStatusTypeID
```

`ACDC.Result` **没有** `ToolID` 列，`ACDC.Tool` **没有** `ToolSerialNumber` 列。
必须经 `ResultToTool` 桥接，再取 `Tool.SerialNumber`。写错这两处会得到
「Invalid column name」，然后模型开始瞎猜列名——这是本域最高频的翻车点。

## 三条硬口径

1. **时间锚点 = `MAX(ResultDateTime)`，不是 `GETDATE()`。**
   生产表单的 `ResultDateTime` 已经排到 2026-12，用本机时间算「近 24 小时」
   会返回空集并让人误判成「设备停机」。本技能内部已代为处理（`resolve_range`）。
2. **合格判定只认 `ResultStatusType.LanguageConstant`（'OK' / 'NOK' / 'NIO'…），
   不认数字 ID。** 该表是随机分布的全状态集合，ID 与业务语义在不同安装间不稳定。
3. **规格限来自四级回落，绝不 ±3σ 反推。**
   Program 限值 → 指标级配置（`conf/tightening_limits.json`）→ 设备额定
   （`Tool.MaxTorque`）→ 无。返回里带 `limits.source`，报结论时必须带出处。

## 参数与默认值

- `--serial` 枪序列号（`ACDC.Tool.SerialNumber`）。缺省取筛选项里的第一把——
  **等于没说清楚是哪把枪**，结论里要写明实际用了哪把。
- `--metric` `torque`（终拧扭矩 Nm）/ `angle`（终拧角度 °）/
  `rundown`（拧入角度 °）/ `all`（三项一次取回）。
- `--hours`、或 `--start` / `--end`（`YYYY-MM-DD` 或 ISO8601）。
- `--bucket` `raw` / `1m` / `5m` / `15m` / `1h`，仅对 `series` 有效；
  能力与判异一律强制 `raw`（抽稀后的点不能算移动极差）。
- `--status` `all`（默认）/ `ok` / `nok`。**别随便改成 `ok`**：本库状态是随机
  分配的，按 OK 过滤会让九成样本消失，Cpk 直接失真。

## 截断（务必转述给用户）

原始记录超过 `conf/tightening_limits.json` 的 `series.maxRawRows`（默认 20000）
时，返回里 `truncated: true`，并且 `cpk` / `chart` 的结论标 `provisional: true`。
**截断后的样本不能代表整个时间窗**，回答里必须写「样本被截断，请收窄时间区间」，
不能直接给合格率或 Cpk 定论。

## 不做什么

- `GET /tightening/rootcause` 的供应商 BOM 穿透仍为 501；但 `POST /rootcause/analyze` + `GET /rootcause/analysis` 已提供异步根因分析缓存（`rootcause` 子命令只读查看 `status/result_json`），不要笼统说“根因不可用”；
- 不查 `ACDC.Graph` 曲线二进制（几百 KB 一行，工具白名单也不开）；
- 不与涂装参数点（56 点）或供应商六维画像混算。

## 调用示例

```bash
python skills/jac-tightening-spc/scripts/main.py check --json
python skills/jac-tightening-spc/scripts/main.py filters --json
python skills/jac-tightening-spc/scripts/main.py series --serial C6460834 --metric all --hours 24 --json
python skills/jac-tightening-spc/scripts/main.py capability --serial C6460834 --metric torque --start 2025-12-01 --end 2026-02-01 --json
python skills/jac-tightening-spc/scripts/main.py chart --serial C6460834 --metric angle --hours 72 --json
python skills/jac-tightening-spc/scripts/main.py stats --metric torque --hours 24 --json
```

## 近期扩展：快照读取策略与归档运维查询

- **读取策略**：`services.tightening` 默认按 `conf/tightening_read_policy.json` 的 `snapshotMode=auto` 优先读本地快照、缺失回退 ToolsNet 源库；返回可能来自快照，需在结论中说明 `dataSource`/快照可能滞后，不能假设每次都是实时源库曲线。
- **告警/根因缓存**：`alerts`、`rootcause`、`correlations`、`warnings` 读取归档库 `jac_paint_agent`（`jac_tightening_anomaly`、`jac_tightening_rootcause_analysis`、`jac_tightening_correlation`、`jac_tightening_warning_ticket`），不是 ToolsNet ACDC 表。
- **只读边界**：不触发异常扫描、不重排/重算根因、不发送通知、不写工单；写动作由页面/受权限 API 执行。
- **根因接口区分**：供应商 BOM 穿透 `GET /tightening/rootcause` 仍为 501；异步根因分析缓存已交付（`ready` 读取 `result_json`，`pending/running/failed` 说明状态与重试信息）。
