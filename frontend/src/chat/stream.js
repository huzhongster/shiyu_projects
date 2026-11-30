/**
 * 流式回合状态机 —— 把后端 13 种 SSE 事件折叠成「一个回合」的可渲染状态。
 *
 * 为什么要有这一层：SSE 是**事件流**，页面要的是**状态**。把「事件 → 状态」的
 * 折叠逻辑放在纯函数里，才能单测（`scripts/stream.test.mjs`），也才能保证
 * 「断开重连 / 中途取消 / 错误」三条异常路径与正常路径走同一套代码。
 *
 * 三条硬规则：
 * 1. **正文与错误分开**。`error` 事件只写 `turn.error`，绝不拼进 `answer`——
 *    否则用户复制走的历史记录里会混进「503 模型不可用」这种东西。
 * 2. **`step_id` 是唯一的步骤身份**。后端给 `tool_start` / `tool_end` 和增量
 *    `step` 帧都带同一个 `step_id`，按 id 合并；只有 `subagent_*` 没 id
 *    （并发同名子代理很常见），按「名字 + 先来先配」队列配对。
 * 3. **`message` 是权威正文**。`token` 只是过程稿，可能被 `reset:true` 撤回
 *    （模型先说一段旁白再正式回答）。收到 `message` 之后 `token` 一律忽略。
 */

let seq = 0;

/** 本地唯一 id（只用于 key，不参与后端交互） */
export const nextId = (prefix = 't') => `${prefix}${Date.now().toString(36)}${(seq += 1).toString(36)}`;

/** 新建一个空回合 */
export function createTurn({ question = '', threadId = '', attachments = [] } = {}) {
  const now = Date.now();
  return {
    id: nextId('turn'),
    question,
    threadId,
    attachments,
    /** 权威正文 */
    answer: '',
    /** 过程稿（可被 reset 撤回），渲染时 answer 优先，见 `visibleText()` */
    draft: '',
    /** 执行步骤（llm / tool / subagent），按到达顺序 */
    steps: [],
    usage: null,
    meta: null,
    /** 本轮生成的报告产物（PDF/Markdown），由 meta/done 注入 */
    artifacts: [],
    reportWarning: '',
    error: null,
    status: 'idle',            // idle | streaming | done | error | aborted
    startedAt: now,
    endedAt: 0,
    elapsedMs: 0,
    chars: 0,
    lastFrameAt: now,
    model: '',
  };
}

/** 当前应该显示的正文 */
export const visibleText = (turn) => turn.answer || turn.draft || '';

/** 回合是否还在跑（用于「连接保持中」判断） */
export const isLive = (turn) => turn.status === 'streaming' || turn.status === 'idle';

const findStep = (turn, id) => (id ? turn.steps.find((s) => s.id === id) : null);

/** 取最早一个未收口的同名子代理（并发同名时按先来先配） */
function takeOpenSubagent(turn, name) {
  return turn.steps.find((s) => s.kind === 'subagent' && s.name === name && s.state === 'running');
}

function makeStep(fields) {
  return {
    id: '',
    kind: 'tool',            // llm | tool | skill | subagent
    name: '',
    label: '',
    state: 'running',        // running | done | error
    args: '',
    preview: '',
    durationMs: null,
    atMs: 0,
    ...fields,
  };
}

/**
 * 合并一个事件到回合上（**原地修改并返回 turn**）。
 *
 * 原地改而不是返回新对象，是因为页面里 turn 一般放在 `reactive` 数组里，
 * 原地改能直接触发渲染，且流式 token 每秒几十次时不产生 GC 压力。
 *
 * @param {object} turn `createTurn()` 的产物
 * @param {{type:string}} ev 后端原始事件（已 JSON.parse）
 * @returns {object} 同一个 turn
 */
export function applyEvent(turn, ev) {
  if (!ev || typeof ev !== 'object') return turn;
  const type = ev.type;
  const at = Number(ev.at_ms) || 0;
  turn.lastFrameAt = Date.now();

  switch (type) {
    /* ── 生命周期 ────────────────────────────────────────── */
    case 'start': {
      turn.status = 'streaming';
      if (ev.thread_id) turn.threadId = ev.thread_id;
      if (ev.model) turn.model = ev.model;
      break;
    }

    case 'meta': {
      turn.meta = ev;
      if (Array.isArray(ev.artifacts) && ev.artifacts.length) {
        turn.artifacts = ev.artifacts;
      }
      if (ev.warning) turn.reportWarning = String(ev.warning);
      if (ev.thread_id) turn.threadId = ev.thread_id;
      if (ev.model) turn.model = ev.model;
      break;
    }

    case 'heartbeat': {
      // 只是保活，不改任何可见状态
      break;
    }

    /* ── 执行步骤 ────────────────────────────────────────── */
    case 'step': {
      const id = ev.step_id || '';
      if (!id) break;
      let step = findStep(turn, id);
      if (!step) {
        const kind = ev.kind === 'llm' ? 'llm' : 'tool';
        step = makeStep({ id, kind, atMs: at, label: ev.label || '' });
        turn.steps.push(step);
      } else {
        // 空字符串不覆盖已有值：后端增量帧常省略未变更字段
        if (ev.label) step.label = ev.label;
        if (ev.kind === 'llm') step.kind = 'llm';
      }
      if (ev.state === 'done' || ev.state === 'error') {
        step.state = ev.state === 'error' ? 'error' : 'done';
        if (ev.duration_ms != null) step.durationMs = ev.duration_ms;
      } else if (ev.state === 'running') {
        step.state = 'running';
      }
      break;
    }

    case 'tool_start': {
      const id = ev.step_id || nextId('step');
      const name = ev.name || 'tool';
      let step = findStep(turn, id);
      if (!step) {
        step = makeStep({
          id,
          kind: 'tool',
          name,
          atMs: at,
          args: ev.args || '',
          label: ev.args ? `${name}` : name,
        });
        turn.steps.push(step);
      } else {
        step.state = 'running';
        if (name) step.name = name;
        if (ev.args) step.args = ev.args;
      }
      break;
    }

    case 'tool_end': {
      const name = ev.name || 'tool';
      // 优先后端给的 step_id；缺失时按「同名未收口」兜底
      let step = findStep(turn, ev.step_id) || turn.steps.find((s) => s.name === name && s.state === 'running');
      if (!step) {
        step = makeStep({ id: ev.step_id || nextId('step'), kind: 'tool', name, atMs: at });
        turn.steps.push(step);
      }
      step.state = ev.ok === false ? 'error' : 'done';
      if (ev.preview) step.preview = ev.preview;
      if (ev.duration_ms != null) step.durationMs = ev.duration_ms;
      break;
    }

    case 'subagent_start': {
      const name = ev.name || 'subagent';
      turn.steps.push(
        makeStep({ id: nextId('sub'), kind: 'subagent', name, atMs: at, label: name }),
      );
      break;
    }

    case 'subagent_end': {
      const name = ev.name || 'subagent';
      const step = takeOpenSubagent(turn, name);
      if (step) {
        step.state = ev.ok === false ? 'error' : 'done';
        if (ev.duration_ms != null) step.durationMs = ev.duration_ms;
      }
      break;
    }

    /* ── 正文 ────────────────────────────────────────────── */
    case 'token': {
      if (turn.answer) break;          // message 已到，过程稿作废
      if (ev.reset) {
        turn.draft = '';
        break;
      }
      if (ev.text) turn.draft += ev.text;
      break;
    }

    case 'message': {
      if (typeof ev.text === 'string') {
        turn.answer = ev.text;
        turn.draft = '';               // 正式正文来了，旁白清掉
      }
      break;
    }

    /* ── 收尾 ────────────────────────────────────────────── */
    case 'usage': {
      turn.usage = {
        inputTokens: ev.input_tokens ?? null,
        outputTokens: ev.output_tokens ?? null,
        totalTokens: ev.total_tokens ?? null,
      };
      break;
    }

    case 'error': {
      turn.error = {
        code: ev.code ?? null,
        message: ev.message || '生成失败',
        hint: ev.hint || '',
        atMs: at,
      };
      turn.status = 'error';
      break;
    }

    case 'done': {
      turn.status = turn.error ? 'error' : 'done';
      turn.endedAt = Date.now();
      turn.elapsedMs = turn.endedAt - turn.startedAt;
      turn.chars = ev.chars ?? visibleText(turn).length;
      if (Array.isArray(ev.artifacts) && ev.artifacts.length) {
        turn.artifacts = ev.artifacts;
      }
      if (ev.report_warning) turn.reportWarning = String(ev.report_warning);
      break;
    }

    default:
      // 未知事件不报错：后端加事件不能把前端打崩
      break;
  }
  return turn;
}

/** 用户点「停止」：保留已生成内容，标记为 aborted（不是 error） */
export function abortTurn(turn) {
  if (!turn) return turn;
  turn.status = 'aborted';
  turn.endedAt = Date.now();
  turn.elapsedMs = turn.endedAt - turn.startedAt;
  turn.chars = visibleText(turn).length;
  for (const step of turn.steps) {
    if (step.state === 'running') step.state = 'error';
  }
  return turn;
}

/**
 * 把**持久化的轨迹**贴到**归档消息**上（打开历史会话时用）。
 *
 * 归档里的消息只有 `{role, content, ts}`，轨迹是另一份 `turns[]`。
 * 两边条数不一定相等（老会话没有轨迹），所以按「助手消息出现顺序」逐个配，
 * 配不上的消息就没有 `steps`——页面按「无执行过程」渲染，不要伪造。
 *
 * @param {Array<{role:string, content:string, ts?:string}>} messages
 * @param {Array<{question?:string, steps?:Array}>} turns
 * @returns {Array} 新数组，助手消息多一个 `trace`
 */
export function pairTrace(messages, turns) {
  const list = Array.isArray(turns) ? turns.slice() : [];
  let cursor = 0;
  return (messages || []).map((msg) => {
    if (msg.role !== 'assistant') return msg;
    const turn = list[cursor];
    cursor += 1;
    if (!turn || !Array.isArray(turn.steps)) return msg;
    return {
      ...msg,
      trace: {
        steps: turn.steps.map((s) => ({
          id: s.step_id || s.id || '',
          kind: s.kind || 'tool',
          name: s.name || '',
          label: s.label || '',
          state: s.state || 'done',
          args: s.args || '',
          preview: s.preview || '',
          durationMs: s.duration_ms ?? s.durationMs ?? null,
          atMs: s.at_ms ?? s.atMs ?? 0,
        })),
        usage: turn.usage || null,
        error: turn.error || null,
        elapsedMs: turn.elapsed_ms ?? null,
        chars: turn.chars ?? null,
        interrupted: !!turn.interrupted,
      },
    };
  });
}
