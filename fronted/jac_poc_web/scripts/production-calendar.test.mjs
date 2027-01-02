/**
 * 生产日/非生产日手动覆盖：前端入口、弹窗与 API 契约。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

test('HealthScore 提供生产日历手动覆盖入口与标记', () => {
  const s = read('src/views/maintenance/HealthScore.vue');
  for (const text of [
    "t('设置生产日/非生产日')",
    'ProductionCalendarOverrideModal',
    'canEditCalendar',
    'hasPermission(\'warning:silence\')',
    'snapshotManualStale',
    'calendarSourceLabel',
    "manual_nonprod",
    "t('手动覆盖')",
    "t('手动生产日')",
    'p.overrideCount',
    'p.manualOverride',
  ]) {
    assert.ok(s.includes(text), `HealthScore 缺少 ${text}`);
  }
});

test('ProductionCalendarOverrideModal 覆盖粒度/预览/重算/撤销流程', () => {
  const s = read('src/components/maintenance/ProductionCalendarOverrideModal.vue');
  for (const text of [
    "value=\"global\"", "value=\"line\"", "value=\"area\"", "value=\"device\"",
    'previewProductionCalendarOverride',
    'saveProductionCalendarOverride',
    'revokeProductionCalendarOverride',
    'recalculateHealthDay',
    'confirmEmptyClear',
    "t('保存并立即重算')",
    "t('仅保存')",
    "t('预览影响')",
    "t('撤销覆盖')",
    "t('确认清空并重算')",
    'needsRecalc',
    'needsConfirmEmptyClear',
    'requestId: nextRequestId',
  ]) {
    assert.ok(s.includes(text), `ProductionCalendarOverrideModal 缺少 ${text}`);
  }
});

test('API 封装生产日历覆盖与重算接口', () => {
  const api = read('src/api/index.js');
  for (const text of [
    '/api/v1/equipment/production-calendar/options',
    '/api/v1/equipment/production-calendar/overrides',
    '/api/v1/equipment/production-calendar/overrides/preview',
    '/api/v1/equipment/production-calendar/recalculate',
    "'/revoke'",
    'getProductionCalendarOptions',
    'getProductionCalendarOverrides',
    'previewProductionCalendarOverride',
    'saveProductionCalendarOverride',
    'revokeProductionCalendarOverride',
    'recalculateHealthDay',
  ]) {
    assert.ok(api.includes(text), `api/index.js 缺少 ${text}`);
  }
});

test('预警详情展示手动覆盖上下文', () => {
  const s = read('src/components/warning/WarningDetailModal.vue');
  assert.ok(s.includes("t('手动覆盖')"));
  assert.ok(s.includes('maskInfo.manualOverride'));
  assert.ok(s.includes('calendarSource'));
});
