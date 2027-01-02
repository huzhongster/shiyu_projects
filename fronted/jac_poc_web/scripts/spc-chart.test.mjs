/**
 * SPC 控制图参考线单测：node --test scripts/spc-chart.test.mjs
 *
 * 钉子针对一个真实线上缺陷：`Spc.vue` 曾用 `{ yAxis: L.usl }` 画规格限，而后端
 * `GET /api/v1/spc/package` 的 `data.limits[point]` 里**只有 ucl/cl/lcl**
 * （它们存的就是规格限）与 sclUcl/sclCl/sclLcl（实测控制限），没有 usl/lsl。
 * 于是 markLine 数据里出现 `undefined`，ECharts 判成「Invalid markLine data」并
 * 抛 `Cannot read properties of undefined (reading 'coord')`；
 * 现象是 canvas 建出来了、坐标轴也画了，**唯独没有数据曲线**。
 *
 * 所以这里断言的是「契约」：每条线的 yAxis 必须是有限数，且条数不能少。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { finiteOrNull, spcMarkLines, LINE_COLORS } from '../src/utils/spcChart.js';

/** 现场真实样本（GET /spc/package 的 MQ-03 色差ΔE，2026-11-12 快照） */
const LIVE = {
  ucl: 1.5, cl: 0.8, lcl: 0.0,
  sclUcl: 1.252, sclCl: 0.844, sclLcl: 0.435, sclN: 312,
  part: '色差ΔE', station: 'MQ-BOOTH-01', source: 'spec',
};

const labels = (lines) => lines.map((l) => l.label.formatter);

test('每条参考线的 yAxis 都是有限数（有 undefined 就会整张图不出曲线）', () => {
  const { all } = spcMarkLines(LIVE);
  assert.equal(all.length, 5, '控制限 3 条 + 规格限 2 条');
  for (const l of all) {
    assert.equal(typeof l.yAxis, 'number');
    assert.ok(Number.isFinite(l.yAxis), `yAxis 不是有限数：${JSON.stringify(l)}`);
  }
});

test('有控制限时：UCL/CL/LCL 用实测 SCL，USL/LSL 用 ucl/lcl', () => {
  const { hasScl, scl, spec, all } = spcMarkLines(LIVE);
  assert.equal(hasScl, true);
  assert.deepEqual(labels(scl), ['UCL 1.252', 'CL 0.844', 'LCL 0.435']);
  assert.deepEqual(labels(spec), ['USL 1.5', 'LSL 0']);
  // 规格限不能冒充控制限
  assert.ok(!labels(all).some((t) => t.startsWith('UCL 1.5')));
  assert.equal(scl[0].lineStyle.color, LINE_COLORS.ucl);
  assert.equal(scl[0].lineStyle.type, 'dashed');
});

test('无控制限（窗口内样本不足）时退化为规格限 3 条，标签写 USL/目标/LSL', () => {
  const noScl = { ...LIVE, sclUcl: null, sclCl: null, sclLcl: null };
  const { hasScl, scl, spec, all } = spcMarkLines(noScl);
  assert.equal(hasScl, false);
  assert.deepEqual(labels(scl), ['USL 1.5', '目标 0.8', 'LSL 0']);
  assert.deepEqual(spec, []);
  assert.equal(all.length, 3);
  for (const l of all) assert.ok(Number.isFinite(l.yAxis));
});

test('规格限缺字段时不会把 undefined 塞给 ECharts（只是少画一条线）', () => {
  const partial = { ...LIVE, lcl: null };
  const { all } = spcMarkLines(partial);
  for (const l of all) assert.ok(Number.isFinite(l.yAxis));
  assert.equal(labels(all).includes('LSL 0'), false);
  assert.equal(all.length, 4, '少一条 LSL，其余 4 条仍在');
});

test('limits 整个缺失也不抛错', () => {
  for (const v of [undefined, null, {}, { usl: 1, lsl: 0 }]) {
    const out = spcMarkLines(v);
    assert.equal(out.hasScl, false);
    assert.equal(out.all.length, 0);
  }
});

test('finiteOrNull：字符串数字可转，空值与 NaN 一律 null', () => {
  assert.equal(finiteOrNull('8.8'), 8.8);
  assert.equal(finiteOrNull(0), 0);
  assert.equal(finiteOrNull(null), null);
  assert.equal(finiteOrNull(undefined), null);
  assert.equal(finiteOrNull(''), null);
  assert.equal(finiteOrNull(NaN), null);
  assert.equal(finiteOrNull('abc'), null);
});
