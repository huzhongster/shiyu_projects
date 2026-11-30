/**
 * 会话历史：列表 / 明细 / 统计 / 执行过程 / 重命名 / 删除 / 导出。
 *
 * 与 `chat.js` 里的 `/chat/sessions*` 区别：那批是极简只读接口（裸对象），
 * 这批走统一信封，且带标题、轮数、附件数、执行轨迹。
 *
 * 返回形状约定：
 * - 列表/明细/轨迹 → `{ items|messages|turns, ... , __meta }`，分页信息在
 *   `http.js` 挂的不可枚举 `__meta` 上，用 `pageMeta(res)` 读；
 * - 一律不 catch，让 `ApiError` 冒到页面，由 `describeError()` 统一排版。
 */
import { httpDelete, httpGet, httpPost, httpPut } from './http';

const BASE = '/api/v1/conversations';

const enc = encodeURIComponent;

/** 会话列表（最近更新在前）。`data` = items[]，`meta` = {total,page,size,offset} */
export const listConversations = ({ limit = 50, offset = 0 } = {}) =>
  httpGet(BASE, { limit, offset });

/** 单个会话的消息（时间正序，可分页） */
export const getConversation = (threadId, { limit = 200, offset = 0 } = {}) =>
  httpGet(`${BASE}/${enc(threadId)}`, { limit, offset });

/** 会话统计：轮数 / 答案数 / 失败数 / 附件数 / 时间范围 */
export const getConversationStats = (threadId) => httpGet(`${BASE}/${enc(threadId)}/stats`);

/**
 * 每轮的执行过程（模型 / 工具 / 子代理步骤 + 耗时 + 用量）。
 * 老会话没有轨迹时返回 `{count: 0, turns: []}`，**不是错误**。
 */
export const getConversationTrace = (threadId, { limit = 50 } = {}) =>
  httpGet(`${BASE}/${enc(threadId)}/trace`, { limit });

/** 重命名（存 sidecar，不改 jsonl）。传空串 = 恢复自动取首句 */
export const renameConversation = (threadId, title) =>
  httpPut(`${BASE}/${enc(threadId)}`, { title: title || '' });

/** 删除单个会话（附件另计，用 portal.prune） */
export const deleteConversation = (threadId) => httpDelete(`${BASE}/${enc(threadId)}`);

/** 批量删除（1~100 个） */
export const deleteConversations = (threadIds) =>
  httpPost(`${BASE}/batch-delete`, { thread_ids: Array.from(threadIds || []) });

/**
 * 导出为 Markdown（后端拼好，直接可用）。
 * @returns {Promise<{thread_id:string, markdown:string, chars:number, filename:string, stats:object}>}
 */
export const exportConversation = (threadId) => httpGet(`${BASE}/${enc(threadId)}/export`);
