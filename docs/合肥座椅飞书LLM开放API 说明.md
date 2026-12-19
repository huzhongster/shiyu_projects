# 文本生成 OpenAPI

**Base：** `https://yanfeng.feishuapp.com/app/app_179fq5uuw7h`

**凭证：**

```
o1qx44MWjKXzR6mpDEQ684tOzJRYMCLmCP3Z_jlbwm8
```

**鉴权：**

```http
Authorization: Bearer o1qx44MWjKXzR6mpDEQ684tOzJRYMCLmCP3Z_jlbwm8
```

## 模型


| model  | name                 |
| ------ | -------------------- |
| `2015` | Doubao 2.1 Turbo（默认） |
| `2006` | Doubao 2.0 Pro       |
| `2005` | Doubao 2.0 Lite      |


## POST /openapi/ai/text-generate

SSE 流式生成。

### 请求

```json
{
  "prompt": "你的提示词",
  "model": "2006"
}
```


| 字段       | 必填  | 说明            |
| -------- | --- | ------------- |
| `prompt` | 是   | 提示词           |
| `model`  | 否   | 见上表，默认 `2015` |


### 响应

`Content-Type: text/event-stream`

每条消息格式：

```
event: <类型>
data: <JSON>
```


| event   | 含义                                 |
| ------- | ---------------------------------- |
| `delta` | 增量内容，可能多次；把每次的 `content` 拼起来就是完整文本 |
| `done`  | 正常结束                               |
| `error` | 失败结束；以本次为准，勿再拼 delta               |


**各 event 的 data 字段：**


| event   | 字段        | 类型     | 说明         |
| ------- | --------- | ------ | ---------- |
| `delta` | `content` | string | 本段增量文本     |
| `delta` | `model`   | string | 实际使用的模型 ID |
| `done`  | `model`   | string | 实际使用的模型 ID |
| `error` | `message` | string | 错误信息       |
| `error` | `code`    | string | 可选，错误码     |


**正常完整示例**（`prompt`: 用一句话介绍合肥，`model`: 2006）：

```
event: delta
data: {"content":"合肥","model":"2006"}

event: delta
data: {"content":"是","model":"2006"}

event: delta
data: {"content":"安徽省会，兼具科创活力与","model":"2006"}

event: delta
data: {"content":"三国故地的江淮名城。","model":"2006"}

event: done
data: {"model":"2006"}
```

拼接后的全文：`合肥是安徽省会，兼具科创活力与三国故地的江淮名城。`

**失败示例：**

```
event: error
data: {"message":"AI 能力调用失败: ..."}
```

### 示例

```bash
curl -N -X POST \
  'https://yanfeng.feishuapp.com/app/app_179fq5uuw7h/openapi/ai/text-generate' \
  -H 'Authorization: Bearer o1qx44MWjKXzR6mpDEQ684tOzJRYMCLmCP3Z_jlbwm8' \
  -H 'Content-Type: application/json' \
  -H 'Accept: text/event-stream' \
  -d '{"prompt":"用一句话介绍合肥","model":"2006"}'
```



