/**
 * 总览 9 个业务入口配置单测：node --test scripts/overview-modules.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { OVERVIEW_MODULES } from '../src/config/overviewModules.js';

test('总览保留 9 个业务入口且顺序稳定', () => {
  assert.deepEqual(
    OVERVIEW_MODULES.map((m) => m.id),
    ['datahub', 'tightening', 'trace', 'supplier', 'maintenance', 'rectify', 'inspect', 'knowledge', 'vision'],
  );
  assert.equal(OVERVIEW_MODULES.length, 9);
});

test('每个入口有唯一图标、目标路由和指标文案 key', () => {
  const ids = new Set();
  const icons = new Set();
  const routes = new Set();
  for (const m of OVERVIEW_MODULES) {
    assert.ok(!ids.has(m.id), `重复 id: ${m.id}`);
    ids.add(m.id);
    assert.ok(!icons.has(m.icon), `重复图标: ${m.icon}`);
    icons.add(m.icon);
    assert.ok(!routes.has(m.to), `重复路由: ${m.to}`);
    routes.add(m.to);
    assert.match(m.to, /^\//);
    assert.ok(m.titleKey && m.descKey);
    assert.ok(['primary', 'warning', 'success', 'brand'].includes(m.tone), `未知色彩主题: ${m.tone}`);
    assert.ok(Array.isArray(m.metricKeys) && m.metricKeys.length >= 2 && m.metricKeys.length <= 3);
  }
});

test('目标路由指向各模块默认页', () => {
  const byId = Object.fromEntries(OVERVIEW_MODULES.map((m) => [m.id, m]));
  assert.equal(byId.datahub.to, '/datahub/ingest');
  assert.equal(byId.tightening.to, '/tightening/realtime');
  assert.equal(byId.trace.to, '/trace/backward');
  assert.equal(byId.supplier.to, '/supplier/baolong');
  assert.equal(byId.maintenance.to, '/maintenance/workshop');
  assert.equal(byId.rectify.to, '/rectify');
  assert.equal(byId.inspect.to, '/inspect/plan');
  assert.equal(byId.knowledge.to, '/knowledge/graph');
  assert.equal(byId.vision.to, '/vision/detect');
});
