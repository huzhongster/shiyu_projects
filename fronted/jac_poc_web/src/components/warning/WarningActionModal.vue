<template>
  <AppModal :open="open" :title="modalTitle" body-class="wfa-body" @close="close">
    <div v-if="ticket" class="wfa-body">
      <div class="wfa-target">
        <b class="mono">{{ ticket.ticketNo }}</b>
        <span>· {{ ticket.deviceCode || ticket.entity || '—' }}</span>
        <span class="wfa-mini">{{ ticket.title || '' }}</span>
      </div>

      <!-- 确认并认领 -->
      <template v-if="mode === 'confirm'">
        <div class="wfa-field">
          <label>{{ t('处理时限') }} <b class="wfa-required">*</b></label>
          <div class="wfa-presets">
            <button v-for="p in duePresets" :key="p.minutes" type="button" class="wfa-preset"
                    :class="{ on: form.duePreset === String(p.minutes) }"
                    @click="form.duePreset = String(p.minutes)">{{ p.label }}</button>
            <button type="button" class="wfa-preset" :class="{ on: form.duePreset === 'custom' }"
                    @click="form.duePreset = 'custom'">{{ t('自定义') }}</button>
          </div>
          <input v-if="form.duePreset === 'custom'" v-model="form.customDue" type="datetime-local" class="wfa-input" />
          <p class="wfa-help">{{ t('确认后你将成为处理人；超时未处理将自动退回待处理并通知你。') }}</p>
        </div>
        <div class="wfa-field">
          <label>{{ t('确认说明（可选）') }}</label>
          <textarea v-model.trim="form.note" class="wfa-textarea" rows="2" maxlength="500"
                    :placeholder="t('例如：已联系设备工程师现场确认')"></textarea>
        </div>
      </template>

      <!-- 闭环 -->
      <template v-else-if="mode === 'close'">
        <div v-if="rectifyBlocked" class="wfa-warn">
          {{ t('该工单已派单，关联整改单 {rw} 当前状态为 {status}，需整改单闭环后才能闭环预警工单。',
            { rw: ticket.rwNo, status: ticket.linkedRectify?.status || t('未闭环') }) }}
        </div>
        <div class="wfa-field">
          <label>{{ t('闭环类型') }} <b class="wfa-required">*</b></label>
          <div class="wfa-presets">
            <button v-for="ct in closeTypes" :key="ct.code" type="button" class="wfa-preset"
                    :class="{ on: form.closeType === ct.code, danger: ct.code === '误报' && form.closeType === ct.code }"
                    @click="setCloseType(ct.code)">{{ ct.label || ct.code }}</button>
          </div>
        </div>
        <div v-if="activeCloseType && activeCloseType.requiresReason" class="wfa-field">
          <label>{{ t('误报原因') }} <b class="wfa-required">*</b></label>
          <select v-model="form.reasonCode" class="wfa-input">
            <option value="">{{ t('请选择原因码') }}</option>
            <option v-for="rc in activeCloseType.reasonCodes || []" :key="rc.code" :value="rc.code">
              {{ rc.label || rc.code }}
            </option>
          </select>
        </div>
        <div class="wfa-field">
          <label>{{ t('闭环处置说明') }} <b class="wfa-required">*</b></label>
          <textarea v-model.trim="form.note" class="wfa-textarea" rows="3" maxlength="1000"
                    :placeholder="t('必填：说明已采取的措施或误报依据')"></textarea>
        </div>
      </template>

      <!-- 派单 / 转派 -->
      <template v-else-if="mode === 'dispatch' || mode === 'reassign'">
        <div class="wfa-target wfa-target--owner">
          <span v-if="mode === 'reassign'">{{ t('当前处理人') }} {{ ticket.assigneeName || '—' }}</span>
          <span v-else>{{ t('当前待办') }} {{ ticket.status || '—' }}</span>
        </div>
        <div v-if="candidateLoading" class="wfa-help">{{ t('正在读取责任人推荐…') }}</div>
        <template v-else>
          <div v-if="recommended && (mode === 'dispatch' || recommended.uid !== ticket.assigneeUid)" class="wfa-reco">
            <div class="wfa-reco__top">
              <div>
                <span class="wfa-reco__eyebrow">{{ mode === 'reassign' ? t('规则推荐') : t('推荐主责人') }}</span>
                <b>{{ recommended.name }} · {{ recommended.dept || t('未维护部门') }}</b>
                <div class="wfa-mini">
                  {{ recommended.basis }} · {{ channelSummary(t, recommended) || t('无可用渠道') }} · {{ t('当前待办 {n} 单', { n: recommended.openCount || 0 }) }}
                </div>
              </div>
              <button class="btn btn-sm" type="button" @click="applyRecommendation">{{ t('采用推荐') }}</button>
            </div>
          </div>
          <div v-if="conflicts && conflicts.length" class="wfa-warn">
            {{ mode === 'dispatch' ? t('命中多条同级责任人规则且主责人不同，请人工选择：') : t('责任人规则存在冲突，请人工选择。') }}
            <span v-for="c in conflicts" :key="c.ruleId" class="wfa-chip">{{ c.primaryName }}（{{ c.basis }}）</span>
          </div>
          <p v-else-if="!recommended && candidateReason" class="wfa-help">{{ candidateReason }}</p>

          <div class="wfa-field">
            <label>{{ mode === 'reassign' ? t('新主责人') : t('主责人') }} <b class="wfa-required">*</b></label>
            <select :value="form.assigneeUid" class="wfa-input" @change="onAssigneeChange($event.target.value)">
              <option value="">{{ t('请选择主责人') }}</option>
              <option v-for="u in candidates" :key="u.uid" :value="u.uid" :disabled="!u.eligible">
                {{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}（{{ channelSummary(t, u) || t('无可用渠道') }}）{{ u.eligible ? '' : ' · ' + t('不可指派') }}
              </option>
            </select>
          </div>
          <div v-if="form.assigneeUid && selectedCandidate && !selectedCandidate.eligible" class="wfa-warn">
            {{ (selectedCandidate.reasons || []).join('；') }}
          </div>
          <div v-if="selectedCandidate" class="wfa-owner-card">
            <div><span>{{ t('责任部门') }}</span><b>{{ selectedCandidate.dept || '—' }}</b></div>
            <div><span>{{ t('可用渠道') }}</span><b>{{ channelSummary(t, selectedCandidate) || '—' }}</b></div>
            <div><span>{{ t('当前未闭环') }}</span><b>{{ selectedCandidate.openCount || 0 }} {{ t('单') }}</b></div>
          </div>
          <div class="wfa-field">
            <label>{{ t('备份人（可选）') }}</label>
            <select :value="form.backupUid" class="wfa-input" @change="onBackupChange($event.target.value)">
              <option value="">{{ t('不设置备份人') }}</option>
              <option v-for="u in backupCandidates" :key="u.uid" :value="u.uid">
                {{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}
              </option>
            </select>
            <p class="wfa-help">{{ t('备份人接收知会与升级提醒，不因此获得闭环权限。') }}</p>
          </div>

          <template v-if="mode === 'dispatch'">
            <div class="wfa-field">
              <label>{{ t('计划完成时间') }} <b class="wfa-required">*</b></label>
              <input v-model="form.planFinish" type="date" class="wfa-input" />
            </div>
            <div class="wfa-field">
              <label>{{ t('初始整改措施') }}</label>
              <textarea v-model.trim="form.measure" class="wfa-textarea" rows="2" maxlength="1000"
                        :placeholder="t('缺省带入预警详情')"></textarea>
            </div>
            <div class="wfa-field">
              <label>{{ t('派单说明（可选）') }}</label>
              <input v-model.trim="form.note" class="wfa-input" maxlength="500" />
            </div>
          </template>
          <template v-else>
            <div class="wfa-field">
              <label>{{ t('新处理时限（可选）') }}</label>
              <input v-model="form.dueAt" type="datetime-local" class="wfa-input" />
              <p class="wfa-help">{{ t('不修改则保留原时限；原时限已过则按默认时限重算。') }}</p>
            </div>
            <div class="wfa-field">
              <label>{{ t('转派原因') }} <b class="wfa-required">*</b></label>
              <textarea v-model.trim="form.reason" class="wfa-textarea" rows="2" maxlength="500"
                        :placeholder="t('例如：原处理人临时调班')"></textarea>
            </div>
          </template>

          <div v-if="preview" class="wfa-preview">
            <div class="wfa-preview__title">{{ t('通知预览') }}</div>
            <div v-for="item in previewItems" :key="item.key" class="wfa-preview__row">
              <b>{{ item.name }}</b>
              <span class="wfa-mini">{{ item.roleLabel }}</span>
              <template v-if="item.selected && item.selected.length">
                <span v-for="ch in item.selected" :key="ch" class="tag tag-blue">{{ channelLabel(t, ch) }}</span>
              </template>
              <span v-else class="wfa-mini wfa-mini--warn">{{ t('当前无可用渠道，将记录为无法触达') }}</span>
            </div>
            <div v-for="w in preview.warnings || []" :key="w" class="wfa-mini wfa-mini--warn">{{ w }}</div>
          </div>
          <p class="wfa-help">
            {{ mode === 'dispatch'
              ? t('派单会创建一张关联整改工单；提交后将按等级通知主责人，整改工单闭环后当前工单才能闭环。')
              : t('转派会通知新主责人与原主责人，并取消原主责人尚未发送的提醒。') }}
          </p>
        </template>
      </template>

      <!-- 回撤 -->
      <template v-else-if="mode === 'reopen'">
        <div class="wfa-target wfa-target--owner">
          {{ t('原闭环') }} {{ ticket.closeType || '—' }} / {{ ticket.closedByName || '—' }}
        </div>
        <div class="wfa-warn">
          {{ t('回撤会作废最近一次闭环记录（保留流水），把工单恢复到处理中；不会自动重开关联整改工单或撤销知识库文档。') }}
        </div>
        <div class="wfa-field">
          <label>{{ t('回撤原因') }} <b class="wfa-required">*</b></label>
          <textarea v-model.trim="form.reason" class="wfa-textarea" rows="3" maxlength="500"
                    :placeholder="t('必填：说明为什么需要撤销这次闭环')"></textarea>
        </div>
      </template>

      <div v-if="error" class="wfa-error">{{ error }}</div>
    </div>

    <template #footer>
      <button class="btn btn-sm" type="button" :disabled="busy" @click="close">{{ t('取消') }}</button>
      <button class="btn btn-sm btn-primary" type="button" :disabled="submitDisabled" @click="submit">
        {{ busy ? t('提交中…') : submitLabel }}
      </button>
    </template>
  </AppModal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue';
import AppModal from '@/components/ui/AppModal.vue';
import {
  closeWarningTicket,
  confirmWarningTicket,
  dispatchWarningTicket,
  getWarningNotificationPreview,
  getWarningOwnerCandidates,
  reassignWarningTicket,
  reopenWarningTicket,
} from '@/api';
import {
  addDays,
  channelLabel,
  channelSummary,
  errMsg,
  nextRequestId,
  toApiTime,
} from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: 'confirm' },
  ticket: { type: Object, default: null },
  meta: { type: Object, default: () => ({}) },
  assignees: { type: Array, default: () => [] },
  domain: { type: String, default: '' },
});
const emit = defineEmits(['close', 'done', 'stale']);
const { t } = useLocale();
const apiDomain = computed(() => props.domain || props.ticket?.domain || 'paint');

const busy = ref(false);
const error = ref('');
const requestId = ref('');
const candidateLoading = ref(false);
const candidates = ref([]);
const recommended = ref(null);
const conflicts = ref([]);
const candidateReason = ref('');
const preview = ref(null);
const form = reactive({
  duePreset: '120',
  customDue: '',
  note: '',
  closeType: '',
  reasonCode: '',
  assigneeUid: '',
  backupUid: '',
  ownerRuleId: null,
  planFinish: '',
  measure: '',
  dueAt: '',
  reason: '',
});

const titleLabel = computed(() => ({
  confirm: t('确认并认领'),
  close: t('工单闭环'),
  dispatch: t('派单至整改工单'),
  reassign: t('转派处理人'),
  reopen: t('回撤误提交的闭环'),
}[props.mode] || t('预警工单操作')));
const modalTitle = computed(() => {
  const no = props.ticket?.ticketNo || '';
  return no ? `${titleLabel.value} · ${no}` : titleLabel.value;
});
const duePresets = computed(() => props.meta?.duePresets || [
  { minutes: 30, label: '30 分钟' }, { minutes: 120, label: '2 小时' },
  { minutes: 240, label: '4 小时' }, { minutes: 480, label: '8 小时' },
  { minutes: 1440, label: '24 小时' },
]);
const closeTypes = computed(() => props.meta?.closeTypes || [
  { code: '已处置', label: t('已处置') },
  { code: '误报', label: t('误报'), requiresReason: true, reasonCodes: [] },
]);
const activeCloseType = computed(() => closeTypes.value.find((x) => x.code === form.closeType) || null);
const selectedCandidate = computed(() => candidates.value.find((u) => u.uid === form.assigneeUid) || null);
const backupCandidates = computed(() => candidates.value.filter((u) => u.uid !== form.assigneeUid && u.eligible !== false));
const previewItems = computed(() => {
  const p = preview.value || {};
  const out = [];
  if (p.primary) out.push({ key: 'primary', name: p.primary.name || t('主责人'), roleLabel: t('主责人'), selected: p.primary.selected || [] });
  if (p.backup) out.push({ key: 'backup', name: p.backup.name || t('备份人'), roleLabel: t('备份人'), selected: p.backup.selected || [] });
  return out;
});
const rectifyBlocked = computed(() => {
  const r = props.ticket?.linkedRectify;
  return Boolean(r && r.status && r.status !== '已闭环');
});
const submitLabel = computed(() => ({
  confirm: t('确认并认领'),
  close: t('提交闭环'),
  dispatch: t('确认派单'),
  reassign: t('确认转派'),
  reopen: t('确认回撤'),
}[props.mode] || t('提交')));
const submitDisabled = computed(() => {
  if (busy.value || !props.ticket) return true;
  if (props.mode === 'confirm') return form.duePreset === 'custom' && !form.customDue;
  if (props.mode === 'close') {
    if (rectifyBlocked.value) return true;
    if (!form.note.trim()) return true;
    if (activeCloseType.value?.requiresReason && !form.reasonCode) return true;
    return false;
  }
  if (props.mode === 'dispatch') {
    return !form.assigneeUid || !form.planFinish
      || (selectedCandidate.value && selectedCandidate.value.eligible === false);
  }
  if (props.mode === 'reassign') {
    return !form.assigneeUid || form.assigneeUid === props.ticket.assigneeUid
      || !form.reason.trim()
      || (selectedCandidate.value && selectedCandidate.value.eligible === false);
  }
  if (props.mode === 'reopen') return !form.reason.trim();
  return false;
});

function resetForm() {
  const meta = props.meta || {};
  form.duePreset = String(meta.defaultDueMinutes || 120);
  form.customDue = '';
  form.note = '';
  const firstType = (meta.closeTypes || [])[0]?.code || '已处置';
  form.closeType = firstType;
  form.reasonCode = '';
  form.assigneeUid = '';
  form.backupUid = '';
  form.ownerRuleId = null;
  form.planFinish = addDays(new Date().toISOString().slice(0, 10), 3);
  form.measure = props.ticket?.detail || '';
  form.dueAt = '';
  form.reason = '';
  error.value = '';
  requestId.value = nextRequestId(props.mode);
  candidates.value = props.assignees || [];
  recommended.value = null;
  conflicts.value = [];
  candidateReason.value = '';
  preview.value = null;
  candidateLoading.value = false;
}

async function loadCandidates() {
  if (!props.ticket?.ticketNo) return;
  candidateLoading.value = true;
  error.value = '';
  try {
    const data = await getWarningOwnerCandidates(props.ticket.ticketNo, apiDomain.value);
    candidates.value = data.candidates || candidates.value;
    recommended.value = data.recommended || null;
    conflicts.value = data.conflicts || [];
    candidateReason.value = data.reason || '';
  } catch (e) {
    candidateReason.value = errMsg(e);
  } finally {
    candidateLoading.value = false;
  }
  await loadPreview();
}

async function loadPreview() {
  if (!props.ticket?.ticketNo || !form.assigneeUid) {
    preview.value = null;
    return;
  }
  try {
    preview.value = await getWarningNotificationPreview(props.ticket.ticketNo, {
      assignee_uid: form.assigneeUid,
      backup_uid: form.backupUid || '',
    }, apiDomain.value);
  } catch (e) {
    preview.value = null;
  }
}

function applyRecommendation() {
  if (!recommended.value) return;
  form.assigneeUid = recommended.value.uid;
  form.ownerRuleId = recommended.value.ruleId || null;
  if (form.backupUid === form.assigneeUid) form.backupUid = '';
  loadPreview();
}

function onAssigneeChange(uid) {
  form.assigneeUid = uid || '';
  form.ownerRuleId = null;
  if (form.backupUid === uid) form.backupUid = '';
  loadPreview();
}

function onBackupChange(uid) {
  form.backupUid = uid || '';
  loadPreview();
}

function setCloseType(code) {
  form.closeType = code;
  form.reasonCode = '';
}

function close() {
  if (busy.value) return;
  emit('close');
}

async function submit() {
  if (!props.ticket || submitDisabled.value) return;
  error.value = '';
  busy.value = true;
  const ticket = props.ticket;
  try {
    let message = '';
    if (props.mode === 'confirm') {
      const due = form.duePreset === 'custom'
        ? { dueAt: toApiTime(form.customDue) }
        : { dueMinutes: Number(form.duePreset) };
      await confirmWarningTicket(ticket.ticketNo, {
        requestId: requestId.value, version: ticket.version, ...due, note: form.note || '',
      }, apiDomain.value);
      message = t('已确认并认领，处理人已更新');
    } else if (props.mode === 'close') {
      await closeWarningTicket(ticket.ticketNo, {
        requestId: requestId.value, version: ticket.version,
        closeType: form.closeType, reasonCode: form.reasonCode || undefined, note: form.note,
      }, apiDomain.value);
      message = t('工单已闭环，处置说明已记录');
    } else if (props.mode === 'dispatch') {
      const res = await dispatchWarningTicket(ticket.ticketNo, {
        requestId: requestId.value, version: ticket.version,
        assigneeUid: form.assigneeUid,
        backupAssigneeUid: form.backupUid || undefined,
        ownerRuleId: form.ownerRuleId || undefined,
        measure: form.measure || undefined,
        planFinish: form.planFinish,
        note: form.note || '',
      }, apiDomain.value);
      const rw = res?.rwNo || res?.rw_no || '';
      message = t('派单成功，已生成关联整改工单并加入通知队列')
        + (rw ? `（${rw}）` : '');
    } else if (props.mode === 'reassign') {
      await reassignWarningTicket(ticket.ticketNo, {
        requestId: requestId.value, version: ticket.version,
        assigneeUid: form.assigneeUid,
        backupAssigneeUid: form.backupUid || undefined,
        dueAt: toApiTime(form.dueAt),
        reason: form.reason,
      }, apiDomain.value);
      message = t('已转派，新主责人已收到通知，原主责人未发送提醒已取消');
    } else if (props.mode === 'reopen') {
      await reopenWarningTicket(ticket.ticketNo, {
        requestId: requestId.value, version: ticket.version, reason: form.reason,
      }, apiDomain.value);
      message = t('闭环已回撤，原闭环记录保留为作废流水');
    }
    emit('done', { message, mode: props.mode, ticket });
  } catch (e) {
    error.value = errMsg(e);
    if (e && (e.status === 409 || e.code === 40901)) emit('stale');
  } finally {
    busy.value = false;
  }
}

watch(
  () => [props.open, props.mode, props.ticket?.ticketNo, props.ticket?.version, props.domain],
  ([open]) => {
    if (!open) return;
    resetForm();
    if (props.mode === 'dispatch' || props.mode === 'reassign') loadCandidates();
  },
  { immediate: true },
);
</script>

<style scoped>
.wfa-body { display: flex; flex-direction: column; gap: 11px; }
:deep(.modal:has(.wfa-body)) { width: min(820px, 96vw); max-width: 820px; }
.wfa-target {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-bg-fill);
  font-size: var(--fs-sm);
}
.wfa-target--owner { color: var(--c-text-2); }
.wfa-mini { font-size: var(--fs-xs); color: var(--c-text-3); line-height: 1.5; }
.wfa-mini--warn { color: var(--c-warning); }
.wfa-field { display: flex; flex-direction: column; gap: 6px; }
.wfa-field > label { font-size: var(--fs-sm); color: var(--c-text-2); font-weight: 700; }
.wfa-required { color: var(--c-danger); }
.wfa-input, .wfa-textarea {
  width: 100%; border: 1px solid var(--c-line-strong); border-radius: var(--r-md);
  background: var(--c-bg); color: var(--c-text-1); font: inherit; font-size: var(--fs-sm);
  padding: 8px 10px; box-sizing: border-box;
}
.wfa-textarea { resize: vertical; line-height: 1.55; }
.wfa-input:focus, .wfa-textarea:focus { outline: 2px solid var(--c-primary); border-color: var(--c-primary); }
.wfa-help { margin: 0; font-size: var(--fs-xs); line-height: 1.55; color: var(--c-text-3); }
.wfa-presets { display: flex; flex-wrap: wrap; gap: 6px; }
.wfa-preset {
  border: 1px solid var(--c-line-strong); background: var(--c-bg); color: var(--c-text-2);
  border-radius: 999px; padding: 5px 12px; font: inherit; font-size: var(--fs-xs); cursor: pointer;
}
.wfa-preset:hover { border-color: var(--c-primary); }
.wfa-preset.on { border-color: var(--c-primary); background: var(--c-primary-10); color: var(--c-primary); font-weight: 700; }
.wfa-preset.on.danger { border-color: var(--c-danger); background: var(--c-danger-bg); color: var(--c-danger); }
.wfa-warn {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-warning-bg);
  color: var(--c-text-2); font-size: var(--fs-xs); line-height: 1.6; border-left: 3px solid var(--c-warning);
}
.wfa-error {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg);
  color: var(--c-danger); font-size: var(--fs-sm); line-height: 1.55;
}
.wfa-reco { padding: 9px 10px; border: 1px solid var(--c-primary-20); border-radius: var(--r-md); background: var(--c-primary-05); }
.wfa-reco__top { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
.wfa-reco__eyebrow { display: block; font-size: var(--fs-xs); color: var(--c-primary); font-weight: 700; margin-bottom: 3px; }
.wfa-reco b { display: block; font-size: var(--fs-sm); color: var(--c-text-1); }
.wfa-owner-card {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px;
  padding: 9px 10px; border-radius: var(--r-sm); background: var(--c-bg-fill);
}
.wfa-owner-card > div { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.wfa-owner-card span { font-size: var(--fs-xs); color: var(--c-text-3); }
.wfa-owner-card b { font-size: var(--fs-sm); color: var(--c-text-1); word-break: break-word; }
.wfa-preview {
  padding: 9px 10px; border: 1px solid var(--c-line); border-radius: var(--r-sm);
  background: var(--c-bg-fill); display: flex; flex-direction: column; gap: 6px;
}
.wfa-preview__title { font-size: var(--fs-xs); font-weight: 700; color: var(--c-text-2); }
.wfa-preview__row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: var(--fs-xs); }
.wfa-chip {
  display: inline-block; margin: 3px 4px 0 0; padding: 2px 7px; border-radius: 999px;
  font-size: var(--fs-xs); background: var(--c-bg); border: 1px solid var(--c-line); color: var(--c-text-2);
}
@media (max-width: 720px) {
  .wfa-owner-card { grid-template-columns: 1fr; }
}
</style>
