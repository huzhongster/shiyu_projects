/**
 * T1 供应商质量画像工具单测：node --test scripts/supplier-profile.test.mjs
 *
 * 这些函数决定「用户看到什么颜色、什么排序、什么文案」，口径必须与后端对齐：
 *   - `conf/supplier_t1_weights.json`（六维权重、A/B→绿 C→黄 D/E→红、veto 压到红）
 *   - `services/supplier_t1.py`（无过程样本时 cpkMin=null，必须显示「无过程数据」）
 *
 * 断言写的是「契约」而不是「当前 demo 数值」：换一批演示数据也不该变红。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BAND_ORDER,
  anchorHint,
  anchorTargets,
  bandCode,
  bandCounts,
  bandLabel,
  bandOfGrade,
  dimAvg,
  eventSourceLabel,
  fmtAmount,
  fmtCount,
  fmtScore,
  processSnapshot,
  sortByBand,
} from '../src/utils/supplierProfile.js';

test('色带映射：A/B→绿、C→黄、D/E→红', () => {
  assert.equal(bandOfGrade('A'), '绿');
  assert.equal(bandOfGrade('B'), '绿');
  assert.equal(bandOfGrade('C'), '黄');
  assert.equal(bandOfGrade('D'), '红');
  assert.equal(bandOfGrade('E'), '红');
  // 大小写与空白都要吃得住，未知等级不瞎猜颜色
  assert.equal(bandOfGrade(' b '), '绿');
  assert.equal(bandOfGrade(''), '');
  assert.equal(bandOfGrade('X'), '');
});

test('色带 → CSS 后缀 / 文案，未知值回落到 gray 与「—」', () => {
  assert.equal(bandCode('红'), 'red');
  assert.equal(bandCode('黄'), 'yellow');
  assert.equal(bandCode('绿'), 'green');
  assert.equal(bandCode(''), 'gray');
  assert.equal(bandCode('紫'), 'gray');
  assert.equal(bandLabel('红'), '红色预警');
  assert.equal(bandLabel('黄'), '黄色关注');
  assert.equal(bandLabel('绿'), '绿色正常');
  assert.equal(bandLabel('紫'), '—');
});

test('BAND_ORDER：红在最前（越紧急越靠前）', () => {
  assert.ok(BAND_ORDER['红'] < BAND_ORDER['黄']);
  assert.ok(BAND_ORDER['黄'] < BAND_ORDER['绿']);
});

test('sortByBand：红→黄→绿，同色带风险分降序，再按总分升序，且不改入参', () => {
  const rows = [
    { code: 'G1', band: '绿', score: 90, riskScore: 10 },
    { code: 'R1', band: '红', score: 70, riskScore: 30 },
    { code: 'Y1', band: '黄', score: 75, riskScore: 40 },
    { code: 'R2', band: '红', score: 60, riskScore: 55 },
    { code: 'R3', band: '红', score: 65, riskScore: 55 },
    { code: 'G2', band: '绿', score: 80, riskScore: 5 },
  ];
  const snapshot = rows.map((r) => r.code);
  const out = sortByBand(rows).map((r) => r.code);
  assert.deepEqual(out, ['R2', 'R3', 'R1', 'Y1', 'G1', 'G2']);
  assert.deepEqual(rows.map((r) => r.code), snapshot, '不得原地排序');
  // 缺 band 的行排在最后，而不是报错
  assert.deepEqual(sortByBand([{ code: 'X', score: 1 }, { code: 'R', band: '红', score: 1 }])
    .map((r) => r.code), ['R', 'X']);
  assert.deepEqual(sortByBand(null), []);
});

test('fmtScore / fmtCount / fmtAmount：null 一律「—」，不要显示成 0', () => {
  assert.equal(fmtScore(68.34), '68.34');
  assert.equal(fmtScore(80), '80');
  assert.equal(fmtScore(80.1), '80.1');
  assert.equal(fmtScore(0), '0');
  assert.equal(fmtScore(null), '—');
  assert.equal(fmtScore(undefined), '—');
  assert.equal(fmtScore('abc'), '—');
  assert.equal(fmtScore(88.13, 1), '88.1');

  assert.equal(fmtCount(6), '6');
  assert.equal(fmtCount(6.5), '6.5');
  assert.equal(fmtCount(6, '批'), '6 批');
  assert.equal(fmtCount(null), '—');

  // 后端索赔额单位是「万元」
  assert.equal(fmtAmount(2.2), '2.20 万元');
  assert.equal(fmtAmount(0), '0.00 万元');
  assert.equal(fmtAmount(null), '—');
});

test('dimAvg：跳过无分数维度，全空返回 null', () => {
  assert.equal(dimAvg([{ score: 80 }, { score: 90 }]), 85);
  assert.equal(dimAvg([{ score: 80 }, { score: null }]), 80);
  assert.equal(dimAvg([]), null);
  assert.equal(dimAvg([{ score: null }]), null);
  assert.equal(dimAvg(null), null);
});

test('anchorTargets：取满分锚点与 0 分锚点（与 conf 里的 anchors 同语义）', () => {
  // chg_cnt：0 批 → 100 分，≥8 批 → 0 分
  assert.deepEqual(anchorTargets({ anchors: [[0, 100], [1, 90], [8, 0]] }), { full: 0, zero: 8 });
  // iqc_pass_rate：100% 才满分，80% 就 0 分（中间线性插值）
  assert.deepEqual(
    anchorTargets({ anchors: [[80, 0], [95, 80], [99.5, 100], [100, 100]] }),
    { full: 99.5, zero: 80 },
  );
  // 没有锚点 / 结构异常都不抛异常
  assert.deepEqual(anchorTargets({}), { full: null, zero: null });
  assert.deepEqual(anchorTargets({ anchors: [null, [1]] }), { full: null, zero: null });
  assert.deepEqual(anchorTargets(null), { full: null, zero: null });
});

test('anchorHint：拼成「X 单位 满分 · Y 单位 0 分」，同值时只留一条', () => {
  assert.equal(
    anchorHint({ anchors: [[0, 100], [8, 0]], unit: '批' }),
    '0批 满分 · 8批 0 分',
  );
  // 判定型指标（0/100 两档同值）不重复输出
  assert.equal(anchorHint({ anchors: [[0, 0], [0, 100]], unit: '次' }), '0次 满分');
  assert.equal(anchorHint({}), '');
  assert.equal(anchorHint(null), '');
});

test('processSnapshot：无过程样本必须说「无过程数据」，不能说成 0 分或良好', () => {
  const none = processSnapshot({ cpkMin: null, cpkOkPct: null, spcRed: 0, spcJudge: 0 });
  assert.equal(none.hasData, false);
  assert.equal(none.text, '无过程数据');
  assert.equal(none.cpkMin, null);
  assert.match(none.note, /中性/); // 要说明「该维记中性 80 分」，否则会被误读

  const has = processSnapshot({ cpkMin: 1.42, cpkOkPct: 96.5, spcRed: 2, spcJudge: 5 });
  assert.equal(has.hasData, true);
  assert.equal(has.text, 'Cpk_min 1.42');
  assert.equal(has.cpkOkPct, 96.5);
  assert.equal(has.spcRed, 2);
  assert.equal(has.spcJudge, 5);
  assert.equal(has.note, '');

  // undefined / 缺字段等价于「无数据」
  assert.equal(processSnapshot(undefined).hasData, false);
  assert.equal(processSnapshot({}).text, '无过程数据');
});

test('eventSourceLabel：IQC 让步接收 / 整改工程变更', () => {
  assert.equal(eventSourceLabel('iqc'), '让步接收');
  assert.equal(eventSourceLabel('IQC'), '让步接收');
  assert.equal(eventSourceLabel('rectify'), '工程变更');
  assert.equal(eventSourceLabel(''), '—');
  assert.equal(eventSourceLabel('other'), 'other');
});

test('bandCounts：只统计三种合法色带，未知值不计入', () => {
  const c = bandCounts([
    { band: '红' }, { band: '红' }, { band: '黄' }, { band: '绿' }, { band: '' }, null,
  ]);
  assert.deepEqual(c, { 红: 2, 黄: 1, 绿: 1 });
  assert.deepEqual(bandCounts(null), { 红: 0, 黄: 0, 绿: 0 });
});
