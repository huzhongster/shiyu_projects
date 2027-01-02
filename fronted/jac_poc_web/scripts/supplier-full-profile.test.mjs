/**
 * 全量供应商五维画像（/supplier/full）静态回归：
 * - 侧边栏子菜单 + 路由 + API 路径
 * - 按公司/供应商名称搜索与分页
 * - 5 维口径（前 4 维 + 变更与索赔）与缺失态，不硬编码保隆数据
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

test('供应商侧边栏新增全量画像子菜单与独立路由', () => {
  const menu = read('src/config/menu.js');
  assert.ok(menu.includes("id: 'full'"));
  assert.ok(menu.includes("titleKey: 'sub.full'"));
  assert.ok(menu.includes("full: 'sub.full'"));
  const router = read('src/router/index.js');
  const fullIdx = router.indexOf("path: '/supplier/full'");
  const fallbackIdx = router.indexOf("path: '/supplier/:sub'");
  assert.ok(fullIdx > 0, '缺少 /supplier/full 路由');
  assert.ok(fallbackIdx > fullIdx, '静态全量画像路由必须排在 /supplier/:sub 之前');
  assert.ok(router.includes('views/supplier/AllSupplierProfile.vue'));
  assert.ok(router.includes("path: '/supplier', redirect: '/supplier/baolong'"));
});

test('API 封装全量供应商画像列表与详情接口', () => {
  const api = read('src/api/index.js');
  assert.ok(api.includes('getFullSupplierProfiles'));
  assert.ok(api.includes('getFullSupplierProfile'));
  assert.ok(api.includes("'/api/v1/supplier/full/profiles'"));
  assert.ok(api.includes("'/api/v1/supplier/full/profiles/'"));
});

test('全量供应商画像页面支持按公司名称搜索、分页与选中查看', () => {
  const page = read('src/views/supplier/AllSupplierProfile.vue');
  assert.ok(page.includes('getFullSupplierProfiles'));
  assert.ok(page.includes('getFullSupplierProfile'));
  assert.ok(page.includes('FullProfileReport'));
  assert.ok(page.includes('PageState'));
  assert.ok(page.includes('AppPager'));
  assert.ok(page.includes('输入供应商名称 / 编码'));
  assert.ok(page.includes('keyword'));
  assert.ok(page.includes('searchTimer'));
  assert.ok(page.includes('compositionstart'));
  assert.ok(page.includes('selectedCode'));
  assert.ok(page.includes('incomingScore'));
  assert.ok(page.includes('processScore'));
  assert.ok(page.includes('deliveryScore'));
  assert.ok(page.includes('rectifyScore'));
  assert.ok(page.includes('changeClaimScore'));
  assert.ok(!page.includes('上海保隆汽车科技'));
  assert.ok(!page.includes('total_score'));
});

test('五维画像报告组件动态渲染 5 个维度与变更/索赔合并维度', () => {
  const report = read('src/components/supplier/FullProfileReport.vue');
  for (const code of ['incoming', 'process', 'delivery', 'rectify', 'change_claim']) {
    assert.ok(report.includes(code), `缺少维度 ${code}`);
  }
  assert.ok(report.includes('变更与索赔'));
  assert.ok(report.includes('stroke-dasharray'));
  assert.ok(report.includes('ringDash'));
  assert.ok(report.includes('totalScore'));
  assert.ok(report.includes('dim.missing'));
  assert.ok(report.includes('该维度数据缺失'));
  for (const key of [
    'iqc_pass_rate', 'iqc_ppm', 'iqc_critical_cnt', 'iqc_repeat_rate',
    'cpk_min', 'spc_red', 'spc_judge', 'cpk_ok_pct',
    'otd_rate', 'avg_delay_days', 'shortage_rate',
    'rw_close_rate', 'rw_overdue', 'rw_8d_ontime_rate', 'rw_recurrence',
    'chg_cnt', 'chg_material_cnt', 'claim_cnt', 'claim_amount',
  ]) {
    assert.ok(report.includes(key), `缺少实时明细指标映射 ${key}`);
  }
  assert.ok(report.includes('DRILL_DEFAULT_METRIC'));
  assert.ok(report.includes(':dimension="drill.dimension"'));
  assert.ok(!report.includes('上海保隆汽车科技'));
  assert.ok(!report.includes('60.1'));
});

test('实时明细抽屉按五个维度配置数据集、指标筛选与导出参数', () => {
  const drawer = read('src/components/supplier/MetricDrilldownDrawer.vue');
  assert.ok(drawer.includes('dimension: { type: String'));
  assert.ok(drawer.includes('DIMENSION_CONFIG'));
  for (const token of [
    'incoming', 'process', 'delivery', 'rectify', 'change_claim',
    'process_detail', 'process_param', 'mes_supplier_delivery',
    'rw_8d_ontime_rate', 'claim_amount',
  ]) {
    assert.ok(drawer.includes(token), `抽屉缺少维度配置 ${token}`);
  }
  assert.ok(drawer.includes('dimension: dimensionKey.value'));
  assert.ok(drawer.includes('supportsLevel'));
  assert.ok(drawer.includes('supportsNg'));
  assert.ok(drawer.includes('definitionFields'));
  assert.ok(drawer.includes('formatWithUnit'));
});

test('中英文语义键包含全量画像子菜单', () => {
  const zh = read('src/i18n/locales/zh-CN.js');
  const en = read('src/i18n/locales/en-US.js');
  assert.ok(zh.includes("full: '全量画像'"));
  assert.ok(zh.includes("full: '全量供应商画像'"));
  assert.ok(en.includes("full: 'All profiles'"));
  assert.ok(en.includes("full: 'All Supplier Quality Profiles'"));
});
