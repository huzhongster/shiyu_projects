# 长城压铸点位总表（离线数据字典）

> **本文件由脚本生成，请勿手工编辑。**  
> 生成脚本：`skills/cc-point-catalog/scripts/catalog_stats.py --emit-doc`  
> 真相源：`dict/{device_dictionary,point_dictionary,ts_mapping}.json`  
> 源指纹：`device_dictionary` = `e3a4f5d88f80e9c5…`，`point_dictionary` = `0605153f08390628…`，`ts_mapping` = `0b04c0c3d921726c…`

本表完全离线生成，用于现场核对点位、判断可用性、确认缺失口径。
与数据库实际内容的对照请用 `cc-data-quality` 技能。

## 1. 概览

| 项目 | 值 |
|---|---|
| 产线 | CC-DIECAST / 长城汽车压铸车间（压铸车间） |
| 时区 | Asia/Shanghai |
| 设备数 | 4 |
| 点位数 | 78 |
| CSV 数据行数 | 212847 |
| 其中无效（已拒收） | 4320 |
| 实际入库点数 | 208527 |
| 数据时间范围（北京） | 2026-08-01 00:00:01 → 2026-08-01 23:59:58 |
| measurement / tags | equipment_ts / deviceId, paramCode, dataType |
| fields | paramValue, batchId, arriveLagMs, shift |
| 拒收表 | equipment_ts_reject |
| 可统计点位 | 22 |
| 需跳过点位 | 56 |
| 单位未确认 | 78 / 78（其中 64 个有候选、14 个连候选都没有） |
| 规范限缺失 | 78 / 78 |
| 含义未确认 | 78 / 78 |
| dict 完整性 | 缺失文件：无 |

## 2. 设备一览

| 工位 | deviceId | 设备名 | 类型 | 厂商 | 点位数 | 可统计 | 需跳过 | CSV行数 | 行数占比 |
|---|---|---|---|---|---|---|---|---|---|
| CC-CNC-01 | SP-YZ-JQ0648 | 加工中心 | 加工中心(CNC) | — | 12 | 8 | 4 | 59064 | 27.7% |
| CC-DC-01 | SP-YZ-JQ0443 | 11#布勒压铸机 | 压铸机 | Bühler | 59 | 13 | 46 | 143602 | 67.5% |
| CC-TIGHT-01 | SP-YZ-JQ0796 | 拧紧机 | 拧紧机 | — | 3 | 1 | 2 | 4421 | 2.1% |
| CC-WASH-01 | SP-YZ-JQ0774 | 清洗机 | 清洗机 | — | 4 | 0 | 4 | 5760 | 2.7% |

## 3. 采样模式与语义分布

**valueMode**

| valueMode | 点位数 | 占比 |
|---|---|---|
| constant_measurement | 53 | 67.9% |
| periodic_60s | 11 | 14.1% |
| event_driven | 8 | 10.3% |
| all_invalid | 3 | 3.8% |
| periodic_59s | 2 | 2.6% |
| periodic_3s | 1 | 1.3% |

**dataType / semantics**

| dataType | 点位数 | 占比 |
|---|---|---|
| ANALOG | 76 | 97.4% |
| SWITCH | 2 | 2.6% |

| semantics | 点位数 | 占比 |
|---|---|---|
| instant | 73 | 93.6% |
| state | 2 | 2.6% |
| setpoint | 2 | 2.6% |
| cumulative | 1 | 1.3% |

`constant_measurement` 与 `all_invalid` 的点位**不得**进入波动类分析；
跑异常检测必须输出「⏭️ 跳过」，不能输出「0 个异常」。

## 4. 口径缺失清单（必须保持缺失，不得编造）

- **单位未确认**：78 个点位，其中 64 个有推断候选、14 个连候选都没有；
  - 连候选都没有的：`['FK_SW_DFIX', 'FK_SW_DMOB', 'PW_P_VACC1', 'PW_P_VACC2', 'RE_P_LIMVP', 'VI2_P_VAC_MIN', 'VI_P_ATM', 'VI_S_VAC_BEGIN', 'VI_S_VAC_BEGIN1', 'VI_S_VAC_BEGIN2', 'VI_S_VAC_END', 'VI_S_VAC_END1', 'VI_S_VAC_END2', 'VI_V_EVAC']`
- **规范限缺失**：78 个点位（lsl/usl/target 全为 null） ⇒ 「超标/合格」判定与 Cpk **一律不可做**；
- **含义未确认**：78 个点位 ⇒ 引用含义须注明「按属性名推测」。

## 5. 全量点位总表

### 5.x `SP-YZ-JQ0648` — 加工中心（12 点）

| paramCode | 属性名(推测) | 族 | dataType | valueMode | 单位(候选) | 样本数 | 去重 | min / mean / max | 可用性 |
|---|---|---|---|---|---|---|---|---|---|
| A_AXIS_LOAD | A轴负载百分比 | AXIS_LOAD | ANALOG | event_driven | % | 5014 | 8 | 0 / 0.8837 / 7 | OK |
| B_AXIS_LOAD | B轴负载百分比 | AXIS_LOAD | ANALOG | constant_measurement | % | 1437 | 1 | 0 / 0 / 0 | SKIP(constant) |
| C_AXIS_LOAD | C轴负载百分比 | AXIS_LOAD | ANALOG | constant_measurement | % | 1437 | 1 | 0 / 0 / 0 | SKIP(constant) |
| FEED_OVERRIDE | 进给倍率 | OVERRIDE | ANALOG | periodic_60s | % | 1438 | 2 | 0 / 99.93 / 100 | OK |
| FEED_RATE | 当前进给速度 | FEED | ANALOG | event_driven | m/s | 11493 | 4644 | 0 / 204.1 / 1916 | OK |
| SPINDLE_OVERRIDE | 主轴倍率 | OVERRIDE | ANALOG | periodic_60s | % | 1438 | 2 | 0 / 99.93 / 100 | OK |
| SPINDLE_SPEED | 主轴实际转数 | SPINDLE | ANALOG | constant_measurement | rpm | 1437 | 1 | 0 / 0 / 0 | SKIP(constant) |
| S_AXIS_LOAD | S轴负载百分比 | AXIS_LOAD | ANALOG | event_driven | % | 10502 | 66 | 0 / 7.026 / 65 | OK |
| W_AXIS_LOAD | W轴负载百分比 | AXIS_LOAD | ANALOG | constant_measurement | % | 1437 | 1 | 0 / 0 / 0 | SKIP(constant) |
| X_AXIS_LOAD | X轴负载百分比 | AXIS_LOAD | ANALOG | event_driven | % | 6808 | 25 | 0 / 2.116 / 24 | OK |
| Y_AXIS_LOAD | Y轴负载百分比 | AXIS_LOAD | ANALOG | event_driven | % | 6311 | 26 | 0 / 1.37 / 26 | OK |
| Z_AXIS_LOAD | Z轴负载百分比 | AXIS_LOAD | ANALOG | event_driven | % | 10312 | 18 | 0 / 8.118 / 17 | OK |

### 5.x `SP-YZ-JQ0443` — 11#布勒压铸机（59 点）

| paramCode | 属性名(推测) | 族 | dataType | valueMode | 单位(候选) | 样本数 | 去重 | min / mean / max | 可用性 |
|---|---|---|---|---|---|---|---|---|---|
| AT_P_NACC_A1 | 蓄能器压力 | AT | ANALOG | event_driven | bar | 26253 | 2018 | 140.1 / 167.4 / 202.6 | OK |
| AT_P_NMUL_A | 增压器压力 | AT | ANALOG | periodic_3s | bar | 28697 | 20000 | 132.1 / 148 / 185.7 | OK |
| E_V_I3 | 压铸速度第3点速度 3vl | E | ANALOG | constant_measurement | m/s | 1440 | 1 | 0.5 / 0.5 / 0.5 | SKIP(constant) |
| FK_SW_DFIX | 定模选择冷却 | FK | SWITCH | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| FK_SW_DMOB | 动模选择冷却 | FK | SWITCH | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| PW_F_LCTR | 锁模力 | PW | ANALOG | periodic_60s | kN | 1599 | 373 | 0 / 2.2e+07 / 22097694 | OK |
| PW_L_B | 料饼厚度 | PW | ANALOG | periodic_59s | mm | 1962 | 79 | 28 / 40.8 / 55.75 | OK |
| PW_P_IMMAX | 增压阶段最大金属压力 | PW | ANALOG | periodic_60s | bar | 1564 | 25 | 337 / 711 / 729 | OK |
| PW_P_IMR0 | tR0结束时的金属压力 | PW | ANALOG | periodic_60s | bar | 1589 | 36 | 198.5 / 685.6 / 701.8 | OK |
| PW_P_VACC1 | 真空1压力 | PW | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| PW_P_VACC2 | 真空2压力 | PW | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| PW_S_PRE | 压缩行程 | PW | ANALOG | periodic_60s | mm | 1494 | 12 | 48 / 74 / 75 | OK |
| PW_TMP_M | 熔炉金属温度 | PW | ANALOG | constant_measurement | °C | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| PW_T_CYC | 循环时间 | PW | ANALOG | periodic_60s | s | 1597 | 375 | 0 / 115.6 / 6610 | OK |
| PW_T_SUM | 总建压时间 | PW | ANALOG | periodic_60s | s | 1591 | 148 | 0.0738 / 0.08298 / 0.107 | OK |
| PW_V_CF | 压射冲头速度 | PW | ANALOG | periodic_60s | m/s | 1597 | 366 | 2.437 / 4.43 / 4.766 | OK |
| PW_V_MA_I | 金属过内浇口速度 | PW | ANALOG | periodic_59s | m/s | 1875 | 367 | 0 / 18.72 / 25.3 | OK |
| RE_P_IMI1 | 最终压力曲线 1PIM | RE | ANALOG | constant_measurement | bar | 1440 | 1 | 250 / 250 / 250 | SKIP(constant) |
| RE_P_IMI2 | 最终压力曲线 2PIM | RE | ANALOG | constant_measurement | bar | 1440 | 1 | 350 / 350 / 350 | SKIP(constant) |
| RE_P_IMI3 | 最终压力曲线 3PIM | RE | ANALOG | constant_measurement | bar | 1440 | 1 | 700 / 700 / 700 | SKIP(constant) |
| RE_P_LIMVP | 转换条件 p Lim v>p | RE | ANALOG | constant_measurement | — | 1440 | 1 | 230 / 230 / 230 | SKIP(constant) |
| RE_S_I1 | 压铸速度第1点位置 1sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 110 / 110 / 110 | SKIP(constant) |
| RE_S_I19 | 压铸速度第19点位置 19sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_S_I2 | 压铸速度第3点位置 3sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 350 / 350 / 350 | SKIP(constant) |
| RE_S_I3 | 压铸速度第3点位置 3sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 570 / 570 / 570 | SKIP(constant) |
| RE_S_I4 | 压铸速度第4点位置 4sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 630 / 630 / 630 | SKIP(constant) |
| RE_S_I5 | 压铸速度第5点位置 5sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 650 / 650 / 650 | SKIP(constant) |
| RE_S_I6 | 压铸速度第6点位置 6sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 800 / 800 / 800 | SKIP(constant) |
| RE_S_I7 | 压铸速度第7点位置 7sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_S_I8 | 压铸速度第8点位置 8sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_S_I9 | 压铸速度第9点位置 9sl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_S_IBR | 压铸速度第br点位置 brsl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 840 / 840 / 840 | SKIP(constant) |
| RE_S_I_A | 压射冲头位置 | RE | ANALOG | event_driven | mm | 6019 | 1135 | 0 / 591.1 / 928.2 | OK |
| RE_S_LIMVP | 行程转换条件 s Lim v>p | RE | ANALOG | constant_measurement | mm | 1440 | 1 | 820 / 820 / 820 | SKIP(constant) |
| RE_S_TRVP_I | 速度压力控制切换 s Tr v>p | RE | ANALOG | periodic_60s | bar | 1525 | 2 | 820.2 / 820.4 / 820.5 | OK |
| RE_TR_VP_I | 速度压力控制切换 Tr v>p | RE | ANALOG | constant_measurement | bar | 1440 | 1 | 1 / 1 / 1 | SKIP(constant) |
| RE_T_I1 | 最终压力曲线 1tl | RE | ANALOG | constant_measurement | bar | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_T_I2 | 最终压力曲线 2tl | RE | ANALOG | constant_measurement | bar | 1440 | 1 | 0.01 / 0.01 / 0.01 | SKIP(constant) |
| RE_T_I3 | 最终压力曲线 3tl | RE | ANALOG | constant_measurement | bar | 1440 | 1 | 0.02 / 0.02 / 0.02 | SKIP(constant) |
| RE_V_I1 | 压铸速度第1点速度 1vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0.1 / 0.1 / 0.1 | SKIP(constant) |
| RE_V_I2 | 压铸速度第2点速度 2vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0.3 / 0.3 / 0.3 | SKIP(constant) |
| RE_V_I4 | 压铸速度第4点速度 4vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 2.2 / 2.2 / 2.2 | SKIP(constant) |
| RE_V_I5 | 压铸速度第5点速度 5vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 5 / 5 / 5 | SKIP(constant) |
| RE_V_I6 | 压铸速度第6点速度 6vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 5.2 / 5.2 / 5.2 | SKIP(constant) |
| RE_V_I7 | 压铸速度第7点速度 7vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_V_I8 | 压铸速度第8点速度 8vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_V_I9 | 压铸速度第9点速度 9vl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| RE_V_IBR | 压铸速度第br点速度 brvl | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 2 / 2 / 2 | SKIP(constant) |
| RE_V_LIMVP_V | 速度转换条件 v Lim v>p | RE | ANALOG | constant_measurement | m/s | 1440 | 1 | 19.98 / 19.98 / 19.98 | SKIP(constant) |
| VACU2_V_VAC_I | VACU2抽出容积 | VACU2 | ANALOG | all_invalid | L | 1440 | 1 | -10000000 / -10000000 / -10000000 | SKIP(all_invalid) |
| VI2_P_VAC_MIN | 真空D2-最小真空压力 | VI2 | ANALOG | all_invalid | — | 1440 | 1 | -10000000 / -10000000 / -10000000 | SKIP(all_invalid) |
| VI_P_ATM | 真空罐值 p Atm a | VI | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VI_S_VAC_BEGIN | 真空 D1 起动位置 | VI | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VI_S_VAC_BEGIN1 | 真空1 起动位置 | VI | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VI_S_VAC_BEGIN2 | 真空 D2 起动位置 | VI | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VI_S_VAC_END | 真空 D2 停止位置 | VI | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VI_S_VAC_END1 | 真空1 停止位置 | VI | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VI_S_VAC_END2 | 真空 D1 停止位置 | VI | ANALOG | constant_measurement | — | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VI_V_EVAC | 真空值 V evac | VI | ANALOG | all_invalid | — | 1440 | 1 | -10000000 / -10000000 / -10000000 | SKIP(all_invalid) |

### 5.x `SP-YZ-JQ0796` — 拧紧机（3 点）

| paramCode | 属性名(推测) | 族 | dataType | valueMode | 单位(候选) | 样本数 | 去重 | min / mean / max | 可用性 |
|---|---|---|---|---|---|---|---|---|---|
| D0000092 | 位移 | MES_D | ANALOG | periodic_60s | mm | 1541 | 2 | -2499 / -2499 / -2498 | OK |
| D0000108 | 力（Z轴度） | MES_D | ANALOG | constant_measurement | kN | 1440 | 1 | 2000 / 2000 / 2000 | SKIP(constant) |
| D0004144 | 数量 | MES_D | ANALOG | constant_measurement | 件 | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |

### 5.x `SP-YZ-JQ0774` — 清洗机（4 点）

| paramCode | 属性名(推测) | 族 | dataType | valueMode | 单位(候选) | 样本数 | 去重 | min / mean / max | 可用性 |
|---|---|---|---|---|---|---|---|---|---|
| VB300 | 吹气时间 | CLEANER_V | ANALOG | constant_measurement | s | 1440 | 1 | 30 / 30 / 30 | SKIP(constant) |
| VB400 | 循环时间 | CLEANER_V | ANALOG | constant_measurement | s | 1440 | 1 | 90 / 90 / 90 | SKIP(constant) |
| VW600 | 吹气时间实时 | CLEANER_V | ANALOG | constant_measurement | s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |
| VW700 | 循环时间实时 | CLEANER_V | ANALOG | constant_measurement | s | 1440 | 1 | 0 / 0 / 0 | SKIP(constant) |

## 6. 已知风险点位

- `PW_F_LCTR`（锁模力）：观测值上限 2.21e7，与 kN 量级严重不符，量纲待现场确认；异常检测默认关闭。
- 真空度族（`PW_P_VACC1/2`、`VI_P_ATM`、`VI_S_VAC_*`、`VI_V_EVAC`、`VI2_P_VAC_MIN`、`VACU2_V_VAC_I`）：候选单位为空（空↔bar 差 1000 倍），且多数全天恒定为 0 或全无效。
- `PW_TMP_M`（熔炉金属温度）：全天恒定为 0，疑似未接信号。
- 清洗机 `VB400/VW700/VB300/VW600`、拧紧机 `D0004144`：全天恒定，只能看配置值，不能看波动。

