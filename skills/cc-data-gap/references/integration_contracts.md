# 系统对接契约（10 路）

> 采集清单里的 83 项数据，落地时只可能来自 10 类系统。本文规定**每一路要交出
> 什么**，以及**验收标准**——即"接上了"的客观定义。
>
> 与 `references/collection_manifest.md` 配合看：那边说"缺哪项"，
> 这边说"从哪个系统、按什么字段、怎么算接通"。

## 0. 通用约定

| 项 | 约定 |
|---|---|
| 时序数据 | 写 InfluxDB 2.x，bucket `changcheng_line_ts`，时间精度 **ms** |
| 必带 tag | `deviceId`、`paramCode`、`dataType`（现有 3 个 tag，不要新增高基数 tag） |
| 必带 field | `paramValue`（数值）、`batchId`（幂等键，**不是生产批次**）、`arriveLagMs`、`shift` |
| 幂等 | 重复推送必须可去重；`batchId` 只做幂等键 |
| 时间 | 统一 UTC+8 入湖；跨班次（08:00 / 20:00）的事件必须在源头就切分或显式给 `shift` |
| 单位 | 必须给，不允许留空（当前 78 个点位 `unit` 全为 `null`，这是历史债） |
| 验收 | ①`availability_probe.py` 能探到行数 ②行数覆盖 ≥1 个完整班次 ③`manifest_lint.py` 通过 ④把清单项 `status` 改成 `present` |

## 1. 设备 PLC（OPC UA / Modbus TCP）

**优先级最高**。压力、温度、行程、振动全在这一路。

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #1 主电机电流/有功功率 | `I_rms`、`P_kW`、`cosφ` | 1 s |
| #3 液压油温度 | `T_oil` | 5 s |
| #4 液压油液位 | `L_oil` | 事件 / 1 min |
| #10 压射压力曲线 | `P(t)`，100 点/模次 | 每模次 100 Hz |
| #11 压射速度曲线 | `v(t)` 慢/快压射段 | 每模次高频 |
| #13 建压时间/建压失败次数 | `t_build`、`n_fail` | 每模次 |
| #16 振动 | 加速度 RMS、峭度、包络谱 | 10 kHz 采集 / 10 min 特征 |
| #17 冷却水温度 | `T_in`、`T_out` | 5 s |
| #19 压缩空气/真空度 | `P_air`、`P_vac` | 1 s |

**坑**：高频曲线（#10/#11）不要塞进 `equipment_ts` 的点位模型，
应当独立 measurement + 每模次一个 `batchId`，否则 208k 行的查询会直接爆。

## 2. SCADA

补齐"设备在不在跑"的语义层。

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #59 开机/停机时刻与时长 | `t_start`、`t_stop`、`Δt` | 事件 |
| #60 停机原因代码 | `downtime_code` | 事件 |
| #22 烧嘴燃烧状态/火焰信号 | `burner_on`、`flame_ok` | 1 s |

落到 **`equipment_status`** measurement。这一张表一旦有行：

* `cc-downtime` 的 `source` 从 `inferred` 切到 `mes`（**改一个参数，不改代码**）
* Availability 从"代理 71.1 %"变成实测
* `downtime.reason` 从 blocked 变成 ready

> 现在这张表**在时序库里根本不存在**（`measurement_absent`，不是"0 行"）。

## 3. MES

OEE 的分母全在这里。

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #57 工单/产品/材质/模具号 | `WO`、`Part`、`Alloy`、`Mold` | 每工单 |
| #58 计划/实际/合格/废品数 | `n_plan`、`n_act`、`n_good`、`n_scrap` | 班次 |
| #61 换模/换芯/调试时间 | `t_change`、`t_trial` | 事件 |
| #63 班次/班组/操作员 | `shift`、`team`、`operator` | 班次 |
| #64 理论节拍 | `takt_time_s` | 产品主数据 |

**验收专项**：MES 交出的 `n_good` 必须能和 `PW_T_CYC` 的模次数对得上
（差值 >5 % 说明要么模次漏采、要么良品定义不同，两者都必须解释清楚）。

`takt_time_s` 目前是 `null`，是 Performance 阻塞的**唯一**原因。它属于
**产品主数据**，不能从实测中位数反推——反推出来的"性能率"恒等于 100 %，
没有信息量。

## 4. QMS / LIMS（质量）

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #54 不良分类 | `defect_code` | 每件 |
| #47 铸件单重 | `weight` | 每件 |
| #48 关键尺寸 | `dim_*`、`nominal`、`tol` | 每件 |
| #49 X-ray 缺陷等级 | `xray_grade`、`pore_size` | 每件 |
| #51 气密性泄漏率 | `leak_rate`、`P_test` | 每件 |
| #52 AI 视觉缺陷 | `defect_type`、`conf` | 每件 |
| #27 光谱成分 | `Si`、`Fe`、`Cu`、`Mg`… | 每炉次 |

**验收专项**：不良数据必须带**判废依据**（超哪个限、依据哪张图纸）。
没有 LSL/USL 的检测数据只能做 SPC 计数，做不了 Cpk。

> 当前规范限 20 条里 `source` 字段全部是 `null`——没有一条声明是工程给定值。
> 补齐方式见 `quality_control/spec_bootstrap.py`。

## 5. EAM / CMMS（维保）

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #66 点检结果 | `check_item`、`result` | 日/周/月 |
| #67 PM 计划/实际 | `plan`、`actual` | 事件 |
| #68 故障代码/原因/动作/工时 | `fault_code`、`cause`、`action`、`man_hours` | 事件 |
| #69 停机时长/影响产量 | `Δt_down`、`lost_output` | 事件 |
| #70/#71 备件与批号 | `part_name`、`qty`、`lot`、`vendor` | 事件 |
| #72 润滑 | `lube_point`、`oil`、`qty` | 事件 |

落到 **`equipment_alarm`** measurement（目前 `measurement_absent`）。
#68 一接通，`downtime.mtbf` / `downtime.mttr` / `maintenance.pm_compliance`
三项同时解锁——**这是投入产出比最高的一路**。

## 6. ERP

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #57 工单主数据（与 MES 对齐） | `WO`、`Part`、`Qty`、`DueDate` | 每工单 |
| #75 产量与产值 | `output`、`value` | 日 |

**只做对账用途**：ERP 的数字用来校验 MES，不直接进 OEE。
两者不一致时以 MES 为准，但必须在报告里写明差异。

## 7. 在线检测设备（X-ray / 视觉 / 气密）

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #49 X-ray | `xray_grade`、`pore_size`、`image_id` | 每件 |
| #51 气密性 | `leak_rate`、`P_test`、`result` | 每件 |
| #52 视觉 | `defect_type`、`bbox`、`conf` | 每件 |

**验收专项**：必须带 `casting_id`（铸件唯一 ID，清单 #80）。
没有单件 ID，检测数据只能统计、不能追溯到具体模次与工艺参数。

## 8. 能源管理系统

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #73 用电量（分项） | `kWh_total`、`kWh_shot`、`kWh_aux` | 1 min |
| #74 天然气/水/压缩空气 | `Q_gas`、`Q_water`、`Q_air` | 1 min |

`energy.per_unit`（单位产品能耗）目前 blocked。补上后它只需要
`kWh_shot ÷ n_good` 一步计算。

## 9. 环境与安全

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #76 车间温湿度 | `T_amb`、`RH` | 1 min |
| #77 粉尘/烟气 | `PM2.5`、`PM10`、`VOC` | 1 min |
| #78 安全（光栅/急停） | `estop`、`light_curtain` | 事件 |

`safety.estop` 现在 blocked。这类数据**只做统计与合规**，不参与 OEE。

## 10. 手工与移动端

| 要交出的清单项 | 字段 | 频率 |
|---|---|---|
| #34 模具维修记录 | `repair_type`、`date` | 事件 |
| #35 脱模剂喷涂 | `n_spray`、`t_spray`、`qty` | 每模次/班次 |
| #36/#37 涂料与模具寿命 | `coating`、`n_shots` | 事件 |
| #66 点检（现场补录） | 同 #66 | 日 |

**验收专项**：手工录入必须带 `operator` + `timestamp` + `source=manual`，
否则无法与自动采集区分，做不了数据可信度分级。

---

## 附：接通后的效果一览

| 接通哪一路 | 立刻解锁的 KPI | 清单项 |
|---|---|---|
| SCADA → `equipment_status` | `oee.availability`（实测）、`downtime.total`（实测）、`downtime.reason`、`downtime.mtbf` | #59 #60 |
| MES → 计划/实际/合格/废品 | `oee.performance`、`oee.quality`、`quality.fpy`、`quality.ppm` | #58 |
| MES → `takt_time_s` | `oee.performance` | #64 |
| QMS → 不良分类 | `oee.quality`、`quality.fpy` | #54 |
| EAM → `equipment_alarm` | `downtime.mtbf`、`downtime.mttr`、`maintenance.pm_compliance` | #68 |
| PLC → 模次计数器 | `oee.performance`、`maintenance.part_life` | #14 |

**排序建议**：SCADA 第 59 项 → MES 第 58 项 + `takt_time_s` → QMS 第 54 项。
这三步走完，OEE 整值才第一次**被允许**输出（由
`cc_kpi.integer_allowed()` 自动判定，不需要人工放行）。
