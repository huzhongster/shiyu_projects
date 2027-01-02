/**
 * PF-01 非生产时段误报：健康度页展示掩码字段与影子候选确认入口。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

test('HealthScore 展示生产掩码字段与疑似非生产候选面板', () => {
  const s = read('src/views/maintenance/HealthScore.vue');
  for (const text of [
    "t('疑似非生产候选（影子模式）')",
    "t('来自历史误报样本的结构化候选；确认前不影响评分与告警。')",
    "t('掩码原因')",
    "t('有效 / 排除样本')",
    "t('指标回退')",
    "t('掩码版本')",
    'confirmNonprodCandidate',
    'rejectNonprodCandidate',
    'getNonprodCandidates',
    'candidateFeatures(c)',
    "t('最近 14 天生产日历')",
    'productionCalendar',
    "t('生产日')",
    "t('非生产日')",
    'snapshotProduction',
  ]) {
    assert.ok(s.includes(text), `HealthScore 缺少 ${text}`);
  }
  const calSrc = s.slice(s.indexOf('hs-prod-calendar'), s.indexOf('hs-prod-hint'));
  assert.ok(calSrc.length > 0, '缺少生产日/非生产日日历条');
  const api = read('src/api/index.js');
  assert.ok(api.includes('/api/v1/equipment/nonprod/candidates'));
  assert.ok(api.includes("'/confirm'"));
  assert.ok(api.includes("'/reject'"));
});

test('预警详情展示非生产上下文证据', () => {
  const s = read('src/components/warning/WarningDetailModal.vue');
  assert.ok(s.includes("t('非生产上下文')"));
  assert.ok(s.includes('maskInfo'));
  assert.ok(s.includes("t('掩码原因：{r}'"));
  assert.ok(s.includes('maskInfo.usedFallbackMetric'));
});
