/**
 * 巡检告警闭环（/inspect/result）接入统一预警工单交互回归：
 * - 列表请求 with_warning=1 并渲染工单摘要；
 * - 动作走 warning API 与共享弹窗，不再使用旧 inspect 动作接口；
 * - 共享弹窗按工单业务域传递 domain，支持巡检列表跨域批量操作。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (p) => fs.readFileSync(path.join(ROOT, p), 'utf8');

test('巡检告警列表附带预警工单摘要并接入共享闭环弹窗', () => {
  const s = read('src/views/Inspect.vue');
  assert.ok(s.includes('getInspectAlarms'));
  assert.ok(s.includes('with_warning: 1'));
  assert.ok(s.includes('getWarningTicket'));
  assert.ok(s.includes('getWarningMeta'));
  assert.ok(s.includes('getWarningAssignees'));
  assert.ok(s.includes('sweepWarningTickets'));
  for (const text of [
    "t('确认并认领')",
    "t('派单')",
    "t('转派')",
    "t('闭环')",
    "t('回撤闭环')",
    "t('静默')",
    "t('详情')",
    '批量确认并认领',
    '批量闭环',
    '补跑超时回退',
    '区域静默',
    '责任人规则',
  ]) {
    assert.ok(s.includes(text), `缺少交互 ${text}`);
  }
  for (const comp of [
    'WarningActionModal',
    'WarningDetailModal',
    'WarningSilenceModal',
    'WarningOwnerRulesModal',
    'WarningBatchModal',
  ]) {
    assert.ok(s.includes(comp), `缺少共享组件 ${comp}`);
  }
  assert.ok(!s.includes('ackInspectAlarm'));
  assert.ok(!s.includes('muteInspectAlarm'));
  assert.ok(!s.includes('dispatchInspectAlarm'));
  assert.ok(!s.includes('closeInspectAlarm'));
  assert.ok(s.includes("ticketOf(a).actions?.confirm"));
  assert.ok(s.includes("ticketOf(a).actions?.close"));
  assert.ok(s.includes("ticketOf(a).actions?.dispatch"));
  assert.ok(s.includes("ticketOf(a).actions?.reassign"));
  assert.ok(s.includes("ticketOf(a).actions?.reopen"));
  assert.ok(s.includes("ticketOf(a).suppressed"));
  assert.ok(s.includes('notifyText(ticketOf(a))'));
  assert.ok(s.includes('statusTone(ticketOf(a).status)'));
  assert.ok(s.includes('ALM_STATUS_QUERY'));
});

test('巡检页面支持跨业务域筛选与运维操作', () => {
  const s = read('src/views/Inspect.vue');
  assert.ok(s.includes('OPS_DOMAINS'));
  assert.ok(s.includes("tightening_spc"));
  assert.ok(s.includes("supplier_spc"));
  assert.ok(s.includes("domain: wt.domain || 'paint'") || s.includes("summary.domain || 'paint'"));
  assert.ok(s.includes('silenceDomain'));
  assert.ok(s.includes(':domain="opsDomain"'));
  assert.ok(s.includes(':domain="silenceDomain"'));
  assert.ok(s.includes(':domain="actionState?.domain || \'paint\'"'));
});

test('共享预警弹窗按传入业务域调用 warning API', () => {
  const action = read('src/components/warning/WarningActionModal.vue');
  assert.ok(action.includes('const apiDomain = computed'));
  assert.ok(action.includes('apiDomain.value'));
  assert.ok(action.includes('getWarningOwnerCandidates(props.ticket.ticketNo, apiDomain.value)'));

  const detail = read('src/components/warning/WarningDetailModal.vue');
  assert.ok(detail.includes('const apiDomain = computed'));
  assert.ok(detail.includes('getWarningTicket(props.ticketNo, apiDomain.value)'));
  assert.ok(detail.includes('retryWarningNotification(n.id, apiDomain.value)'));

  const silence = read('src/components/warning/WarningSilenceModal.vue');
  assert.ok(silence.includes('const apiDomain = computed'));
  assert.ok(silence.includes('getWarningAreas(apiDomain.value)'));
  assert.ok(silence.includes('apiDomain.value'));

  const rules = read('src/components/warning/WarningOwnerRulesModal.vue');
  assert.ok(rules.includes('const apiDomain = computed'));
  assert.ok(rules.includes('getWarningOwnerRules(undefined, apiDomain.value)'));
  assert.ok(rules.includes('updateWarningOwnerRule('));

  const batch = read('src/components/warning/WarningBatchModal.vue');
  assert.ok(batch.includes('ticket.domain || props.domain'));
  assert.ok(batch.includes('batchConfirmWarning'));
  assert.ok(batch.includes('batchCloseWarning'));
  assert.ok(batch.includes('Object.entries(groups)'));
});
