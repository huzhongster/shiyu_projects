/**
 * 流式回合状态机单测：node --test scripts/stream.test.mjs
 *
 * 这一层是「事件流 → 页面状态」的唯一折叠点，错了就是整页错：
 *   - `token reset` 不认 → 模型撤回的旁白留在正文里；
 *   - `message` 不权威 → 正式回答被后到的半句 token 覆盖；
 *   - 同名并发工具/子代理配错 → 执行过程里 A 的结果挂到 B 头上。
 * 所以每条硬规则都单独钉一个用例。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  abortTurn,
  applyEvent,
  createTurn,
  isLive,
  nextId,
  normalizeSteps,
  pairTrace,
  visibleText,
} from '../src/chat/stream.js';

/** 一次喂多个事件，返回同一个 turn */
function feed(turn, events) {
  for (const ev of events) applyEvent(turn, ev);
  return turn;
}

test('nextId：前缀可定制，连续调用不重复', () => {
  const a = nextId('x');
  const b = nextId('x');
  assert.match(a, /^x/);
  assert.notEqual(a, b);
});

test('createTurn：初始为 idle，正文/步骤/产物都为空', () => {
  const t = createTurn({ question: '面漆色差怎么查', threadId: 'ask-1', attachments: ['a1'] });
  assert.equal(t.status, 'idle');
  assert.equal(t.question, '面漆色差怎么查');
  assert.equal(t.threadId, 'ask-1');
  assert.deepEqual(t.attachments, ['a1']);
  assert.deepEqual(t.steps, []);
  assert.deepEqual(t.artifacts, []);
  assert.deepEqual(t.charts, []);
  assert.equal(visibleText(t), '');
  assert.equal(isLive(t), true);
  assert.ok(t.id);
});

test('start / meta：写回 thread_id、model，并把产物与告警落位', () => {
  const t = createTurn();
  feed(t, [{ type: 'start', thread_id: 'ask-9', model: 'deepseek-v4-flash' }]);
  assert.equal(t.status, 'streaming');
  assert.equal(t.threadId, 'ask-9');
  assert.equal(t.model, 'deepseek-v4-flash');

  feed(t, [
    {
      type: 'meta',
      artifacts: [{ id: 'rep_1', name: 'a.md', path: 'log/reports/a.md', is_primary: true }],
      warning: '报告未生成',
    },
  ]);
  assert.equal(t.artifacts.length, 1);
  assert.equal(t.artifacts[0].name, 'a.md');
  assert.equal(t.reportWarning, '报告未生成');
});

test('charts：tool_end 先到、meta/done 重复携带时按 id 合并，不重复渲染', () => {
  const t = createTurn();
  const base = {
    id: 'chart_1', kind: 'chart', title: 'EAU102 轴承温度',
    query: { entity: 'd_eau102', param: 'bearing_temp_c', start: 'a', end: 'b', methods: ['drift'], runState: 1 },
  };
  feed(t, [{ type: 'start' }, { type: 'tool_end', name: 'render_ts_chart', charts: [base] }]);
  assert.equal(t.charts.length, 1);
  assert.equal(t.charts[0].id, 'chart_1');

  feed(t, [{ type: 'meta', charts: [{ ...base, title: 'EAU102 轴承温度 · 7 天' }] }]);
  assert.equal(t.charts.length, 1, '同一 chart id 不能重复');
  assert.equal(t.charts[0].title, 'EAU102 轴承温度 · 7 天', 'meta 的完整元数据应覆盖标题');
  feed(t, [{ type: 'done', charts: [base] }]);
  assert.equal(t.charts.length, 1, 'done 重复携带同一 chart 不能重复');
});

test('token：累加过程稿；reset 撤回；message 到达后 token 一律忽略', () => {
  const t = createTurn();
  feed(t, [{ type: 'start' }]);
  feed(t, [{ type: 'token', text: '先说明一下' }]);
  assert.equal(visibleText(t), '先说明一下');

  // 模型改主意，撤回刚才那段旁白
  feed(t, [{ type: 'token', reset: true }]);
  assert.equal(visibleText(t), '');

  feed(t, [{ type: 'token', text: '结论：' }, { type: 'token', text: 'ΔE 偏高' }]);
  assert.equal(visibleText(t), '结论：ΔE 偏高');

  // 正式正文是权威版本，过程稿清空
  feed(t, [{ type: 'message', text: '正式回答（含表格）' }]);
  assert.equal(t.answer, '正式回答（含表格）');
  assert.equal(t.draft, '');
  assert.equal(visibleText(t), '正式回答（含表格）');

  // 迟到的 token 不能把正式正文改坏
  feed(t, [{ type: 'token', text: '……' }]);
  assert.equal(visibleText(t), '正式回答（含表格）');
});

test('tool_start / tool_end：按 step_id 合并，成功与失败分别落 done / error', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'tool_start', step_id: 's1', name: 'query_mysql', args: '{"sql":"select 1"}' },
  ]);
  assert.equal(t.steps.length, 1);
  assert.equal(t.steps[0].name, 'query_mysql');
  assert.equal(t.steps[0].state, 'running');

  feed(t, [{ type: 'tool_end', step_id: 's1', name: 'query_mysql', preview: '3 行', duration_ms: 42 }]);
  assert.equal(t.steps.length, 1, '同一个 step_id 不能新增一步');
  assert.equal(t.steps[0].state, 'done');
  assert.equal(t.steps[0].preview, '3 行');
  assert.equal(t.steps[0].durationMs, 42);

  feed(t, [{ type: 'tool_start', step_id: 's2', name: 'query_neo4j' }]);
  feed(t, [{ type: 'tool_end', step_id: 's2', name: 'query_neo4j', ok: false, preview: '超时' }]);
  assert.equal(t.steps[1].state, 'error');
});

test('tool_end 缺 step_id 时按「同名未收口」兜底，且能配两次并发同名调用', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'tool_start', step_id: 'p1', name: 'query_tdengine' },
    { type: 'tool_start', step_id: 'p2', name: 'query_tdengine' },
    // 后端没给 step_id：第一条 end 必须收掉第一条 start
    { type: 'tool_end', name: 'query_tdengine', preview: '第一次' },
    { type: 'tool_end', name: 'query_tdengine', preview: '第二次' },
  ]);
  assert.equal(t.steps.length, 2);
  assert.equal(t.steps[0].state, 'done');
  assert.equal(t.steps[0].preview, '第一次');
  assert.equal(t.steps[1].state, 'done');
  assert.equal(t.steps[1].preview, '第二次');
});

test('subagent：同名并发按先来先配（FIFO），不会把结果显示串行', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'subagent_start', name: 'asset_supply_analyst' },
    { type: 'subagent_start', name: 'asset_supply_analyst' },
  ]);
  assert.equal(t.steps.length, 2);
  assert.ok(t.steps.every((s) => s.kind === 'subagent' && s.state === 'running'));

  feed(t, [{ type: 'subagent_end', name: 'asset_supply_analyst', duration_ms: 1000 }]);
  assert.equal(t.steps[0].state, 'done');
  assert.equal(t.steps[0].durationMs, 1000);
  assert.equal(t.steps[1].state, 'running', '第二个还在跑');

  feed(t, [{ type: 'subagent_end', name: 'asset_supply_analyst', ok: false, duration_ms: 3000 }]);
  assert.equal(t.steps[1].state, 'error');
});

test('step：增量帧不会用空串覆盖已有 label，done 才写 duration', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'step', step_id: 'l1', kind: 'llm', label: '第 1 次推理', state: 'running' },
  ]);
  feed(t, [{ type: 'step', step_id: 'l1', label: '', state: 'running' }]);
  assert.equal(t.steps[0].label, '第 1 次推理');
  assert.equal(t.steps[0].durationMs, null);

  feed(t, [{ type: 'step', step_id: 'l1', kind: 'llm', state: 'done', duration_ms: 1234 }]);
  assert.equal(t.steps[0].state, 'done');
  assert.equal(t.steps[0].durationMs, 1234);
});

test('usage / done：token 用量与耗时、字数落位，状态收口', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'message', text: '答案正文' },
    { type: 'usage', input_tokens: 120, output_tokens: 80, total_tokens: 200 },
    { type: 'done', chars: 4 },
  ]);
  assert.deepEqual(t.usage, { inputTokens: 120, outputTokens: 80, totalTokens: 200 });
  assert.equal(t.status, 'done');
  assert.equal(t.chars, 4);
  assert.ok(t.elapsedMs >= 0);
  assert.equal(isLive(t), false);
});

test('error：只写 error 块，绝不拼进正文；随后 done 仍保持 error 状态', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'token', text: '已经产出的半段' },
    { type: 'error', code: 'LLM_UNAVAILABLE', message: '模型暂不可用', hint: '稍后重试' },
  ]);
  assert.equal(visibleText(t), '已经产出的半段');
  assert.equal(t.error.code, 'LLM_UNAVAILABLE');
  assert.equal(t.error.message, '模型暂不可用');
  assert.equal(t.error.hint, '稍后重试');
  assert.equal(t.status, 'error');

  feed(t, [{ type: 'done' }]);
  assert.equal(t.status, 'error', 'error 之后再收到 done 不能把状态洗白');
});

test('未知事件不抛错，也不改状态（后端加事件不能打崩前端）', () => {
  const t = createTurn();
  feed(t, [{ type: 'start' }, null, { type: 'brand_new_event', foo: 1 }]);
  assert.equal(t.status, 'streaming');
  assert.deepEqual(t.steps, []);
});

test('abortTurn：保留已产出正文，未收口的步骤标 error', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'token', text: '半截回答' },
    { type: 'tool_start', step_id: 's1', name: 'query_mysql' },
  ]);
  abortTurn(t);
  assert.equal(t.status, 'aborted');
  assert.equal(t.timedOut, false);
  assert.equal(visibleText(t), '半截回答');
  assert.equal(t.steps[0].state, 'error');
  assert.equal(t.chars, 4);
  assert.equal(isLive(t), false);
});

test('abortTurn：超时收口用 timeout 状态，与用户停止区分', () => {
  const t = createTurn();
  feed(t, [
    { type: 'start' },
    { type: 'token', text: '超时前的回答' },
    { type: 'tool_start', step_id: 's1', name: 'query_mysql' },
  ]);
  abortTurn(t, { reason: 'timeout' });
  assert.equal(t.status, 'timeout');
  assert.equal(t.timedOut, true);
  assert.equal(visibleText(t), '超时前的回答');
  assert.equal(t.steps[0].state, 'error');
  assert.equal(isLive(t), false);
});

test('normalizeSteps：后端快照的 snake_case 映射成页面用的 camelCase', () => {
  const steps = normalizeSteps([
    {
      step_id: 's1',
      kind: 'tool',
      name: 'query_mysql',
      label: '查询批次',
      state: 'done',
      args: '{"a":1}',
      preview: '2 行',
      start_ms: 120,
      duration_ms: 340,
    },
  ]);
  assert.deepEqual(steps[0], {
    id: 's1',
    kind: 'tool',
    name: 'query_mysql',
    label: '查询批次',
    state: 'done',
    args: '{"a":1}',
    preview: '2 行',
    atMs: 120,
    durationMs: 340,
  });
  // 缺字段的脏数据也要能渲染
  const dirty = normalizeSteps([{ id: 'x' }]);
  assert.equal(dirty[0].id, 'x');
  assert.equal(dirty[0].kind, 'tool');
  assert.equal(dirty[0].state, 'done');
  assert.deepEqual(normalizeSteps(null), []);
});

test('pairTrace：按序把本地回合的步骤补到历史助手消息上', () => {
  const messages = [
    { role: 'user', content: 'q1' },
    { role: 'assistant', content: 'a1' },
    { role: 'user', content: 'q2' },
    { role: 'assistant', content: 'a2' },
  ];
  const turns = [
    { steps: [{ id: 's1', kind: 'tool', name: 't1', label: 'L1' }], usage: { totalTokens: 10 } },
  ];
  const out = pairTrace(messages, turns);
  assert.equal(out[0].trace, undefined, '用户消息不挂 trace');
  assert.equal(out[1].trace.steps.length, 1);
  assert.equal(out[1].trace.steps[0].id, 's1');
  assert.deepEqual(out[1].trace.usage, { totalTokens: 10 });
  assert.equal(out[3].trace, undefined, '没有对应回合的助手消息保持原样');
});
