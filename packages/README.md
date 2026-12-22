# 草莓AI · 汽车制造全场景 Agent 技能包

- 生成时间：2026-10-03 13:32:04
- Agent 总数：**55**
- 类别数：**12**
- 数据源：TDengine 时序库 / MySQL 关系库 / CSV 文件
- 运行依赖：纯标准库（MySQL 通道可选装 PyMySQL）

## 分类打包清单

| 类别 | Agent 数 | 文件数 | 包大小 | 压缩包 |
|---|---|---|---|---|
| 01-基础平台 | 8 | 73 | 182.2 KB | `01-基础平台.zip` |
| 02-整车工艺 | 6 | 55 | 140.9 KB | `02-整车工艺.zip` |
| 03-运营管理 | 4 | 37 | 91.1 KB | `03-运营管理.zip` |
| 04-项目管理 | 3 | 28 | 69.1 KB | `04-项目管理.zip` |
| 05-座椅集群 | 5 | 46 | 112.9 KB | `05-座椅集群.zip` |
| 06-电池集群 | 6 | 55 | 134.3 KB | `06-电池集群.zip` |
| 07-底盘集群 | 4 | 37 | 89.7 KB | `07-底盘集群.zip` |
| 08-压铸集群 | 3 | 28 | 68.4 KB | `08-压铸集群.zip` |
| 09-座舱集群 | 4 | 37 | 88.2 KB | `09-座舱集群.zip` |
| 10-三电集群 | 4 | 37 | 90.0 KB | `10-三电集群.zip` |
| 11-长尾集群 | 6 | 55 | 135.7 KB | `11-长尾集群.zip` |
| 12-平台支撑 | 2 | 19 | 45.1 KB | `12-平台支撑.zip` |

## 各包含哪些 Agent

### 01-基础平台（8 个）

- `compliance-record`
- `data-insight`
- `decision-verify`
- `equipment-monitor`
- `line-analysis`
- `quality-diagnosis`
- `report-generation`
- `supply-chain`

### 02-整车工艺（6 个）

- `aftersales-recall`
- `coating-quality`
- `intralogistics`
- `stamping-die`
- `torque-assembly`
- `welding-quality`

### 03-运营管理（4 个）

- `kaizen-improvement`
- `meeting-system`
- `oee-management`
- `workforce-efficiency`

### 04-项目管理（3 个）

- `8d-problem`
- `apqp-project`
- `new-model-launch`

### 05-座椅集群（5 个）

- `seat-comfort`
- `seat-foaming`
- `seat-frame-welding`
- `seat-noise`
- `seat-sewing`

### 06-电池集群（6 个）

- `battery-coating`
- `battery-traceability`
- `capacity-grading`
- `formation-lithium`
- `tab-welding`
- `winding-alignment`

### 07-底盘集群（4 个）

- `chassis-balancing`
- `chassis-leak-test`
- `chassis-torque`
- `cnc-machining`

### 08-压铸集群（3 个）

- `die-casting-param`
- `die-life`
- `xray-vision`

### 09-座舱集群（4 个）

- `cockpit-test`
- `screen-bonding`
- `smt-quality`
- `software-version`

### 10-三电集群（4 个）

- `eol-attribution`
- `epowertrain-consistency`
- `motor-winding`
- `power-module-weld`

### 11-长尾集群（6 个）

- `harness-crimp`
- `heat-exchanger-brazing`
- `lamp-injection`
- `lamp-optical`
- `seal-leak`
- `terminal-welding`

### 12-平台支撑（2 个）

- `self-onboarding`
- `token-scheduling`

## 全集包

`草莓AI-汽车制造全场景Agent技能包_全集.zip`（1282.0 KB，SHA256 前 16 位 `e4ed629d2d52c6cb`）

## 使用方法

```bash
# 解压某个类别的包
unzip 01-基础平台.zip
# 进入任一 skill 跑通（无需联网、无需第三方依赖）
cd 01-基础平台/line-analysis
python scripts/gen_sample.py
python scripts/run.py --out out/
#
# 接真实数据源（二选一，无需改代码）
#   TDengine：export AGENT_DATASOURCE=tdengine TDENGINE_URL=http://host:6041
#   MySQL   ：export AGENT_DATASOURCE=mysql MYSQL_HOST=host MYSQL_DB=mes
python scripts/run.py --table <表名> --time-col ts --out out/
```
