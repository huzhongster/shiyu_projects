/**
 * 智能问答的会话状态（`reactive` 单例，不引入 pinia）。
 *
 * 只有这里能改会话状态；页面组件只读它、调它的动作。好处是「切换会话 / 停止
 * 生成 / 刷新历史」三条路径的竞态全在一个地方处理（`reqSeq` 请求编号），不用
 * 每个组件各写一遍 abort 逻辑。
 *
 * 消息两种形态：
 * - 用户：`{ role:'user', id, text, files[], ts }`
 * - 助手：`createTurn()` 的产物 + `role:'ai'`（含 `steps/usage/error/status`）
 */
import { reactive } from 'vue';

import { streamChat } from '@/api/chat';
import { deleteConversation, getConversation, getConversationTrace, listConversations, renameConversation } from '@/api/conversations';
import { abortTurn, applyEvent, createTurn, pairTrace, visibleText } from '@/chat/stream';
import { attachmentRef, normalizeAttachment } from '@/utils/attachment';

/** 本地新会话 id：后端接受任意字符串，用时间戳+随机后缀即可 */
function newThreadId() {
  const uuid = globalThis.crypto?.randomUUID?.();
  return uuid ? `ask-${uuid}` : `ask-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

export const chat = reactive({
  /** 当前会话 id（新会话在发第一句前就已生成，它会进 URL） */
  threadId: '',
  /** 消息列表 */
  msgs: [],
  /** 是否正在生成 */
  sending: false,
  /** 历史会话列表 */
  sessions: [],
  sessionsLoading: false,
  /** 加载历史消息中 */
  loading: false,
  /** 页面级错误（历史加载失败用，对话本身的错误在 turn.error 上） */
  error: null,
  /** 最近一次连到帧的时间，用于「连接保持中」 */
  lastFrameAt: 0,
});

/** 递增的请求编号：切会话 / 停止 / 重发都会让旧流作废 */
let reqSeq = 0;
let controller = null;

/**
 * 本地新建、服务端还没落库的会话 id。
 * 会话行是随第一次发问才写进库的，所以此时 GET /conversations/<id> 必然 404。
 * 记一份清单，切回这类会话时直接在本地清空，不去换一个没有意义的报错。
 */
const unsaved = new Set();

const historyOf = () =>
  chat.msgs
    .filter((m) => !m.streaming && (m.role === 'user' ? (m.text || (m.files || []).length) : visibleText(m)))
    .slice(-6)
    .map((m) => ({
      role: m.role === 'user' ? 'user' : 'assistant',
      content: m.role === 'user'
        ? (m.text || (m.files?.length ? '请分析我上传的附件' : ''))
        : visibleText(m),
    }));

/** 开一个新会话（清空当前视图） */
export function newThread() {
  if (controller) controller.abort();
  reqSeq += 1;
  controller = null;
  chat.threadId = newThreadId();
  chat.msgs = [];
  chat.sending = false;
  chat.error = null;
  unsaved.add(chat.threadId);
  return chat.threadId;
}

/** 停止生成：保留已产出的内容，状态标为「已停止」 */
export function stop() {
  if (controller) {
    controller.abort();
    controller = null;
  }
  reqSeq += 1;
  const last = chat.msgs[chat.msgs.length - 1];
  if (last && last.role === 'ai' && last.status === 'streaming') abortTurn(last);
  chat.sending = false;
}

/**
 * 发一句话。
 * @param {string} question
 * @param {{attachments?:string[], files?:object[]}} [opts]
 *   `attachments` 是发给后端的 file_id/stored_name；`files` 是展示用 DTO
 */
export async function send(question, { attachments = [], files = [] } = {}) {
  const text = String(question || '').trim();
  const filesNorm = (Array.isArray(files) && files.length ? files : attachments)
    .map(normalizeAttachment)
    .filter(Boolean);
  const refs = attachments.length
    ? attachments
        .map((item) => (typeof item === 'string' ? item : attachmentRef(item)))
        .filter(Boolean)
    : filesNorm.map(attachmentRef).filter(Boolean);
  // 只发附件也允许：Composer 已补默认问句，这里再兜一层
  if ((!text && !refs.length) || chat.sending) return;
  const questionText = text || '请分析我上传的附件';

  if (!chat.threadId) newThread();
  const seq = (reqSeq += 1);
  // 这句话一发出去后端就会建会话行，之后它就是一个正常的历史会话了。
  unsaved.delete(chat.threadId);

  chat.msgs.push({
    role: 'user',
    id: `u${Date.now().toString(36)}`,
    text: questionText,
    files: filesNorm,
    ts: new Date().toISOString(),
  });

  const turn = createTurn({ question: questionText, threadId: chat.threadId, attachments: refs });
  turn.role = 'ai';
  turn.status = 'streaming';
  turn.threadId = chat.threadId;
  const live = reactive(turn);
  chat.msgs.push(live);
  chat.sending = true;
  chat.error = null;
  chat.lastFrameAt = Date.now();

  controller = new AbortController();
  const ctrl = controller;
  try {
    await streamChat({
      message: questionText,
      threadId: chat.threadId,
      history: historyOf(),
      attachments: refs,
      signal: ctrl.signal,
      onEvent: (ev) => {
        if (seq !== reqSeq) return;          // 旧流：丢弃，绝不写进当前会话
        applyEvent(live, ev);
        chat.lastFrameAt = Date.now();
        // 后端会在 start / meta 里回它的 thread_id，以它为准（可能被规范化）
        if (live.threadId && live.threadId !== chat.threadId) chat.threadId = live.threadId;
      },
    });
  } catch (err) {
    if (seq !== reqSeq) return;
    // 取消有两条路径：fetch 还没返回时 http.js 抛 ApiError('请求已取消')，
    // 已经开流时 reader 抛 AbortError。都不该显示成「生成失败」。
    if (ctrl.signal.aborted || err?.name === 'AbortError') {
      abortTurn(live);
    } else {
      live.status = 'error';
      live.error = {
        code: err?.code ?? null,
        message: err?.message || '生成失败',
        hint: err?.hint || '',
      };
      live.endedAt = Date.now();
      live.elapsedMs = live.endedAt - live.startedAt;
    }
  } finally {
    if (seq === reqSeq) chat.sending = false;
    if (controller === ctrl) controller = null;
    refreshSessions();
  }
}

/** 刷新历史会话列表（失败不打断对话，只在列表区提示） */
export async function refreshSessions(limit = 50) {
  chat.sessionsLoading = true;
  try {
    const data = await listConversations({ limit });
    // `/conversations` 的 data 直接是数组（分页信息在 meta 里），这里同时兼容
    // 将来可能改成 `{items:[…]}` 的形态，避免又一次「列表永远为空」。
    chat.sessions = Array.isArray(data) ? data : (Array.isArray(data?.items) ? data.items : []);
  } catch {
    // 历史列表是辅助信息，拿不到不影响提问
  } finally {
    chat.sessionsLoading = false;
  }
}

/**
 * 打开历史会话：读消息 + 读轨迹，然后把轨迹贴回对应答复。
 * 老会话没有轨迹就只显示正文 —— 不伪造「执行过程」。
 */
export async function openThread(threadId) {
  if (!threadId) return;
  if (chat.threadId === threadId && chat.msgs.length) return;
  if (unsaved.has(threadId)) {
    // 还没说过话的会话：服务端没有这条记录，本地清空即可（别去请求一个 404）。
    if (controller) controller.abort();
    reqSeq += 1;
    controller = null;
    chat.threadId = threadId;
    chat.msgs = [];
    chat.error = null;
    chat.loading = false;
    chat.sending = false;
    return;
  }
  if (controller) {
    controller.abort();
    controller = null;
  }
  const seq = (reqSeq += 1);
  chat.threadId = threadId;
  chat.loading = true;
  chat.error = null;
  chat.msgs = [];
  chat.sending = false;

  try {
    const detail = await getConversation(threadId, { limit: 500 });
    if (seq !== reqSeq) return;
    let turns = [];
    try {
      const traced = await getConversationTrace(threadId, { limit: 200 });
      turns = Array.isArray(traced?.turns) ? traced.turns : [];
    } catch {
      turns = [];                              // 轨迹接口失败：降级为「无执行过程」
    }
    if (seq !== reqSeq) return;

    const messages = Array.isArray(detail?.messages) ? detail.messages : [];
    const paired = pairTrace(messages, turns);

    chat.msgs = paired.map((m, i) => {
      if (m.role === 'user') {
        return {
          role: 'user',
          id: `h${i}`,
          text: m.content || '',
          files: Array.isArray(m.extras?.attachments)
            ? m.extras.attachments.map(normalizeAttachment).filter(Boolean)
            : [],
          ts: m.ts || '',
        };
      }
      return {
        role: 'ai',
        id: `h${i}`,
        answer: m.content || '',
        draft: '',
        artifacts: Array.isArray(m.extras?.artifacts) ? m.extras.artifacts : [],
        reportWarning: m.extras?.report_warning || '',
        steps: (m.trace?.steps || []).map((s) => ({
          id: s.id,
          kind: s.kind,
          name: s.name,
          label: s.label,
          state: s.state,
          args: s.args,
          preview: s.preview,
          durationMs: s.durationMs,
          atMs: s.atMs,
        })),
        usage: (m.trace?.usage && {
          inputTokens: m.trace.usage.input_tokens ?? null,
          outputTokens: m.trace.usage.output_tokens ?? null,
          totalTokens: m.trace.usage.total_tokens ?? null,
        }) || null,
        error: null,
        failed: !!m.failed,
        status: m.trace?.interrupted ? 'aborted' : 'done',
        elapsedMs: m.trace?.elapsedMs || 0,
        chars: m.trace?.chars || (m.content || '').length,
        startedAt: 0,
        lastFrameAt: 0,
        model: '',
        threadId,
      };
    });
  } catch (err) {
    if (seq !== reqSeq) return;
    if (err?.status === 404 || err?.code === 404) {
      // 刷新页面后清单丢了，但「会话不存在」依然只意味着它还没开始，不是故障。
      unsaved.add(threadId);
      chat.threadId = threadId;
      chat.msgs = [];
      chat.error = null;
    } else {
      chat.error = { message: err?.message || '会话加载失败', hint: err?.hint || '', code: err?.code ?? null };
    }
  } finally {
    if (seq === reqSeq) chat.loading = false;
  }
}

/** 重命名（成功后就地更新列表，不整表重拉） */
export async function rename(threadId, title) {
  const out = await renameConversation(threadId, title);
  const row = chat.sessions.find((s) => s.thread_id === threadId);
  if (row) {
    row.title = title;
    row.title_source = 'user';
  }
  return out;
}

/** 删除会话；删的是当前会话就清空视图 */
export async function remove(threadId) {
  const out = await deleteConversation(threadId);
  chat.sessions = chat.sessions.filter((s) => s.thread_id !== threadId);
  if (chat.threadId === threadId) newThread();
  return out;
}

/** 供模板读取正文（助手消息） */
export const textOf = (msg) => (msg.role === 'user' ? msg.text : visibleText(msg));
