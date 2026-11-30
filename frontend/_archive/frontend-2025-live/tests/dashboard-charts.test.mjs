/**
 * 看板纯函数单测：node --test scripts/dashboard-charts.test.mjs
 *
 * 钉的是三类真会出事的语义：
 * 1. 「算不出来」必须是 `null`/`—`，不能被兜成 0（0% 良率会让人去停线排查）；
 * 2. 环比配色方向：返修率上涨是坏消息（红），下线量上涨是好消息（绿）；
 * 3. 上一个窗口早于全部历史时（`comparable === false`），不许显示任何环比。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildRankOption,
  buildTrendOption,
  bucketLabel,
  deltaArrow,
  deltaText,
  deltaTone,
  passRate,
  shortDay,
  wipBuckets,
} from '../src/utils/dashboardCharts.js';

/* ── passRate ─────────────────────────────────────────────── */

test('passRate: 正常百分比，保留 1 位', () => {
  assert.equal(passRate({ Tests: 1000, NgTests: 148 }), 85.2);
  assert.equal(passRate({ Tests: 4, NgTests: 1 }), 75);
});

test('passRate: 算不出来时返回 null，而不是 0', () => {
  assert.equal(passRate({ Tests: 0, NgTests: 0 }), null);
  assert.equal(passRate({}), null);
  assert.equal(passRate(null), null);
  assert.equal(passRate({ Tests: 10, NgTests: null }), null);
});

test('passRate: 全 NG 是 0（与"算不出来"必须区分开）', () => {
  assert.equal(passRate({ Tests: 10, NgTests: 10 }), 0);
});

/* ── shortDay ─────────────────────────────────────────────── */

test('shortDay: 去掉年份，非 ISO 原样返回', () => {
  assert.equal(shortDay('2026-11-19'), '11-19');
  assert.equal(shortDay('2026-11-19T08:00:00'), '2026-11-19T08:00:00');
  assert.equal(shortDay(''), '');
  assert.equal(shortDay(undefined), '');
});

/* ── buildTrendOption ─────────────────────────────────────── */

const TREND = [
  { Day: '2026-11-19', Packs: 33, Tests: 1241, NgTests: 201 },
  { Day: '2026-11-20', Packs: 41, Tests: 1206, NgTests: 181 },
];

test('buildTrendOption: 空数据返回 null（让页面画空态）', () => {
  assert.equal(buildTrendOption([]), null);
  assert.equal(buildTrendOption(null), null);
  assert.equal(buildTrendOption([{ Packs: 3 }]), null);
});

test('buildTrendOption: 双轴/双系列，通过率与下限线对齐', () => {
  const opt = buildTrendOption(TREND);
  assert.equal(opt.xAxis.data.length, 2);
  assert.equal(opt.xAxis.data[0], '11-19');
  assert.equal(opt.series.length, 2);
  assert.equal(opt.series[0].type, 'bar');
  assert.equal(opt.series[1].type, 'line');
  assert.equal(opt.series[1].yAxisIndex, 1);
  assert.equal(opt.yAxis[1].max, 100, '通过率右轴必须固定 100 上限，否则波动会被放大');
  assert.deepEqual(opt.series[0].data, [33, 41]);
  assert.equal(opt.series[1].data[0], 83.8);
});

test('buildTrendOption: 没有任何测试时通过率为 null（ECharts 会断线而不是画到 0）', () => {
  const opt = buildTrendOption([{ Day: '2026-11-19', Packs: 5, Tests: 0, NgTests: 0 }]);
  assert.equal(opt.series[1].data[0], null);
  assert.equal(opt.series[0].data[0], 5);
});

/* ── buildRankOption ──────────────────────────────────────── */

const STATIONS = [
  { Station: 'ST003', Ng: 94 },
  { Station: 'ST012', Ng: 120 },
  { Station: 'ST009', Ng: 83 },
];

test('buildRankOption: 降序后反转，最大值排在 y 轴顶部', () => {
  const opt = buildRankOption(STATIONS, { valueKey: 'Ng', unit: '' });
  // y 轴分类自下而上绘制，所以数组最后一项显示在最上面。
  assert.equal(opt.yAxis.data[opt.yAxis.data.length - 1], 'ST012');
  assert.equal(opt.series[0].data[0], 83);
});

test('buildRankOption: 截断到 limit 且保留前 N 名', () => {
  const opt = buildRankOption(STATIONS, { valueKey: 'Ng', limit: 2 });
  assert.equal(opt.yAxis.data.length, 2);
  assert.deepEqual([...opt.yAxis.data].reverse(), ['ST012', 'ST003']);
});

test('buildRankOption: 空/脏数据返回 null', () => {
  assert.equal(buildRankOption([], { valueKey: 'Ng' }), null);
  assert.equal(buildRankOption(null, { valueKey: 'Ng' }), null);
  assert.equal(buildRankOption([{ Station: 'A', Ng: null }], { valueKey: 'Ng' }), null);
});

/* ── wipBuckets ───────────────────────────────────────────── */

test('wipBuckets: 固定四档，缺失档补 0（0 件本身是信息）', () => {
  const rows = wipBuckets([{ Bucket: 'over24h', Packs: 156 }]);
  assert.deepEqual(
    rows.map((r) => r.bucket),
    ['0-2h', '2-8h', '8-24h', 'over24h']
  );
  assert.deepEqual(
    rows.map((r) => r.packs),
    [0, 0, 0, 156]
  );
});

test('wipBuckets: 空数据也是四档全 0，不是空数组', () => {
  assert.equal(wipBuckets([]).length, 4);
  assert.equal(wipBuckets(null).length, 4);
});

test('bucketLabel: 机器码翻译成人话，未知码原样返回', () => {
  assert.equal(bucketLabel('over24h'), '超过 24 小时');
  assert.equal(bucketLabel('0-2h'), '0–2 小时');
  assert.equal(bucketLabel('weird'), 'weird');
});

/* ── 环比文案 / 配色 / 箭头 ───────────────────────────────── */

const OUTPUT = { value: 166, prev: 175, delta: { diff: -9, ratio: -5.1 }, better: 'up', comparable: true };
const REWORK = { value: 31.3, prev: 26.9, delta: { diff: 4.4, ratio: 16.4 }, better: 'down', comparable: true };

test('deltaText: 带符号与百分比，负数用真减号', () => {
  assert.equal(deltaText(OUTPUT), '−9（−5.1%）');
  assert.equal(deltaText(REWORK), '+4.4（+16.4%）');
});

test('deltaText: 上期为 0 时只给差值（环比是无穷大，不能编）', () => {
  assert.equal(deltaText({ delta: { diff: 5, ratio: null }, comparable: true }), '+5');
});

test('deltaText: 无对比 / 不可比 → null', () => {
  assert.equal(deltaText({ delta: null, comparable: true }), null);
  assert.equal(deltaText({ delta: { diff: 9, ratio: 5 }, comparable: false }), null);
  assert.equal(deltaText(null), null);
});

test('deltaTone: 下线量上涨是好，返修率上涨是坏', () => {
  assert.equal(deltaTone(OUTPUT), 'bad', '下线量下降必须标红');
  assert.equal(deltaTone(REWORK), 'bad', '返修率上升必须标红');
  assert.equal(deltaTone({ delta: { diff: 5, ratio: 3 }, better: 'up', comparable: true }), 'good');
  assert.equal(deltaTone({ delta: { diff: -5, ratio: -3 }, better: 'down', comparable: true }), 'good');
});

test('deltaTone: 持平 / 不可比 / 无数据 → 不上色', () => {
  assert.equal(deltaTone({ delta: { diff: 0, ratio: 0 }, better: 'up', comparable: true }), '');
  assert.equal(deltaTone({ delta: { diff: 5, ratio: 3 }, better: 'up', comparable: false }), '');
  assert.equal(deltaTone(null), '');
});

test('deltaArrow: 方向箭头与持平', () => {
  assert.equal(deltaArrow(OUTPUT), '↓');
  assert.equal(deltaArrow(REWORK), '↑');
  assert.equal(deltaArrow({ delta: { diff: 0, ratio: 0 }, comparable: true }), '→');
  assert.equal(deltaArrow({ delta: null }), '');
  assert.equal(deltaArrow({ delta: { diff: 1 }, comparable: false }), '');
});
