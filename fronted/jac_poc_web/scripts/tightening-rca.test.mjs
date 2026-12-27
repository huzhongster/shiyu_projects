/**
 * 拧紧判异根因分析交互回归：
 * - CPK 页按钮必须打开弹窗，不再跳转 /tightening/rootcause；
 * - API 封装使用快速 POST /tightening/rootcause/analyze + GET /rootcause/analysis；
 * - 弹窗先读缓存，未命中时轮询后台状态并清理定时器。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

test('CPK 页根因按钮打开弹窗而不是跳转 rootcause 页面', () => {
  const s = read('src/views/tightening/SpcChart.vue');
  assert.ok(s.includes('RootCauseAnalysisModal'));
  assert.ok(s.includes('openRootcause'));
  assert.ok(!s.includes('goRootcause'));
  assert.ok(!s.includes("path: '/tightening/rootcause'"));
  assert.ok(s.includes("t('根因分析')"));
  assert.ok(s.includes(':payload="rcaTarget"'));
});

test('根因分析 API 封装支持快速读取缓存与状态查询', () => {
  const s = read('src/api/index.js');
  assert.ok(s.includes('analyzeTighteningRootCause'));
  assert.ok(s.includes("tpath('/rootcause/analyze')"));
  assert.ok(s.includes('getTighteningRootCauseAnalysis'));
  assert.ok(s.includes("tpath('/rootcause/analysis')"));
  assert.ok(s.includes('timeout: 30000'));
  assert.ok(!s.includes('timeout: 150000'));
});

test('根因分析弹窗支持缓存展示、后台轮询与定时器清理', () => {
  const s = read('src/components/tightening/RootCauseAnalysisModal.vue');
  assert.ok(s.includes('getTighteningRootCauseAnalysis'));
  assert.ok(s.includes('schedulePoll'));
  assert.ok(s.includes('clearTimeout'));
  assert.ok(s.includes('POLL_INTERVAL_MS'));
  assert.ok(s.includes('force: true'));
  assert.ok(s.includes('viewStatus'));
  assert.ok(s.includes('后台正在生成根因分析'));
  assert.ok(s.includes('后台缓存结果'));
  assert.ok(s.includes('onBeforeUnmount'));
});

test('根因分析弹窗包含触发信息、根因结论、建议与知识依据', () => {
  const s = read('src/components/tightening/RootCauseAnalysisModal.vue');
  for (const text of [
    '触发信息',
    '触发设备',
    '触发时间',
    '判异现象',
    '根因结论',
    '触发原因',
    '下一步改进建议',
    '候选原因',
    '知识依据',
    '知识图谱路径',
    '匹配失效模式',
    '重新分析',
  ]) {
    assert.ok(s.includes(text), `弹窗缺少 ${text}`);
  }
  assert.ok(s.includes('analyzeTighteningRootCause'));
  assert.ok(s.includes('llmStatus'));
  assert.ok(s.includes('ti-rca-warning'));
});
