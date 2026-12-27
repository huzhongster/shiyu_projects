import assert from 'node:assert/strict';
import test from 'node:test';

import {
  buildSegmentBars,
  buildTimelinePoints,
  msAtRatio,
  ratioAt,
  resolveSegmentAt,
  segmentGroup,
  tickLabel,
  timelineBounds,
  DAY_MS,
} from '../src/utils/tsTimeline.js';

const START = Date.UTC(2026, 7, 7, 0, 0, 0);
const END = START + 7 * DAY_MS;

test('timelineBounds 优先窗口，其次 dataWindow，最后 7 天回退', () => {
  assert.deepEqual(
    timelineBounds({ window: { startMs: 10, stopMs: 20 } }),
    { startMs: 10, endMs: 20, spanMs: 10, valid: true, source: 'window' },
  );
  assert.deepEqual(
    timelineBounds({ dataWindow: { firstTsMs: 30, lastTsMs: 40 } }),
    { startMs: 30, endMs: 40, spanMs: 10, valid: true, source: 'dataWindow' },
  );
  const fallback = timelineBounds(null, END);
  assert.equal(fallback.startMs, END - 7 * DAY_MS);
  assert.equal(fallback.endMs, END);
  assert.equal(fallback.source, 'fallback');
});

test('timelineBounds 零跨度不能产生 NaN', () => {
  const b = timelineBounds({ window: { startMs: 5, stopMs: 5 } }, null);
  assert.equal(b.valid, false);
  assert.equal(b.spanMs, 0);
});

test('ratioAt / msAtRatio 双向映射并夹取边界', () => {
  assert.equal(ratioAt(START, START, END), 0);
  assert.equal(ratioAt(END, START, END), 1);
  assert.equal(ratioAt(START - DAY_MS, START, END), 0);
  assert.equal(msAtRatio(0.5, START, END), START + 3.5 * DAY_MS);
  assert.equal(msAtRatio(2, START, END), END);
});

test('7 天轴映射：短段保留真实宽度，用 tiny 命中矩形', () => {
  const bars = buildSegmentBars([
    { type: 'limit_high', startMs: START + 3 * DAY_MS, endMs: START + 3 * DAY_MS + 60_000 },
  ], START, END);
  assert.equal(bars.length, 1);
  assert.ok(bars[0].rawWidth < 1);
  assert.equal(bars[0].tiny, true);
  assert.equal(bars[0].visualWidth, 1.2);
  assert.ok(bars[0].hitWidth >= 8);
});

test('重叠段分到不同 lane', () => {
  const bars = buildSegmentBars([
    { type: 'drift', startMs: START, endMs: START + 5 * DAY_MS },
    { type: 'limit_high', startMs: START + DAY_MS, endMs: START + 2 * DAY_MS },
    { type: 'jitter', startMs: START + 3 * DAY_MS, endMs: START + 4 * DAY_MS },
  ], START, END);
  assert.equal(bars[0].lane, 0);
  assert.equal(bars[1].lane, 1);
  assert.equal(bars[2].lane, 1);
});

test('resolveSegmentAt 使用容差，重叠时优先越限', () => {
  const segs = [
    { type: 'drift', startMs: START, endMs: START + 2 * DAY_MS },
    { type: 'limit_high', startMs: START + DAY_MS, endMs: START + DAY_MS + 60_000 },
  ];
  assert.equal(resolveSegmentAt(segs, START + DAY_MS, 0).type, 'limit_high');
  assert.equal(resolveSegmentAt(segs, START - 10_000, 5_000), null);
  assert.equal(resolveSegmentAt(segs, START, 0).type, 'drift');
});

test('孤立点会过滤掉已经属于检测段的点', () => {
  const segs = [{ type: 'limit_high', startMs: START, endMs: START + 10_000 }];
  const points = [
    { type: 'limit_high', tsMs: START + 5_000, value: 80 },
    { type: 'outlier', tsMs: START + 20_000, value: 99 },
  ];
  const out = buildTimelinePoints(points, segs);
  assert.equal(out.length, 1);
  assert.equal(out[0].type, 'outlier');
});

test('tickLabel 根据跨度切换日期/时间格式', () => {
  const fmt = (ms) => new Date(ms).toISOString().slice(0, 19).replace('T', ' ');
  assert.equal(tickLabel(START, 7 * DAY_MS, fmt), '08-07');
  assert.equal(tickLabel(START, DAY_MS, fmt), '08-07 00:00');
  assert.equal(tickLabel(START, 7 * DAY_MS, fmt), '08-07');
});

test('segmentGroup 归并图例类型', () => {
  assert.equal(segmentGroup('limit_low'), 'limit');
  assert.equal(segmentGroup('abnormal_jitter'), 'jitter');
  assert.equal(segmentGroup('drift'), 'drift');
  assert.equal(segmentGroup('missing'), 'stuck');
});
