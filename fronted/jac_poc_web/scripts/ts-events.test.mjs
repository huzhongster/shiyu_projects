/**
 * 实时异常事件模型单测：node --test scripts/ts-events.test.mjs
 *
 * 钉住三个演示里最容易出错的点：
 * 1) 后端没有事件 id，同一规则相邻窗口必须合并成一条连续事件；
 * 2) 中间断档超过 120s 必须闭环旧事件、另开新事件，不能把两段拼成一段；
 * 3) 环形 KPI 的覆盖率必须按区间并集计算，重叠段不能重复计时。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  coverageMinutes,
  fmtClock,
  mergeFindings,
  parseClock,
  seedSlowEvents,
} from '../src/utils/tsEvents.js';

const MIN = 60_000;

function finding({ start, end = start, level = '红灯', value = 1, ruleCode = 'TS-OUTLIER', type = '' } = {}) {
  return {
    entity: 'd_ed01_pe201pp101',
    param: 'bearing_temp_c',
    kind: 'ts_anomaly',
    ruleCode,
    ruleName: '野值',
    level,
    value,
    occurredAt: fmtClock(start),
    segment: { startMs: start, endMs: end, peak: value, type, level },
  };
}

test('fmtClock / parseClock：本地时间往返，不发生时区偏移', () => {
  const ms = new Date(2026, 7, 13, 22, 29, 0).getTime();
  assert.equal(fmtClock(ms), '2026-08-13 22:29:00');
  assert.equal(parseClock('2026-08-13 22:29:00'), ms);
  assert.equal(parseClock('2026-08-13T22:29:00'), ms);
  assert.equal(parseClock(''), null);
});

test('重叠窗口合并为一条连续事件，峰值取更大者', () => {
  const t0 = new Date(2026, 7, 13, 21, 29, 0).getTime();
  const first = mergeFindings([], [finding({ start: t0, end: t0 + 10 * MIN, value: 1.9 })], t0, t0 + 11 * MIN);
  assert.equal(first.length, 1);
  assert.equal(first[0].status, 'ongoing');
  assert.equal(first[0].count, 1);

  const second = mergeFindings(first, [finding({ start: t0 + 8 * MIN, end: t0 + 20 * MIN, value: 2.7 })], t0, t0 + 21 * MIN);
  assert.equal(second.length, 1);
  assert.equal(second[0].startMs, t0);
  assert.equal(second[0].endMs, t0 + 20 * MIN);
  assert.equal(second[0].count, 2);
  assert.equal(second[0].peak, 2.7);
  assert.equal(second[0].status, 'ongoing');
});

test('断档超过 120s：旧事件闭环，新事件单独出现', () => {
  const t0 = new Date(2026, 7, 13, 21, 29, 0).getTime();
  const first = mergeFindings([], [finding({ start: t0, end: t0 + 5 * MIN })], t0, t0 + 26 * MIN);
  const second = mergeFindings(first, [finding({ start: t0 + 20 * MIN, end: t0 + 25 * MIN })], t0, t0 + 26 * MIN);
  assert.equal(second.length, 2);
  const closed = second.find((e) => e.status === 'closed');
  const ongoing = second.find((e) => e.status === 'ongoing');
  assert.ok(closed);
  assert.ok(ongoing);
  assert.equal(second.filter((e) => e.status === 'ongoing').length, 1);
});

test('窗口内消失超过 120s 的活跃事件自动闭环', () => {
  const t0 = new Date(2026, 7, 13, 21, 29, 0).getTime();
  const first = mergeFindings([], [finding({ start: t0, end: t0 + 5 * MIN })], t0, t0 + 60 * MIN);
  const idle = mergeFindings(first, [], t0, t0 + 60 * MIN);
  assert.equal(idle[0].status, 'closed');
});

test('coverageMinutes 按并集计数：重叠段不重复、窗口外裁剪', () => {
  const t0 = new Date(2026, 7, 13, 21, 29, 0).getTime();
  const events = [
    { startMs: t0, endMs: t0 + 10 * MIN },
    { startMs: t0 + 5 * MIN, endMs: t0 + 20 * MIN },
    { startMs: t0 + 30 * MIN, endMs: t0 + 40 * MIN },
  ];
  // 0-20 合并 = 20min，30-40 = 10min，共 30min；第 4 段超出窗口只保留 5min。
  assert.equal(coverageMinutes(events, t0, t0 + 60 * MIN), 30);
  assert.equal(coverageMinutes([...events, { startMs: t0 + 55 * MIN, endMs: t0 + 70 * MIN }], t0, t0 + 60 * MIN), 35);
  assert.equal(coverageMinutes([], t0, t0 + 60 * MIN), 0);
});

test('seedSlowEvents：段类型映射规则码与等级', () => {
  const t0 = new Date(2026, 7, 13, 21, 29, 0).getTime();
  const events = seedSlowEvents([
    { type: 'drift', startMs: t0, endMs: t0 + 30 * MIN, peak: 4.2, level: '判异', minutes: 30 },
    { type: 'limit_high', startMs: t0 + 40 * MIN, endMs: t0 + 60 * MIN, peak: 74.8, level: '红灯', minutes: 20 },
  ], { entity: 'e1', param: 'bearing_temp_c', unit: '℃' });
  assert.equal(events.length, 2);
  assert.equal(events[0].origin, 'slow');
  assert.equal(events[0].ruleCode, 'TS-DRIFT');
  assert.equal(events[0].level, '判异');
  assert.equal(events[1].ruleCode, 'TS-LIMIT-HIGH');
  assert.equal(events[1].unit, '℃');
});
