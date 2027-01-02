/**
 * 智能问答的会话状态（模块级单例，不引入 Pinia）。
 *
 * 为什么不用 Pinia：整个应用只有这一处需要跨组件共享状态（页面 + 全局侧栏的
 * 历史列表），再引一个状态库只为 10 个字段不划算。`reactive` 单例 + 具名函数
 * 导出，测试里 `import` 进来直接调，不需要 `setActivePinia`。
 *
 * 三条约束：
 * 1. **一次只跑一条流**：`reqSeq` 自增，旧请求的回调一律丢弃（用户连点发送 /
 *    切换会话时不会串台）。
 * 2. **停止 = aborted，不是 error**：`AbortError` 走 `abortTurn`，界面显示
 *    「已停止生成」，已产出的正文保留。
 * 3. **历史会话只读**：`openThread()` 把归档消息折叠成与实时流**同构**的
 *    `turn` 对象，视图层因此只需要一套渲染代码。
 */
import { reactive } from 'vue';

import {
  askQuestionStream,
  getConversations,
  getConversation,
  listReports,
  renameConversation,
  deleteConversation,
} from '@/api';
import {
  abortTurn,
  applyEvent,
  createTurn,
  nextId,
  normalizeSteps,
  visibleText,
} from '@/chat/stream';

/** 页面 / 侧栏共享的响应式状态 */
export const chat = reactive({
  /** 当前会话 id（问第一个问题时才真正创建，避免侧栏出现空会话） */
  threadId: '',
  /** 消息流：`{role:'user'|'ai', ...}`，ai 项就是一个 `createTurn()` 对象 */
  msgs: [],
  /** 是否有一条流在跑 */
  sending: false,
  /** 历史会话列表 */
  sessions: [],
  sessionsLoading: false,
  /** 正在拉取某个历史会话 */
  loading: false,
  /** 会话级错误（拉列表 / 拉详情失败），与单轮 `turn.error` 区分 */
  error: '',
  /** 最后收到 SSE 帧的时间戳（页面据此判断「卡住」） */
  lastFrameAt: 0,
});

/** 请求序号：只有最新一次请求的回调才允许改状态 */
let reqSeq = 0;
/** 当前流的取消控制器 */
let controller = null;

/** 生成会话 id（后端接受任意字符串，`crypto.randomUUID` 不可用时退化为时间戳） */
export function newThreadId() {
  const uuid =
    typeof crypto !== 'undefined' && crypto.randomUUID
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `ask-${uuid}`;
}

/** 最近 6 条已完成消息 → 后端 `history` 参数（模型据此做多轮追问） */
function historyOf() {
  return chat.msgs
    .filter((m) => (m.role === 'ai' ? m.status !== 'streaming' && m.status !== 'idle' : true))
    .slice(-6)
    .map((m) => ({
      role: m.role === 'ai' ? 'assistant' : 'user',
      content: m.role === 'ai' ? visibleText(m) : String(m.text || ''),
    }))
    .filter((m) => m.content);
}

/** 后端 dto → 附件 chip（保留 upload 阶段的预览图） */
function filesOf(list) {
  return (Array.isArray(list) ? list : []).map((a) => ({
    id: (a && (a.attachmentId || a.id)) || '',
    name: (a && a.name) || '',
    kind: (a && a.kind) || 'document',
    bytes: Number((a && (a.bytes ?? a.size)) || 0),
    status: (a && a.status) || 'ready',
    error: (a && a.error) || '',
    previewUrl: (a && a.previewUrl) || '',
  }));
}

/** 归档消息 → 消息对象（助手消息折叠成 turn 结构，视图层无需分支） */
function toMessage(row) {
  if ((row.role || '') === 'user') {
    return {
      id: `u-${row.id}`,
      role: 'user',
      text: row.content || '',
      files: filesOf(row.attachments),
      ts: row.createdAt || '',
    };
  }
  const turn = createTurn({ threadId: chat.threadId });
  const artifacts = Array.isArray(row.artifacts) ? row.artifacts : [];
  return {
    ...turn,
    id: `a-${row.id}`,
    messageId: row.id,
    role: 'ai',
    answer: row.content || '',
    draft: '',
    status: 'done',
    steps: normalizeSteps(row.trace),
    artifacts: artifacts.filter((a) => (a && a.kind) !== 'chart'),
    charts: artifacts.filter((a) => a && a.kind === 'chart'),
    usage: row.usage || null,
    elapsedMs: Number(row.elapsedMs) || 0,
    chars: (row.content || '').length,
    createdAt: row.createdAt || '',
    feedback: row.feedback,
    feedbackNote: row.feedbackNote || '',
    startedAt: 0,
    endedAt: 0,
  };
}

/** 报告 dto → 报告卡片用的 artifact */
function artifactOfReport(item) {
  return {
    id: `report-${item.id}`,
    reportId: item.id,
    name: item.title,
    title: item.title,
    ext: 'md',
    kind: 'md',
    size: Number(item.size) || 0,
    is_primary: true,
    status: 'ready',
    createdAt: item.createdAt,
  };
}

/** 清空当前会话（新建对话） */
export function newThread() {
  stop();
  reqSeq += 1;
  chat.threadId = '';
  chat.msgs = [];
  chat.error = '';
  chat.loading = false;
}

/** 停止当前流（保留已产出内容） */
export function stop() {
  if (controller) {
    try {
      controller.abort();
    } catch {
      /* 已结束 */
    }
    controller = null;
  }
  chat.sending = false;
}

/**
 * 发送一个问题。
 *
 * @param {string} question 用户问题
 * @param {{attachments?: string[], files?: object[]}} [opts]
 *   `attachments` 是上传接口返回的 id 列表（后端据此解析附件正文），
 *   `files` 是本地 chip 快照（只用于渲染用户气泡）。
 */
export async function send(question, { attachments = [], files = [] } = {}) {
  const text = String(question || '').trim();
  if (!text || chat.sending) return;

  const history = historyOf();
  if (!chat.threadId) chat.threadId = newThreadId();
  const threadId = chat.threadId;

  chat.error = '';
  chat.msgs.push({
    id: nextId('msg'),
    role: 'user',
    text,
    files: filesOf(files),
    ts: new Date().toISOString(),
  });

  const turn = reactive(createTurn({ question: text, threadId, attachments }));
  turn.role = 'ai';
  chat.msgs.push(turn);
  chat.sending = true;
  chat.lastFrameAt = Date.now();

  const seq = (reqSeq += 1);
  controller = new AbortController();
  const signal = controller.signal;

  try {
    await askQuestionStream(
      {
        question: text,
        thread_id: threadId,
        history: history.length ? history : null,
        attachments: attachments.length ? attachments : null,
      },
      {
        signal,
        onEvent: (ev) => {
          if (seq !== reqSeq) return; // 已被新请求取代
          applyEvent(turn, ev);
          chat.lastFrameAt = Date.now();
          if (ev && ev.type === 'start' && ev.thread_id) chat.threadId = ev.thread_id;
        },
      },
    );
  } catch (e) {
    if (seq !== reqSeq) return;
    // 超时和用户停止是两回事：httpStream 把超时转成 ApiError(code=timeout*),
    // 用户点停止仍是 AbortError。UI 要给不同文案，不能都显示「已停止生成」。
    const timedOut = !!(e && (e.code === 'timeout' || e.code === 'timeout_idle'));
    const aborted =
      signal.aborted ||
      (e && e.name === 'AbortError') ||
      (e && typeof e.message === 'string' && e.message.includes('已取消'));
    abortTurn(turn, { reason: timedOut ? 'timeout' : 'aborted' });
    if (timedOut) {
      turn.timeoutKind = (e && e.code) || '';
    } else if (!aborted) {
      turn.error = {
        code: (e && e.code) || null,
        message: (e && e.message) || '请求失败',
        hint: (e && e.hint) || '',
        atMs: 0,
      };
      turn.status = 'error';
    }
  } finally {
    if (seq === reqSeq) {
      chat.sending = false;
      if (turn.status === 'idle' || turn.status === 'streaming') turn.status = 'done';
      if (!turn.endedAt) {
        turn.endedAt = Date.now();
        turn.elapsedMs = turn.endedAt - turn.startedAt;
        turn.chars = visibleText(turn).length;
      }
      refreshSessions().catch(() => {});
    }
    if (controller && signal === controller.signal) controller = null;
  }
}

/** 拉历史会话列表（侧栏）。后端返回 `{items,total}`，也兼容裸数组。 */
export async function refreshSessions(limit = 50) {
  chat.sessionsLoading = true;
  chat.error = '';
  try {
    const data = await getConversations({ page: 1, page_size: limit });
    const items = Array.isArray(data) ? data : (data && data.items) || [];
    chat.sessions = items;
    return items;
  } catch (e) {
    chat.error = (e && e.message) || '会话列表加载失败';
    return [];
  } finally {
    chat.sessionsLoading = false;
  }
}

/**
 * 打开一个历史会话。
 *
 * 本地刚创建、后端还没归档的会话（流刚断）直接显示「空会话」，
 * 不去打后端（否则会拿到 404，控制台一片红）。
 */
export async function openThread(threadId) {
  const tid = String(threadId || '').trim();
  if (!tid) {
    newThread();
    return;
  }
  if (tid === chat.threadId && chat.msgs.length && !chat.error) return;
  stop();
  const seq = (reqSeq += 1);
  chat.threadId = tid;
  chat.error = '';
  chat.loading = true;
  try {
    const data = await getConversation(tid, { limit: 200 });
    if (seq !== reqSeq) return;
    const rows = (data && data.messages) || [];
    chat.msgs = rows.map(toMessage);

    // 历史报告：报告表按 thread_id 关联，挂到最后一个助手气泡上
    try {
      const reps = await listReports({ thread_id: tid, page_size: 20 });
      if (seq !== reqSeq) return;
      const items = (reps && reps.items) || [];
      // 新消息已按行持久化 artifacts；只有旧会话（没有任何行级产物）才回退到
      // “把整条线程的报告挂到最后一条助手消息”，避免图表/报告串轮。
      const hasPerMessageArtifacts = chat.msgs.some(
        (m) => (m.artifacts && m.artifacts.length) || (m.charts && m.charts.length),
      );
      if (items.length && !hasPerMessageArtifacts) {
        for (let i = chat.msgs.length - 1; i >= 0; i -= 1) {
          if (chat.msgs[i].role === 'ai') {
            chat.msgs[i].artifacts = items.map(artifactOfReport);
            break;
          }
        }
      }
    } catch {
      /* 报告列表失败不影响会话回放 */
    }
  } catch (e) {
    if (seq !== reqSeq) return;
    const missing = e && (e.status === 404 || e.code === 'NOT_FOUND');
    chat.msgs = [];
    chat.error = missing ? '会话不存在或已删除' : (e && e.message) || '会话加载失败';
  } finally {
    if (seq === reqSeq) chat.loading = false;
  }
}

/** 重命名（侧栏内联编辑） */
export async function rename(threadId, title) {
  const tid = String(threadId || '').trim();
  const text = String(title || '').trim();
  if (!tid || !text) return false;
  try {
    await renameConversation(tid, text);
    const hit = chat.sessions.find((s) => s.threadId === tid);
    if (hit) hit.title = text;
    return true;
  } catch (e) {
    chat.error = (e && e.message) || '重命名失败';
    return false;
  }
}

/** 删除会话（连带消息） */
export async function remove(threadId) {
  const tid = String(threadId || '').trim();
  if (!tid) return false;
  try {
    await deleteConversation(tid, { hard: 1 });
    chat.sessions = chat.sessions.filter((s) => s.threadId !== tid);
    if (chat.threadId === tid) newThread();
    return true;
  } catch (e) {
    chat.error = (e && e.message) || '删除失败';
    return false;
  }
}

/** 最后一条助手消息 id（反馈接口缺省用，前端显式传更稳） */
export function lastAssistantId() {
  for (let i = chat.msgs.length - 1; i >= 0; i -= 1) {
    if (chat.msgs[i].role === 'ai') return chat.msgs[i].messageId || null;
  }
  return null;
}

/** 会话标题：侧栏里有就用侧栏的，否则用首问 / 首个文件名 */
export function textOf(msg) {
  return msg && msg.role === 'ai' ? visibleText(msg) : String((msg && msg.text) || '');
}
