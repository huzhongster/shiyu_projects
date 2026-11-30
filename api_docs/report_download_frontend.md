# 报告产物交付与前端下载接入

> 适用：`POST /chat`、`POST /chat/stream`、`GET /conversations/{id}` 返回的
> `artifacts`，以及 `GET /download`。
> 前端实现参考：`frontend/src/utils/download.ts`、`views/ask/components/ArtifactList.vue`、
> `components/AiMarkdown.vue`。

本文回答一个问题：**Agent 生成了一份报告，前端怎么把它变成用户能点、能看、能存的文件。**

---

## 0. 一句话链路

```
技能脚本写文件            →  log/output/{thread_id}/report.md
finalize_report(md,title) →  report.md + report.html + report.pdf 三件套
collect_artifacts()       →  artifacts[]（含 is_primary 主报告）
SSE done / ChatResponse   →  前端拿到 artifacts[]
ArtifactList.vue          →  「下载报告 / 在线预览」按钮
GET /download?filename=…  →  字节流（Blob）
```

后端**只负责登记产物**，前端**只负责取字节**。两者之间唯一的契约是那 9 个字段。

---

## 1. 产物对象（artifact）

`artifacts` 是数组，每项固定 9 个字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | string | 文件名（含后缀），如 `压射位置分析报告.pdf` |
| `ext` | string | 小写后缀，**不含点**，如 `pdf` |
| `kind` | string | 渲染类别，见下表 |
| `size` | int | 字节数 |
| `mtime` | int | 修改时间（Unix 秒） |
| `path` | string | **相对项目根**的 posix 路径，如 `log/output/{tid}/r.pdf` |
| `url` | string | `{base_url}/download?filename={quote(path)}`，绝对地址 |
| `inline_url` | string | 同上 + `&inline=1`（浏览器内预览） |
| `is_primary` | bool | 是否主报告（见 §2） |

`kind` 取值（决定图标与是否给「在线预览」）：

| `kind` | 后缀 | 主报告候选 | 预览 |
|---|---|---|---|
| `report` | `.pdf` | ✅ 最高优先 | ✅ |
| `html` | `.html` | ✅ | ✅ |
| `md` | `.md` | ✅ | ✅（前端转 HTML 后预览） |
| `image` | `.png` `.jpg` `.jpeg` | — | ✅ |
| `data` | `.csv` `.xlsx` `.json` | — | csv/json 可预览 |
| `log` | `.log` `.txt` | — | ✅ |
| `file` | 其他（如 `.docx`） | — | ❌ 仅下载 |

**三条容易踩的约定：**

1. **没有产物时 `artifacts` 是 `null` 或 `[]`，字段本身可能整个消失**（`/chat/stream` 的
   `done` 事件里属于「可选字段」）。前端必须写 `v-if="artifacts?.length"`，
   **不要**渲染一个空的「产物」标题占位。
2. **只信任 `path`，不要用 `url` 拼地址。** `url` 里的 host 取自请求头，经 Vite 开发代理
   （`changeOrigin: true`）会被改写成 `127.0.0.1:8020`，在远程访问的浏览器里必然打不开。
3. **列表顺序有意义**：主报告永远在 `index 0`，其余按 `(mtime, name)` 升序。

---

## 2. `is_primary`：谁是「那份报告」

一次会话常常产出多个文件（图、csv、md、html、pdf）。用户点「下载报告」时该给哪个？
后端用 `core/artifacts.py::_primary_index()` 选举，优先级：

```
kind == "report"(pdf) > kind == "html" > kind == "md"
```

规则细节（都踩过坑）：

- **先截断再选举**。`max_items`（默认 50）截断发生在选举之前，避免「主报告正好排在
  第 51 位」时选不出来；选举后再 `insert(0, …)` 置顶。
- **有且只有一个** `is_primary=true`。没有 pdf/html/md 时（例如只产出了 csv + png）
  **全为 `false`** —— 此时前端不要显示「下载报告」大按钮，只列文件卡片。
- 选 `html` 而不是 `md` 的原因：html 自带样式、能直接预览；md 要前端再转一次。

> 部署机没装 PDF 引擎时 `finalize_report` 不产出 pdf，主报告会自动落到 html ——
> 这正是「降级仍然能下载」的设计，前端不需要为此写分支。

---

## 3. `GET /download`

| 参数 | 必填 | 说明 |
|---|---|---|
| `filename` | ✅ | **相对项目根**的路径（也接受白名单根内的裸文件名） |
| `inline` | — | `1` = `Content-Disposition: inline`（浏览器内打开而不是下载） |

**白名单根**（`core/paths.py::DOWNLOAD_ROOTS`）：

```
log/reports/        tmp/skills_report/     ← 技能报告
log/output/         ← 会话产物
data/uploads/       ← 用户上传
data/
```

**允许后缀**：`.md .pdf .png .jpg .jpeg .csv .xlsx .log .txt .html .json .docx`

**响应**：

| 状态 | 场景 |
|---|---|
| `200` | 命中。`Content-Type` 按后缀查表；文件名用 RFC 5987 编码 |
| `403` | 后缀不在白名单（唯一的 403 分支） |
| `404` | 文件不存在，或路径逃出白名单根（`../../etc/passwd`、绝对路径） |

中文文件名的处理：**不要手写 `Content-Disposition`**（httpx/Starlette 头部只允许
latin-1，中文文件名会抛 `UnicodeEncodeError` → 500）。交给 Starlette：

```python
return FileResponse(path=file_path, media_type=media_type,
                    filename=file_path.name,
                    content_disposition_type="inline" if inline else "attachment")
```

它输出 `attachment; filename*=utf-8''%E5%8E%8B%E5%B0%84...pdf`，浏览器能正确还原中文名。

```bash
# 下载
curl -sS -o report.pdf -D- \
  'http://127.0.0.1:8020/download?filename=log/output/abc/r.pdf'
# 预览（inline）
curl -sS -D- \
  'http://127.0.0.1:8020/download?filename=log/output/abc/%E5%8E%8B%E5%B0%84%E4%BD%8D%E7%BD%AE%E5%88%86%E6%9E%90%E6%8A%A5%E5%91%8A.html&inline=1'
```

> **安全边界**：本接口**无鉴权**（与内网单实例、无用户体系一致）。白名单根 + 后缀白名单
> 是唯一的防护，**不要**把 `log/`、仓库根目录整体加进 `DOWNLOAD_ROOTS`。

---

## 4. 前端三条铁律

1. **只用 `path` 取字节**（`url` 只做兜底），且必须走 axios 的 `responseType: 'blob'`。
   直接 `window.location = url` 会把用户带离 SPA，并暴露被代理改写过的错误 host。
2. **主卡片只认真 `is_primary`**，不要自己按 `kind === 'pdf'` 猜（降级场景会猜错）。
3. **只在有产物时渲染产物区**。空列表不占位、不显示标题。

---

## 5. 前端实现清单

| 文件 | 职责 |
|---|---|
| `utils/download.ts` | Blob 落盘、预开标签页、从 URL 反解文件名、`path` 兜底 |
| `api/ai.ts` → `downloadReport(filename, inline)` | 调 `/download`，**错误体是 Blob 也要能解析** |
| `views/ask/components/ArtifactList.vue` | 产物卡片：主报告大卡 + 其余小卡 |
| `views/ask/components/AIContent.vue` | 组合 `AiMarkdown` + `ArtifactList` |
| `components/AiMarkdown.vue` | 拦截正文里的 `/download` 链接，改走 Blob |
| `views/ask/components/AskQaBox.vue` | 用户上传附件的可点击下载 |
| `views/components/askHistory.vue` | 历史会话回放时补 `artifacts/attachments` |

### 5.1 `downloadReport` 的错误处理

`responseType: 'blob'` 时，**HTTP 4xx/5xx 的响应体也是 Blob**，`error.response.data.detail`
拿不到。必须二次解析，否则用户看到的是 `[object Blob]`。
本项目 `request.ts` 把所有错误归一化成 `{ body, msg, status }`，所以直接在拦截器外补一刀：

```ts
export const downloadReport = async (filename: string, inline = false): Promise<Blob> => {
  const clean = String(filename || '').trim().replace(/^\/+/, '')
  const params: Record<string, any> = { filename: clean }
  if (inline) params.inline = 1
  try {
    return await service.get<any, Blob>('/download', { params, responseType: 'blob' })
  } catch (error: any) {
    const body = error?.body                    // 拦截器把原始响应体挂在 body 上
    if (body instanceof Blob) {
      try {
        const parsed = JSON.parse(await body.text())
        const detail = parsed?.detail || parsed?.error || parsed?.message
        if (typeof detail === 'string' && detail.trim()) error.msg = detail
      } catch {
        // 不是 JSON（例如 502 的 HTML 错误页），保留 request.ts 生成的兜底文案
      }
    }
    throw error
  }
}
```

### 5.2 预览标签页要「先开后填」

`window.open` 必须在**点击的同步阶段**调用，`await` 之后再开会被弹窗拦截器拦死：

```ts
const win = preOpenTab()                       // 同步：window.open('about:blank')
const blob = await downloadReport(path, true)  // 异步：取字节
showBlobInTab(blob, win)                       // 把预开的空白页导航到 blob:
```

`md` 没有原生渲染器，预览前用 `marked.parse()` + `DOMPurify.sanitize()` 包一层 HTML 再开。

### 5.3 正文里的 `[下载报告](/download?filename=…)`

Agent 有时会在正文里写下载链接。默认 `v-html` 出来的 `<a>` 会被 DOMPurify 保留，
点一下就把整页导航走了。`AiMarkdown.vue` 用一个 **sanitize 钩子 + 事件委托**接管：

```ts
DOMPurify.addHook('afterSanitizeAttributes', (node) => {
  const href = node.getAttribute?.('href') || ''
  const file = downloadFileOf(href)          // 只认 pathname 以 /download 结尾
  if (file) { node.setAttribute('data-download', file); node.setAttribute('href', '#') }
  else { node.setAttribute('target', '_blank'); node.setAttribute('rel', 'noopener noreferrer') }
})
```

点击时 `onClick` 事件委托找到最近的 `[data-download]`，`preventDefault` 后走 blob 下载。
钩子必须**模块级只注册一次**（`hooksReady` 开关），否则每次组件挂载都会叠加一层。

### 5.4 历史会话回放

`GET /conversations/{id}` 的消息里，`artifacts` / `attachments` 在 **`row` 顶层**，
但老数据只存在于 `metadata_json` 里，必须两级兜底：

```ts
artifacts:   row?.artifacts   || row?.metadata_json?.artifacts   || []
attachments: row?.attachments || row?.metadata_json?.attachments || []
```

漏了这行，刷新页面后「刚生成完能下载、历史里点不动」。

---

## 6. 排查表

| 现象 | 原因 |
|---|---|
| 点下载没反应、控制台 200 但不是文件 | 用了 `url` 的绝对地址，跨 host 被 CORS/代理改写；改用 `path` + blob |
| 下载下来是 `[object Blob]` 文本 | 服务端报错但前端没解析 Blob 错误体（§5.1） |
| 中文文件名变 `%E5%8E%8B...` | 服务端手写了 `Content-Disposition`，未用 `filename*`（§3） |
| 预览一片空白、新标签页被立刻关掉 | 弹窗拦截：`window.open` 不在点击同步栈里（§5.2） |
| 卡片里多出一个 `.pdf` 但点开 404 | 引擎失败但仍登记了路径；看 `finalize_report` 的 `note`/`pdf` 键是否存在 |
| 刷新后卡片消失 | 历史回放没读 `metadata_json.artifacts`（§5.4） |
| 所有产物都没生成 | 技能把文件写到了 `/tmp`；`build_workspace_directive` 已注入产物目录规则，检查技能是否遵守 |

线上自查（不改代码就能定位是后端还是前端）：

```bash
# 后端有没有登记产物、path 对不对
curl -sS 'http://127.0.0.1:8020/conversations/<tid>' | python3 -c \
  'import json,sys; d=json.load(sys.stdin); print(json.dumps([m.get("artifacts") for m in d["messages"]], ensure_ascii=False, indent=2))'
# 字节能不能拿到
curl -sS -o /dev/null -w '%{http_code} %{content_type} %{size_download}\n' \
  'http://127.0.0.1:8020/download?filename=log/output/<tid>/r.pdf'
```

---

## 7. 验收清单

自动化：

```bash
python3 tests/test_artifacts.py      # 95 条：kind/选举/白名单/PDF 降级/工具契约
python3 tests/test_api_smoke.py      # 含 /download 白名单、.docx、中文 inline、上传 path
python3 tests/test_docs_sync.py
```

人工（浏览器）：

1. 传一个 csv → 提问「生成一份分析报告」；
2. 回复末尾出现产物区，**主卡片**带「下载报告 / 在线预览」；
3. 下载得到的文件名是中文原名；
4. 预览：pdf 浏览器内渲染、md 渲染成 HTML；
5. 刷新页面 → 历史里卡片仍在且可点；
6. 点正文里的 `[下载报告]` 内链 → 触发下载而不是跳转。
