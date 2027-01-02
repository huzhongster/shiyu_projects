/**
 * 面包屑路径解析单测：node --test scripts/breadcrumb.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildBreadcrumbs,
  defaultPathFor,
  isBreadcrumbHidden,
} from '../src/config/breadcrumb.js';

test('首页总览显示「首页 / 总览驾驶舱」，登录与问答全屏页隐藏面包屑', () => {
  assert.equal(isBreadcrumbHidden('overview'), false);
  assert.equal(isBreadcrumbHidden('login'), true);
  assert.equal(isBreadcrumbHidden('qa'), true);
  assert.equal(isBreadcrumbHidden('maintenance', 'qa'), true);
  assert.equal(isBreadcrumbHidden('inspect', 'plan'), false);
  const overview = buildBreadcrumbs({ view: 'overview' });
  assert.equal(overview.length, 2);
  assert.equal(overview[0].labelKey, 'common.home');
  assert.equal(overview[0].to, '/overview');
  assert.equal(overview[0].current, false);
  assert.equal(overview[1].labelKey, 'title.overview');
  assert.equal(overview[1].to, null);
  assert.equal(overview[1].current, true);
  assert.deepEqual(buildBreadcrumbs({ view: 'login' }), []);
  assert.deepEqual(buildBreadcrumbs({ view: 'qa' }), []);
  assert.deepEqual(buildBreadcrumbs({ view: 'maintenance', sub: 'qa' }), []);
});

test('二级页面生成 首页 / 一级 / 二级，当前项不可点击', () => {
  const crumbs = buildBreadcrumbs({ view: 'inspect', sub: 'plan' });
  assert.deepEqual(crumbs, [
    { key: 'home', labelKey: 'common.home', to: '/overview', current: false },
    { key: 'inspect', labelKey: 'title.inspect', to: '/inspect/plan', current: false },
    { key: 'inspect/plan', labelKey: 'sub.plan', to: null, current: true },
  ]);
});

test('设备预测性维护下的独立报警中心路由生成三级面包屑', () => {
  const crumbs = buildBreadcrumbs({ view: 'alarm' });
  assert.equal(crumbs.length, 3);
  assert.equal(crumbs[0].labelKey, 'common.home');
  assert.equal(crumbs[0].to, '/overview');
  assert.equal(crumbs[0].current, false);
  assert.equal(crumbs[1].key, 'maintenance');
  assert.equal(crumbs[1].labelKey, 'title.maintenance');
  assert.equal(crumbs[1].to, '/maintenance/workshop');
  assert.equal(crumbs[1].current, false);
  assert.equal(crumbs[2].key, 'alarm');
  assert.equal(crumbs[2].labelKey, 'title.alarm');
  assert.equal(crumbs[2].to, null);
  assert.equal(crumbs[2].current, true);
});

test('顶部入口隐藏的 spc 路由仍可生成面包屑', () => {
  const crumbs = buildBreadcrumbs({ view: 'spc', sub: 'chart' });
  assert.deepEqual(crumbs.map((c) => c.labelKey), ['common.home', 'title.spc', 'sub.chart']);
  assert.equal(crumbs[1].to, '/spc/chart');
  assert.equal(crumbs[2].current, true);
});

test('全量供应商画像路由生成三级面包屑且默认仍指向保隆画像', () => {
  const crumbs = buildBreadcrumbs({ view: 'supplier', sub: 'full' });
  assert.deepEqual(crumbs.map((c) => c.labelKey), [
    'common.home', 'title.supplier', 'sub.full',
  ]);
  assert.equal(crumbs[1].to, '/supplier/baolong');
  assert.equal(crumbs[2].to, null);
  assert.equal(crumbs[2].current, true);
  assert.equal(defaultPathFor('supplier'), '/supplier/baolong');
});

test('一级菜单默认路径优先指向首个子页', () => {
  assert.equal(defaultPathFor('datahub'), '/datahub/ingest');
  assert.equal(defaultPathFor('maintenance'), '/maintenance/workshop');
  assert.equal(defaultPathFor('blockchain'), '/blockchain');
  assert.equal(defaultPathFor('spc'), '/spc/chart');
  assert.equal(defaultPathFor('alarm'), '/alarm');
});

test('未知路由不生成虚假面包屑', () => {
  assert.deepEqual(buildBreadcrumbs({ view: 'not-exist' }), []);
  assert.deepEqual(buildBreadcrumbs({ view: '' }), []);
});
