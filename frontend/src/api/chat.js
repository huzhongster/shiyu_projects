/**
 * 智能问答的传输层 —— **不做任何事件转换**。
 *
 * 后端 `POST /chat/stream` 发 13 类 SSE 事件（见 `core/chat_runtime.EventType`）：
 * `start / step / token / tool_start / tool_end / subagent_start / subagent_end /
 *  usage / message / error / done / heartbeat / meta`。
 *
 * 上一版在这里把事件「降维」成另一套名字（status/log/full_text…），结果：
 * - `step` 的 `step_id` 丢了 → 前端无法把「开始」和「结束」合成一行，
 *   执行过程面板只能靠猜；
 * - `usage`、`heartbeat`、`meta` 被丢弃 → 用量与「连接保持中」都做不出来；
 * - `error` 的 `hint` 被逗号拼进 message → 错误详情和正文混在一起。
 *
 * 现在原样转交，状态的合并交给 `src/chat/stream.js` 的纯函数 reducer。
 */
import { httpGet, httpPost, httpStream } from './http';

/** 一轮问答可能要跑 1~3 分钟（多子代理 + 多轮工具） */
export const CHAT_TIMEOUT = 180000;

/**
 * 流式提问。
 *
 * @param {object} payload
 * @param {string} payload.message      用户输入（必填）
 * @param {string} [payload.threadId]   会话 id，同 id 续聊
 * @param {Array<{role:string,content:string}>} [payload.history] 额外历史（一般不用传）
 * @param {string[]} [payload.attachments] 已上传附件的 stored_name
 * @param {(ev:object)=>void} [payload.onEvent] 收到**原始**事件时回调
 * @param {AbortSignal} [payload.signal]
 * @param {number} [payload.timeout]
 */
export function streamChat({
  message,
  threadId = 'default',
  history = [],
  attachments = [],
  onEvent,
  signal,
  timeout,
} = {}) {
  return httpStream(
    '/chat/stream',
    {
      message: message || '',
      thread_id: threadId || 'default',
      history: Array.isArray(history) ? history : [],
      attachments: Array.isArray(attachments) ? attachments : [],
    },
    {
      timeout: timeout || CHAT_TIMEOUT,
      signal,
      onEvent: (ev) => {
        if (onEvent && ev && typeof ev === 'object') onEvent(ev);
      },
    },
  );
}

/**
 * 非流式提问（调试 / 兜底）。
 * @returns {Promise<{text:string, thread_id:string, usage:object, elapsed_ms:number, attachments:string[]}>}
 */
export function chatOnce({ message, threadId = 'default', history = [], attachments = [] } = {}) {
  return httpPost(
    '/chat',
    {
      message: message || '',
      thread_id: threadId || 'default',
      history: Array.isArray(history) ? history : [],
      attachments: Array.isArray(attachments) ? attachments : [],
    },
    { timeout: CHAT_TIMEOUT },
  );
}

/** 对话子服务状态：`{ready, model, error, sessions}` */
export const getChatHealth = () => httpGet('/chat/health');

/** 早期极简会话接口（裸对象，无信封）。新代码请用 `conversations.js`。 */
export const getChatSessions = (limit = 50) => httpGet('/chat/sessions', { limit });
export const getChatSession = (threadId, limit = 200) =>
  httpGet('/chat/sessions/' + encodeURIComponent(threadId), { limit });
