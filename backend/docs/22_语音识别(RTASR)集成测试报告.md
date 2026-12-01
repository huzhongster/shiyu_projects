# 语音识别（讯飞 RTASR）集成测试报告

> 版本：v1.0
> 日期：2026-11-07
> 关联：`19_AI语音语义判定与双模式.md`（语义判定层）、`09_测试方案与用例清单.md`（分层与夹具约定）
> 结论：**已完成真机（真实密钥）联调，16 条自动化用例全绿，全量回归 9007 通过，负向对照 6/6 被抓。**

---

## 一、结论摘要

| 项目 | 结果 |
|---|---|
| 集成通道 | 科大讯飞「实时语音转写 RTASR」`wss://rtasr.xfyun.cn/v1/ws` |
| 真实识别 | ✅ `语音听写可以将语音转为文字。`（sid `rta03680ffb@dx3ea71e4c97cb1aba00`，8 段，6153ms） |
| 单元/契约用例 | `tests/test_92_asr_rtasr.py` → **16 passed, 1 deselected（live 用例默认跳过）** ，7.40s |
| 真机用例 | `-m slow` + `ASR_LIVE=1` → 通过，耗时 6714ms |
| 全量回归 | `python -m pytest tests -q` → **9007 passed, 10 deselected, 7 xfailed**，160.21s |
| 负向对照 | `tools/negctl_asr_rtasr.py` → **M1~M6 全部被抓（6/6）**，还原后 9 passed |
| 业务链门禁 | `python -m tools.chain_gate` → 39 例 / 35 通过 / 4 预期失败 / **PASS** |
| 前端联动 | 语音配置页「ASR 服务商」改为下拉（数据来自 `meta.asrProviders`），`vue-tsc` 无错、`vite build` 通过 |
| 过程中发现并修复 | **服务端不下发 `ls=true`，旧代码死等尾包 → 每次识别都误报超时**（详见 §六） |

---

## 二、集成方案

### 2.1 为什么是 RTASR 而不是复用 IAT

用户提供的凭据只有 **APPID + APIKey**（`5d5bc64d` / `ad51…f1d8`），而仓库原有的 `app/services/asr/xfyun.py` 走的是 IAT「语音听写」：

| 维度 | IAT 语音听写（已有 `xfyun.py`） | RTASR 实时语音转写（本次新增 `xfyun_rtasr.py`） |
|---|---|---|
| 凭据 | appId + apiKey + **apiSecret** | appId + **apiKey** ✅ 与拿到的密钥匹配 |
| 端点 | `wss://iat-api.xfyun.cn/v2/iat` | `wss://rtasr.xfyun.cn/v1/ws` |
| 鉴权 | `Authorization: HMAC-SHA256` 头 | `signa = b64(hmac_sha1(apiKey, md5(appId + ts)))` 拼在 URL |
| 入音 | 帧内 base64，支持 raw/lame/speex | **只收 16k/16bit/单声道裸 PCM** |
| 出文 | 逐帧 `wpgs` 动态修正，需自行 diff 拼接 | 按句推送「当前句全文」的累计结果 |
| 单会话上限 | 60s（分片续传复杂） | 60s（本平台限制相同） |

**结论**：新增一个 provider，把 IAT 与 RTASR 作为两个可切换通道并存，而不是篡改 `xfyun.py`。这样既不动既有 IAT 逻辑，也让租户可以在配置里选。

### 2.2 分层与改动清单

```
前端 As05Voice.vue  ── 选通道(下拉) ──┐
                                      ▼
  /api/v1/voice/config  ──►  VoiceService.config_save()   ← 通道白名单校验(40007)
  /api/v1/voice/transcribe ►  VoiceService.transcribe()   ← PCM 独占校验 + 降级
                                    │
                    asr_layer.provider_of()  ← 租户 voice_config.asr_provider 优先，回落到 settings
                                    │
                    XfyunRtasrProvider.transcribe(pcm)    ← 1280B/40ms 推流 + 累计结果合并
                                    │
                    wss://rtasr.xfyun.cn/v1/ws
```

| 文件 | 类型 | 说明 |
|---|---|---|
| `app/services/asr/xfyun_rtasr.py` | 新增 | 签名/推流/收流/合并/错误码映射，约 470 行 |
| `app/services/asr/__init__.py` | 改 | 注册 `xfyun_rtasr`，别名 `rtasr`/`xfyun-rtasr`，标签「科大讯飞 实时语音转写（RTASR）」，加入 `PCM_ONLY` |
| `app/core/config.py` | 改 | 新增 `voice_asr_rtasr_url`（默认空→官方域名）、`voice_asr_max_seconds=60` |
| `app/services/voice_service.py` | 改 | `meta()` 下发 `asrProviders`；`transcribe()` 对 `requires_pcm` 通道做转码/降级；`config_save()` 拒绝未知通道 |
| `.env`（不入库） | 新增 | 仅放 `APP_VOICE_ASR_APP_ID` / `APP_VOICE_ASR_API_KEY` |
| `.env.example` | 改 | 补全全部 `APP_VOICE_ASR_*` 说明 |
| `tests/test_92_asr_rtasr.py` | 新增 | 16 条契约用例 + 1 条真机用例 |
| `tools/asr_rtasr_check.py` | 新增 | 通道开关与真机试转 CLI |
| `tools/negctl_asr_rtasr.py` | 新增 | 负向对照（变异测试）一键脚本 |
| `web/src/services/voiceApi.ts` | 改 | `VoiceMeta.asrProviders?: Array<{value,label}>` |
| `web/src/modules/as/pages/As05Voice.vue` | 改 | 服务商输入框 → 下拉，避免手写通道名被 40007 拒 |

### 2.3 密钥与配置管理

```ini
# backend/.env（gitignored，不入库、不下发、不写日志）
APP_VOICE_ASR_APP_ID=5d5bc64d
APP_VOICE_ASR_API_KEY=ad51...f1d8
# APP_VOICE_ASR_PROVIDER 故意不设
```

* **凭据只经环境变量**：`Settings` 的 `APP_` 前缀读取；API 响应只回 `asrConfigured` 布尔，不回密钥。
* **日志/工具只打尾 4 位**（`c64d` / `f1d8`），避免泄露完整密钥。
* **`APP_VOICE_ASR_PROVIDER` 保持不设**：默认通道由租户 `voice_config.asr_provider` 决定，这样单元测试里 `config_doc()` 走 mock 分支，**不会因为本机装了密钥就偷偷联网**（用例可重复性是硬要求）。
* 通道优先级：`租户配置 asr_provider` → `settings.voice_asr_provider` → 空（降级为手输）。

---

## 三、结果合并算法（本次最容易踩的坑）

RTASR 返回的 `data.cn.st.rt[].ws[].cw[].w` **不是增量**，而是「当前这句话到目前为止的全文」。真实抓包（`seg_id 6`）：

```text
第 4 条  bg=0    w="语音"            type=0
第 5 条  bg=0    w="语音听写"        type=0
第 6 条  bg=0    w="语音听写可以将语音转为文字" type=1
第 7 条  bg=0    w=""（只有标点"。"） type=1
```

naive 拼接会得到 `语音语音听写语音听写可以将语音转为文字`。因此 `merge_result()` 采用三条规则：

| 规则 | 条件 | 动作 |
|---|---|---|
| 换句 | `abs(bg - 当前句起点) >= NEW_SENTENCE_MS(1500)` | 提交上一句，新句重新累计 |
| 同句 | 否则 | **以最新一条为准**（天然支持服务端动态修正，无需 diff） |
| 纯标点 | 本条 `w` 全在 `SOFT_PUNCT`/`HARD_PUNCT` 内 | 先提交当前句，再把标点补到句尾 |

单句内 `bg` 只在句首附近抖动（实测 <0.5s），跨句会跳到新时间点，故 1500ms 阈值可靠。用例 `C-03/C-04/C-05` 分别锁住单句、跨句+前导标点、静音重复三种形态。

---

## 四、用例矩阵（C-01 ~ C-16）

| 编号 | 关注点 | 断言要点 |
|---|---|---|
| C-01 | 签名与 URL 对齐官方 demo | `signa` 与 demo 逐字节相同（golden `0xkwvTuQfysmRsPKu4MOILq396s=`），`signa` 已 URL 编码 |
| C-01b | 端点可被 `voice_asr_rtasr_url` 覆盖 | 配置生效、参数保留 |
| C-02 | 解析真实 `data` 报文 | 用真实抓包 `seg_id 6` 原文，得 `语音听写可以将语音转为文字` |
| C-03 | 单句累计结果合并 | 不出现重复字 |
| C-04 | 双句 + 前导标点 | `三号工序完成三十件。` 等，标点不吞句 |
| C-05 | 静音/空 `w`/重复消息 | 空结果被忽略，不产生空句 |
| C-06 | 错误码映射 | 10105/11203→`FEATURE_DISABLED`；11200~11202→`RATE_LIMITED`；10160 等→`VALIDATION`；其余→`EXTERNAL_ERROR` |
| C-07 | 缺凭据即拒绝 | 抛 `AppError(FEATURE_DISABLED)`，且 `requires_pcm is True` |
| C-08 | 假服务端全流程 | 起始帧→推流→`{"end":true}`→收文，文本正确 |
| C-09 | 服务端回 error | 抛 `AppError`，`detail` 恰为 `{provider, asrCode}` |
| C-10 | 静音（空结果） | 返回 `degraded=True`，`reason` 提示重说，**不抛异常** |
| C-11 | 走完整 `VoiceService.transcribe()` | 文本/`provider`/`extra{sid,segments,chunks}` 齐全 |
| C-12 | 通道不可用 | 降级为手输，不 500 |
| C-13 | mp3 上传但无 ffmpeg | `code=AUDIO_FORMAT` 降级，不把 mp3 直送模型 |
| C-14 | 配置接口传未知通道 | 40007 `ENUM_INVALID`，`detail.field="asrProvider"` |
| C-15 | **真机**（`-m slow`，`ASR_LIVE=1`） | 真实音频得真实文本，默认跳过 |
| C-16 | 收工不依赖 `ls=true` | 假服务端静默 3s 且永不下发 `ls`，仍须 <2.5s 返回正确文本，且 `end` 帧只发 1 次 |

---

## 五、负向对照（证明用例不是"永远绿"）

`python -m tools.negctl_asr_rtasr` 的做法：注入一处缺陷 → 跑对应用例（**必须变红**）→ 立即用原文回写。

| 变异体 | 注入的缺陷 | 期望变红 | 实测 |
|---|---|---|---|
| M1 | 签名改用 sha256（摘要算法错） | C-01 | ✅ 1 failed |
| M2 | 累计结果当增量直接串接 | C-03、C-04 | ✅ 2 failed |
| M3 | 关掉 PCM 独占校验 | C-13 | ✅ 1 failed |
| M4 | 不校验 `asrProvider` 枚举 | C-14 | ✅ 1 failed |
| M5 | 所有错误码统一成 `EXTERNAL_ERROR` | C-06、C-09、C-12 | ✅ 3 failed |
| M6 | 尾包死等 `ls=true`（回到旧实现） | C-16 | ✅ 1 failed |
| — | 还原后复跑 9 条 | 全绿 | ✅ 9 passed |

> 踩过的坑：`pytest -k` 匹配的是**函数名**而不是 docstring，第一版脚本用用例编号做 `-k`，输出 `16 deselected in 0.00s` 却 exit 0，看着像"通过"。脚本内已加 `CASES` 名称映射，并坚持「没跑到用例 = 失败」。

---

## 六、发现的真实缺陷：服务端不下发 `ls=true` 导致每次都误报超时

这是本次集成**唯一一个真实缺陷**，而且是靠新写的 CLI 打真机才暴露的——假服务端为了"像文档"会老老实实发 `ls=true`，用例永远绿。

### 6.1 时序（5.4s 音频，真实服务端）

```text
t=0.00s   握手成功 {"action":"started"}
t=0.00~5.40s  推 1280B/40ms 音频帧
t=5.40s   发 {"end": true}
t=5.44s   最后一条 result 到达   ← 文本其实已完整
t=5.44~12.0s  服务端静默，不下发 ls=true
t=12.0s   服务端主动关闭连接（end 后约 6.6s）
```

### 6.2 旧实现的后果

旧代码在 `end` 之后用 `await asyncio.wait_for(reader, timeout=self.timeout)` **死等**下一条消息，而超时预算只有 `duration + timeout = 5.4 + 8 = 13.4s`，于是：

```text
语音识别超时（>13.4s）   ← 文本早在 5.44s 就到了，用户等了 13.4s 却拿到失败
```

### 6.3 修复

1. `_await_tail()`：**按静默判定收工** —— `end` 后只要连续 `END_IDLE_SECONDS = 0.8s` 没有新消息，就认为说完了，立即返回已合并的文本；`ls=true` 存在则更快，不存在也不影响。
2. 超时预算改为 `seconds + timeout + 2.0`（留出握手与尾部），语义从"等一个可能不来的包"变成"兜底"。
3. `_send()` 包装：若对端在报错后关连接，发送失败时把 `box["error"]` 里的原始错误重新抛出，避免把 `FEATURE_DISABLED(10105)` 掩盖成 `EXTERNAL_ERROR`。
4. 回归防护：新增 **C-16**（假服务端 `linger=3.0` 且永不下发 `ls`，要求 <2.5s 返回）+ **M6** 负向对照。

修复后同一段音频 **6.15s** 返回成功（节省约 7.3s，且不再误判失败）。

---

## 七、执行记录

```text
$ cd backend && python -m pytest tests/test_92_asr_rtasr.py -q
................                                                         [100%]
16 passed, 1 deselected in 7.40s

$ ASR_LIVE=1 python -m pytest tests/test_92_asr_rtasr.py -q -m slow -s
[live] 识别结果：语音听写可以将语音转为文字。（6714ms）
1 passed

$ python -m pytest tests -q
9007 passed, 10 deselected, 7 xfailed in 160.21s (0:02:40)

$ python -m tools.negctl_asr_rtasr
[OK  ] M1 → 1 failed  | [OK  ] M2 → 2 failed | [OK  ] M3 → 1 failed
[OK  ] M4 → 1 failed  | [OK  ] M5 → 3 failed | [OK  ] M6 → 1 failed
[OK  ] 还原后复跑 → 9 passed

$ python -m tools.chain_gate
39 例 / 35 通过 / 4 预期失败 / PASS
```

真机产物：`sid=rta03680ffb@dx3ea71e4c97cb1aba00`、`segments=8`、`chunks=135`、`6153ms`。

---

## 八、降级矩阵（用户视角永不白屏）

| 场景 | 触发条件 | 返回 |
|---|---|---|
| 语音功能关闭 | `voice_config.enabled=false` | `degraded` +「语音功能已关闭，请改用手输」 |
| 当日额度用完 | `asrDailyQuota>0` 且已用满 | 「今日语音识别额度已用完，请改用手输」 |
| 未配置通道 | `provider_of()` 为 `None` | 「未配置语音识别通道，已降级为手输」 |
| 未配置密钥 | `APP_VOICE_ASR_APP_ID/API_KEY` 缺 | `FEATURE_DISABLED` → 降级 |
| 非 PCM 且无 ffmpeg | 上传 mp3 | `code=AUDIO_FORMAT`「当前语音通道只支持 PCM 音频…」 |
| 服务未开通 | 服务端 10105 | `FEATURE_DISABLED` +「语音识别失败：…」 |
| 触发流控 | 11200~11202 | `RATE_LIMITED` + 原描述 |
| 静音/无可识别内容 | `w` 全空 | 「没有识别到有效语音内容，请再说一次或手动输入」 |
| 真超时 | `end` 后仍无任何消息超过预算 | `EXTERNAL_ERROR`「语音识别超时（>Ns）」 |

所有降级都走 `VoiceService.transcribe()` 统一出口，前端只需看 `degraded` + `reason` 提示，无需分支处理。

---

## 九、工具用法

```bash
cd backend
python -m tools.asr_rtasr_check --show      # 看当前租户的通道、凭据尾号、端点、超时
python -m tools.asr_rtasr_check --enable    # 切到 xfyun_rtasr
python -m tools.asr_rtasr_check --disable   # 切回未配置（仅文本录入）
python -m tools.asr_rtasr_check --live /path/to/16k.pcm   # 真机试转
python -m tools.negctl_asr_rtasr            # 负向对照
```

`--show` 实测输出（演示租户 `F001`）：

```text
租户: F001 (id=1)
通道: xfyun_rtasr
生效名: xfyun_rtasr
凭据: appId …c64d / apiKey …f1d8  （已配置）
端点: wss://rtasr.xfyun.cn/v1/ws
超时: 8.0s   单段上限: 60s
可直接转写: 是
```

> 注意：`session_scope()` **只在异常时回滚、从不提交**，所以工具里必须显式 `await session.commit()`。早期漏写导致 `--enable` "执行成功但没生效"。

---

## 十、前端联动

* `VoiceService.meta()` 新增 `asrProviders: [{value,label}]`，前端不必硬编码通道名。
* `As05Voice.vue` 的「ASR 服务商」由自由文本输入（占位符还写着不支持的 `aliyun`）改为 `<select>`，首项「未配置（仅文本/扫码录入）」。
* 校验：`node node_modules/vue-tsc/bin/vue-tsc.js --noEmit` 无输出（通过）；`vite build` ✓ 11.23s；产物 `dist/assets/As05Voice-BOjm4BHR.js` 已含新文案与 `asrProviders`。

---

## 十一、遗留项与上线注意

| 项 | 说明 |
|---|---|
| `lang` / `punc` 参数 | 目前用服务端默认；若要 `en` 或强制标点需显式传参，属产品口径待定 |
| ffmpeg 依赖 | 本机未装 ffmpeg，mp3 直传只能降级；生产若需支持 mp3，请在部署镜像装 ffmpeg |
| `voice_asr_timeout` 语义 | 已从"等尾包"变为"兜底"，8s 足够；不建议调到 3s 以下（握手+推流本身耗时） |
| 额度计费 | 讯飞按次/按时计费，`asrDailyQuota` 是本平台的软限，与讯飞账单无关 |
| 真机用例 | 需 `-m slow` + `ASR_LIVE=1` + `ASR_LIVE_AUDIO` 指向 16k 单声道 PCM；CI 默认跳过，避免联网与计费 |
| `wss` 直连 | 若未来上内网代理，改 `APP_VOICE_ASR_RTASR_URL` 即可，无需改代码 |
| 前端 dist | 已重建；若部署环境用 `vite preview`/Nginx 静态目录，记得同步替换 `web/dist` |
