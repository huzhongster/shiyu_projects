# 草莓小工单 · 微信小程序客户端

车间工人用的报工端：**扫一扫**选工序、**按住说话**填数量，两条链路都能独立完成一笔报工。
原生小程序（无框架、无 npm 依赖），用微信开发者工具直接打开本目录即可。

- 后端接口：`backend/app/api/v1/**`（FastAPI，统一信封 `{code,message,data,traceId}`）
- 设计文档：[`../backend/docs/23_微信小程序客户端_功能设计与技术方案.md`](../backend/docs/23_微信小程序客户端_功能设计与技术方案.md)

---

## 1. 快速开始

### 1.1 起后端（必须监听 0.0.0.0）

```bash
cd backend
python -m uvicorn app.main:app --host 0.0.0.0 --port 8030
curl http://127.0.0.1:8030/health
```

> 用 `127.0.0.1` 绑定只允许本机访问，**真机一定连不上**。

### 1.2 改客户端地址

`config/index.js`：

```js
const ENV = 'dev'            // dev | lan | prod
const BASE_URLS = {
  dev:  'http://127.0.0.1:8030/api/v1',      // 开发者工具（模拟器与后端同机）
  lan:  'http://192.168.1.10:8030/api/v1',   // 真机：换成电脑的局域网 IP
  prod: 'https://demo.example.com/api/v1',
}
```

### 1.3 开发者工具

1. 导入项目，目录选 `miniapp/`（`project.config.json` 里 `appid` 是 `touristappid`，可换成自己的测试号）；
2. **详情 → 本地设置 → 勾选「不校验合法域名、web-view、TLS 版本以及 HTTPS 证书」**（后端是 http）；
3. 编译，用车间账号登录（默认工厂 `F001`）。

---

## 2. 目录结构

```
miniapp/
├─ app.js / app.json / app.wxss     全局壳、全局样式（页面只用这里定义的 class）
├─ config/index.js                  BASE_URL、租户、设备标识、录音参数
├─ core/
│  ├─ token.js     登录态存取（同步 Storage）
│  ├─ request.js   信封解析、单飞续期、40102 重放、失败统一抛 ApiError
│  ├─ upload.js    wx.uploadFile 封装（字段名固定 file）
│  ├─ errors.js    业务码 → 文案，apiError 工厂
│  └─ util.js      uuid / toast / money / qty / clock / dateTime
├─ api/            auth.js · mobile.js · voice.js（只做参数拼装）
├─ device/         qr.js（扫一扫）· recorder.js（RecorderManager 单例会话）
└─ pages/
   ├─ login    账号密码登录
   ├─ home     今日工资、待报工序、「扫一扫」主按钮、语音报工入口
   ├─ bind     绑定/解绑工牌（扫 EMP 码或手输工号）
   ├─ task     扫码结果 → 该工单的工序列表 → 选一道
   ├─ report   ★核心：录音→识别→解析→澄清→确认落库
   ├─ success  报工成功（继续扫码 / 看报工 / 自动回首页）
   ├─ reports  我的报工（分页）
   └─ mine     账号、工牌、角色权限、退出
```

---

## 3. 两条最小闭环

### A. 扫一扫报工（主路径，推荐）

```
home「扫一扫」
  → wx.scanCode 拿到 `WO:F001:WO20260101001:AB12CD`
  → GET /mobile/scan/{code}            校验租户 + 校验位，返回工单与工序
  → 点工序 → /pages/report?taskId=
  → GET /mobile/report-form/{taskId}   预填剩余量 + 工资试算
  → 填数量（可不说话）→ POST /mobile/reports（带 clientUuid 幂等）
  → /pages/success
```

### B. 语音报工（不扫码）

```
home「语音报工」→ /pages/report?taskId=0
  → 按住说话，RecorderManager 录 16k/16bit/单声道 PCM
  → POST /voice/transcribe（multipart，字段名 file）→ {text}
  → POST /voice/parse {text}   → {logId, status, slots, task, taskCandidates, filled, warnings}
  → 表单被自动填好（AI 已填标签），缺信息时展示澄清问题 / 候选工序
  → POST /voice/logs/{logId}/confirm {taskId, goodQty, defectQty, defectItemId?}
  → /pages/success
```

离开页面或重录时，客户端会调 `POST /voice/logs/{logId}/cancel`，避免留下 `PARSED` 脏日志。

---

## 4. 硬约束（改代码前先读）

| 约束 | 说明 |
| --- | --- |
| 只看 `code`，不看 `statusCode` | 后端把业务码百位映射成 HTTP 状态，`40002` 依然走 `wx.request` 的 `success`；`code === 0` 才是成功 |
| `X-Device: MOBILE` | 该值会落库成报工单的 `device` 字段，必须是 `DEVICE_LABELS` 的键（WEB/MOBILE/PDA/KIOSK/SCREEN/API） |
| 上传字段名 `file` | 与 FastAPI 形参同名，写成 `audio` 直接 422 |
| 录音 `format: 'PCM'` + `16000` + 单声道 | 讯飞 RTASR 只吃裸 PCM；其它格式后端会降级成「请手打」 |
| 录音上限 58s | 后端 `voice_asr_max_seconds=60`，客户端提前 2s 自动停 |
| 16k×16bit×单声道 = 32000 B/s | 实测字节数明显偏小说明机型降采样了，`recorder.js` 会给出 `sampleRateOk:false` |
| `clientUuid` 只在页面生命周期内固定 | 重试复用同一个值 → 后端按 `clientUuid` 幂等，不会重复报工 |
| 报工按钮必须带 `taskId` | `/voice/parse` 的 `scanCode` 分支依赖一张当前不会写入的字段，客户端一律显式传 `taskId` |

---

## 5. 错误码对照（客户端已内置文案）

| code | 含义 | 页面处理 |
| --- | --- | --- |
| `40102` | access 过期 | 自动续期后重放一次，失败才踢回登录 |
| `40107` / `40108` | 单会话被顶 / 会话被吊销 | 清凭据并提示「账号在其他设备登录」 |
| `40002` | 缺 `reporterId`（没绑工牌） | 报工页弹窗引导去 `/pages/bind/bind` |
| `40013` | 状态不允许（如草稿缺工序、工牌已被他人绑定） | 直接展示后端 message |
| `40014` | 合格数明显超过剩余 | 展示「仍要提交」，二次确认后带 `force:true` 重提 |
| `40018` | 数量校验不通过（0+0 等） | 阻断提交 |
| `40401` | 工牌/工单不存在 | 提示重扫 |
| `40911` | 二维码无效（校验位错误） | 提示让主管重新打印 |

---

## 6. 联调冒烟

```bash
# 登录拿 token
curl -s -X POST http://127.0.0.1:8030/api/v1/auth/login \
  -H 'Content-Type: application/json' -H 'X-Device: MOBILE' \
  -d '{"tenantCode":"F001","account":"E0001","password":"..."}' | python -m json.tool

# 语音字典（判断语音开关是否可用）
curl -s http://127.0.0.1:8030/api/v1/voice/meta -H "Authorization: Bearer $T" | python -m json.tool

# 报工表单预填 + 工资试算
curl -s "http://127.0.0.1:8030/api/v1/mobile/report-form/1?goodQty=10" \
  -H "Authorization: Bearer $T" -H 'X-Device: MOBILE' | python -m json.tool
```

真机验收清单见设计文档 §11（15 条用例），重点是：

1. 弱网（车间 Wi-Fi）下报工不重复（同 `clientUuid` 幂等）；
2. 拒绝麦克风权限后能走「手打一句话」或纯手动填数量；
3. ASR 未配置时 `/voice/meta.enabled=true` 但 `asrConfigured=false`，页面必须隐藏麦克风并给出手打入口；
4. 扫码跨租户/被涂改的码要给出「二维码无效」，而不是白屏。

---

## 6.1 造一张能扫的二维码

后端有现成接口（`GET /work-orders/{id}/qr-payload` 出载荷、`GET /labels/barcode?symbology=QR` 出模块矩阵），
用脚本一次生成到位：

```bash
python tools/gen_work_order_qr.py --wo-id 68      # 指定工单
python tools/gen_work_order_qr.py                 # 自动挑一张有可报工序的工单
python tools/gen_work_order_qr.py --emp E001      # 员工工牌码（绑定页用）
```

产物：

| 文件 | 用途 |
| --- | --- |
| `logs/qr/wo-<woNo>.png` | 开发者工具扫码 → 「从相册选图」 |
| `logs/qr/wo-<woNo>.html` | 大图页面，手机直接扫电脑屏幕 |
| `web/public/wo-qr.html` | 同一页面的固定入口，访问 `http://<host>:5199/wo-qr.html` |

载荷形如 `WO:F001:WO202611020010:3DA7E5`，第 4 段是 `sha1("WO:租户:单号")[:6]` 的校验位，
小程序不做解析，原样交给 `GET /mobile/scan/{code}`，由后端 `parse_qr_payload` 校验（错了报 `40911`）。

**真机连不到 8030 时**：安全组/防火墙通常只放行前端端口，可以把 `config/index.js` 的 `BASE_URL` 指到
Vite 的 `/api/v1`（`http://<公网IP>:5199/api/v1`），由 Vite 代理转发到 `127.0.0.1:8030`，无需再开 8030。

---

## 7. 已知待办

- [ ] 机型降采样兜底：`sampleRateOk:false` 时切 `format:'wav'` 重录（当前只打日志 + 依赖后端降级）
- [ ] 代报工（班组长替工人报工，`reporterId` 选择器）
- [ ] 离线队列：车间断网时先把报工存本地，恢复后按 `clientUuid` 补传
- [ ] 语音多轮澄清（`maxRounds`）引导式追问，目前只做单轮 + 候选点选
