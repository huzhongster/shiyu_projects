/**
 * 流式回合状态机单测（`node --test`）。
 *
 * 事件形状照抄后端 `core/chat_runtime.py::stream_answer`，改后端事件字段时要
 * 同步改这里 —— 这是唯一能挡住「前端悄悄不显示执行过程」的护栏。
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { abortTurn, applyEvent, createTurn, pairTrace, visibleText } from '../src/chat/stream.js';

/** 按顺序喂一串事件 */
function feed(turn, events) {
  for (const ev of events) applyEvent(turn, ev);
  return turn;
}

test('正文：token 累积，message 到达后成为权威，旁白被清空', () => {
  const turn = createTurn({ question: 'OEE 怎么算' });
  feed(turn, [
    { type: 'start', thread_id: 'th-1', model: 'deepseek', at_ms: 5 },
    { type: 'token', text: '我先查一下口径…', at_ms: 100 },
    // 模型改了主意，撤回旁白
    { type: 'token', reset: true, at_ms: 180 },
    { type: 'token', text: 'OEE = ', at_ms: 200 },
    { type: 'message', text: 'OEE = 可用率 × 性能 × 良率', at_ms: 300 },
    // message 之后的 token 一律忽略，避免正文被追加成两份
    { type: 'token', text: '（不该出现）', at_ms: 320 },
    { type: 'done', chars: 20, at_ms: 400 },
  ]);

  assert.equal(turn.threadId, 'th-1');
  assert.equal(turn.model, 'deepseek');
  assert.equal(turn.answer, 'OEE = 可用率 × 性能 × 良率');
  assert.equal(turn.draft, '');
  assert.equal(visibleText(turn), 'OEE = 可用率 × 性能 × 良率');
  assert.equal(turn.status, 'done');
  assert.equal(turn.chars, 20);
});

test('token 无 message 时，过程稿就是正文', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'start' },
    { type: 'token', text: '正在' },
    { type: 'token', text: '回答' },
  ]);
  assert.equal(turn.answer, '');
  assert.equal(visibleText(turn), '正在回答');
});

test('工具步骤：tool_start / step / tool_end 按 step_id 合并成 1 行', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'start' },
    { type: 'tool_start', step_id: 's1', name: 'read_table_schema', args: '{"table":"Pack"}', node: 'agent', at_ms: 10 },
    { type: 'step', step_id: 's1', kind: 'tool', state: 'running', at_ms: 10 },
    { type: 'tool_end', step_id: 's1', name: 'read_table_schema', ok: true, preview: '92 列', duration_ms: 812, at_ms: 822 },
    { type: 'step', step_id: 's1', kind: 'tool', state: 'done', duration_ms: 812, at_ms: 822 },
    { type: 'done', at_ms: 900 },
  ]);

  assert.equal(turn.steps.length, 1);
  const [step] = turn.steps;
  assert.equal(step.id, 's1');
  assert.equal(step.name, 'read_table_schema');
  assert.equal(step.state, 'done');
  assert.equal(step.preview, '92 列');
  assert.equal(step.durationMs, 812);
  assert.equal(step.args, '{"table":"Pack"}');
});

test('step 帧的空 label 不覆盖已有 label', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'step', step_id: 'l1', kind: 'llm', state: 'running', label: 'LLM 第 1 次推理', at_ms: 10 },
    { type: 'step', step_id: 'l1', kind: 'llm', state: 'done', label: '', duration_ms: 1400, at_ms: 1410 },
  ]);
  assert.equal(turn.steps.length, 1);
  assert.equal(turn.steps[0].label, 'LLM 第 1 次推理');
  assert.equal(turn.steps[0].state, 'done');
  assert.equal(turn.steps[0].durationMs, 1400);
});

test('tool_end 失败 → state=error，不当成正常完成', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'tool_start', step_id: 's9', name: 'run_readonly_sql', args: '', at_ms: 1 },
    { type: 'tool_end', step_id: 's9', name: 'run_readonly_sql', ok: false, preview: '超时', duration_ms: 30000, at_ms: 30001 },
  ]);
  assert.equal(turn.steps[0].state, 'error');
  assert.equal(turn.steps[0].preview, '超时');
});

test('并行同名子代理：先来先配，不会互相覆盖', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'subagent_start', name: 'quality', at_ms: 10 },
    { type: 'subagent_start', name: 'quality', at_ms: 12 },
    { type: 'subagent_end', name: 'quality', ok: true, duration_ms: 900, at_ms: 910 },
    { type: 'subagent_end', name: 'quality', ok: true, duration_ms: 1300, at_ms: 1310 },
  ]);
  const subs = turn.steps.filter((s) => s.kind === 'subagent');
  assert.equal(subs.length, 2);
  assert.deepEqual(subs.map((s) => s.durationMs), [900, 1300]);
  assert.deepEqual(subs.map((s) => s.state), ['done', 'done']);
});

test('usage / meta 被记录，缺字段保持 null 而不是 0', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'usage', input_tokens: 1200, output_tokens: null, total_tokens: null, at_ms: 50 },
    { type: 'meta', thread_id: 'th-9', model: 'deepseek-v4', at_ms: 60 },
  ]);
  assert.deepEqual(turn.usage, { inputTokens: 1200, outputTokens: null, totalTokens: null });
  assert.equal(turn.threadId, 'th-9');
  assert.equal(turn.model, 'deepseek-v4');
});

test('error 事件只写 error，不污染正文', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'token', text: '部分答案', at_ms: 10 },
    { type: 'error', code: 50302, message: '模型暂不可用', hint: '稍后重试', at_ms: 20 },
    { type: 'done', at_ms: 30 },
  ]);
  assert.equal(visibleText(turn), '部分答案');
  assert.equal(turn.error.code, 50302);
  assert.equal(turn.error.message, '模型暂不可用');
  assert.equal(turn.error.hint, '稍后重试');
  // done 到来时因为已有 error，终态仍是 error
  assert.equal(turn.status, 'error');
  assert.ok(!visibleText(turn).includes('模型暂不可用'));
});

test('用户中止：保留已生成内容，状态是 aborted 而不是 error', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'start' },
    { type: 'token', text: '写到一半' },
    { type: 'step', step_id: 's1', kind: 'tool', state: 'running', label: '查询中', at_ms: 5 },
  ]);
  abortTurn(turn);

  assert.equal(turn.status, 'aborted');
  assert.equal(visibleText(turn), '写到一半');
  assert.equal(turn.error, null);
  assert.equal(turn.steps[0].state, 'error');   // 没有收口的步骤不能装作成功
  assert.ok(turn.elapsedMs >= 0);
});

test('未知事件不会抛异常（后端加事件不能把前端打崩）', () => {
  const turn = createTurn();
  assert.doesNotThrow(() => applyEvent(turn, { type: 'brand_new_thing', at_ms: 1 }));
  assert.doesNotThrow(() => applyEvent(turn, null));
  assert.doesNotThrow(() => applyEvent(turn, { nope: true }));
  assert.equal(turn.steps.length, 0);
});

test('heartbeat 只刷新保活时间戳', () => {
  const turn = createTurn();
  const before = turn.lastFrameAt;
  feed(turn, [{ type: 'heartbeat', at_ms: 15000 }]);
  assert.ok(turn.lastFrameAt >= before);
  assert.equal(turn.steps.length, 0);
  assert.equal(turn.status, 'idle');
});

test('pairTrace：按助手消息顺序配对，老会话没有轨迹就不伪造', () => {
  const messages = [
    { role: 'user', content: '问 1' },
    { role: 'assistant', content: '答 1' },
    { role: 'user', content: '问 2' },
    { role: 'assistant', content: '答 2' },
  ];
  const turns = [
    {
      question: '问 1',
      steps: [{ step_id: 's1', kind: 'tool', name: 'read_table_schema', state: 'done', duration_ms: 120, at_ms: 10, preview: '92 列' }],
      usage: { input_tokens: 10, output_tokens: 20, total_tokens: 30 },
      elapsed_ms: 1200,
      chars: 5,
    },
  ];

  const out = pairTrace(messages, turns);
  assert.equal(out[1].trace.steps.length, 1);
  assert.equal(out[1].trace.steps[0].durationMs, 120);
  assert.equal(out[1].trace.elapsedMs, 1200);
  // 第二条助手消息没有对应轨迹 → 不带 trace 字段，绝不编一个空的
  assert.equal(out[3].trace, undefined);
  // 用户消息原样返回
  assert.equal(out[0].trace, undefined);
  assert.equal(out[0].content, '问 1');
});

test('pairTrace：没有轨迹时直接返回原消息', () => {
  const messages = [{ role: 'assistant', content: '旧会话' }];
  assert.deepEqual(pairTrace(messages, []), messages);
  assert.deepEqual(pairTrace(messages, undefined), messages);
});

test('meta.artifacts 写入回合，done.artifacts 补齐', () => {
  const artifact = {
    id: 'rep_1', name: '报告.pdf', ext: 'pdf', kind: 'report',
    size: 1024, path: 'log/output/th/reports/报告.pdf', is_primary: true,
  };
  const turn = createTurn();
  feed(turn, [
    { type: 'start' },
    { type: 'message', text: '正文' },
    { type: 'meta', kind: 'artifacts', artifacts: [artifact], warning: 'PDF 失败，已提供 Markdown' },
    { type: 'done', artifacts: [artifact], report_warning: 'PDF 失败，已提供 Markdown' },
  ]);
  assert.equal(turn.artifacts.length, 1);
  assert.equal(turn.artifacts[0].path, artifact.path);
  assert.match(turn.reportWarning, /Markdown/);
});

test('没有 artifacts 的 meta 不产生空报告卡', () => {
  const turn = createTurn();
  feed(turn, [
    { type: 'start' },
    { type: 'meta', kind: 'attachment_parse', attachment: { file_id: 'a' } },
    { type: 'done' },
  ]);
  assert.deepEqual(turn.artifacts, []);
  assert.equal(turn.reportWarning, '');
});
