/**
 * 报警中心接入预警工单闭环工作流回归：
 * - 只请求涂装巡检实例并附加 warningTicket 摘要；
 * - 行内动作走 warning API（确认认领/派单/转派/闭环/回撤/区域静默/详情通知）。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

test('报警中心只请求涂装巡检实例并附带预警工单摘要', () => {
  const s = read('src/views/AlarmCenter.vue');
  assert.ok(s.includes("pool: 'inspect'"));
  assert.ok(s.includes("kind: 'inspect'"));
  assert.ok(s.includes('inspect_kind: PAINT_ALARM_KINDS_CSV'));
  assert.ok(s.includes('days: 0'));
  assert.ok(s.includes('with_warning: 1'));
  assert.ok(!s.includes('历史剧本'));
  assert.ok(!s.includes('两池合并'));
  assert.ok(!s.includes('POOLS'));
  assert.ok(!s.includes('AppTabs'));
  assert.ok(!s.includes('getInspectStats'));
});

test('报警中心将查看设备异常按钮放到列表操作列，详情弹窗不再重复', () => {
  const center = read('src/views/AlarmCenter.vue');
  assert.ok(center.includes('evidenceJumpFor(a)'));
  assert.ok(center.includes('goEvidence(a)'));
  assert.ok(center.includes(':hide-evidence-jump="true"'));
  assert.ok(center.includes("alarm-evidence-btn"));
  const detail = read('src/components/warning/WarningDetailModal.vue');
  assert.ok(detail.includes('hideEvidenceJump'));
  assert.ok(detail.includes('evJump && !hideEvidenceJump'));
});

test('报警中心接入完整预警工单操作按钮与共享弹窗', () => {
  const s = read('src/views/AlarmCenter.vue');
  for (const text of [
    "t('确认并认领')",
    "t('派单')",
    "t('转派')",
    "t('闭环')",
    "t('回撤闭环')",
    "t('静默')",
    "t('详情')",
  ]) {
    assert.ok(s.includes(text), `缺少按钮 ${text}`);
  }
  assert.ok(s.includes('WarningActionModal'));
  assert.ok(s.includes('WarningDetailModal'));
  assert.ok(s.includes('WarningSilenceModal'));
  assert.ok(s.includes('WarningOwnerRulesModal'));
  assert.ok(s.includes('WarningBatchModal'));
  assert.ok(s.includes('批量确认并认领'));
  assert.ok(s.includes('补跑超时回退'));
  assert.ok(!s.includes('AlarmActionModal'));
  assert.ok(!s.includes('ackInspectAlarm'));
  assert.ok(s.includes('getWarningMeta'));
  assert.ok(s.includes('getWarningTicket'));
});

test('预警动作弹窗统一调用 warning 状态机与责任人/通知预览接口', () => {
  const s = read('src/components/warning/WarningActionModal.vue');
  for (const fn of [
    'confirmWarningTicket',
    'dispatchWarningTicket',
    'reassignWarningTicket',
    'closeWarningTicket',
    'reopenWarningTicket',
    'getWarningOwnerCandidates',
    'getWarningNotificationPreview',
  ]) {
    assert.ok(s.includes(fn), `缺少接口调用 ${fn}`);
  }
  assert.ok(s.includes('requestId'));
  assert.ok(s.includes('version'));
  assert.ok(s.includes('采用推荐'));
  assert.ok(s.includes('通知预览'));
  assert.ok(s.includes('转派原因'));
  assert.ok(s.includes('误报原因'));
  assert.ok(s.includes('闭环处置说明'));
});

test('预警详情弹窗展示通知记录与操作流水并支持重发/再次通知', () => {
  const s = read('src/components/warning/WarningDetailModal.vue');
  assert.ok(s.includes('getWarningTicket'));
  assert.ok(s.includes('notifyWarningTicket'));
  assert.ok(s.includes('retryWarningNotification'));
  assert.ok(s.includes('通知记录'));
  assert.ok(s.includes('操作流水'));
  assert.ok(s.includes('通知已加入队列'));
  assert.ok(s.includes('重发'));
  assert.ok(s.includes('再次通知责任人'));
});

test('区域静默弹窗复用 warning_silence 接口并支持预览/撤销', () => {
  const s = read('src/components/warning/WarningSilenceModal.vue');
  assert.ok(s.includes('getWarningAreas'));
  assert.ok(s.includes('previewWarningSilence'));
  assert.ok(s.includes('createWarningSilence'));
  assert.ok(s.includes('revokeWarningSilence'));
  assert.ok(s.includes('预览影响'));
  assert.ok(s.includes('撤销静默'));
});

test('批量动作与责任人规则弹窗复用 warning 接口', () => {
  const batch = read('src/components/warning/WarningBatchModal.vue');
  assert.ok(batch.includes('batchConfirmWarning'));
  assert.ok(batch.includes('batchCloseWarning'));
  assert.ok(batch.includes('requestId'));
  assert.ok(batch.includes('version'));
  const rules = read('src/components/warning/WarningOwnerRulesModal.vue');
  assert.ok(rules.includes('getWarningOwnerRules'));
  assert.ok(rules.includes('createWarningOwnerRule'));
  assert.ok(rules.includes('updateWarningOwnerRule'));
});

test('顶栏报警计数与报警中心列表同源（涂装巡检实例）', () => {
  const s = read('src/App.vue');
  assert.ok(s.includes("pool: 'inspect'"));
  assert.ok(s.includes("kind: 'inspect'"));
  assert.ok(s.includes('inspect_kind: PAINT_ALARM_KINDS_CSV'));
  assert.ok(s.includes('days: 0'));
});

test('报警中心仅限定涂装喷涂 5 类业务类型', async () => {
  const scope = await import('../src/config/alarmScope.js');
  assert.deepEqual(scope.PAINT_ALARM_KINDS, ['spc', 'cpk', 'equipment', 'ts_limit', 'ts_anomaly']);
  assert.ok(!scope.PAINT_ALARM_KINDS.includes('tightening_spc'));
  assert.ok(!scope.PAINT_ALARM_KINDS.includes('supplier'));
  assert.ok(!scope.PAINT_ALARM_KINDS.includes('rectify'));
  const center = read('src/views/AlarmCenter.vue');
  assert.ok(center.includes('inspect_kind: PAINT_ALARM_KINDS_CSV'));
});
