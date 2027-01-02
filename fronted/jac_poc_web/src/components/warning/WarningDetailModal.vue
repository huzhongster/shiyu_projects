<template>
  <AppModal :open="open" :title="modalTitle" body-class="wfd-body" @close="close">
    <div v-if="loading" class="wfd-loading">{{ t('加载工单详情…') }}</div>
    <div v-else-if="loadError" class="wfd-error">{{ loadError }}</div>
    <div v-else-if="detail" class="wfd-detail">
      <div class="wfd-top">
        <div class="wfd-device">
          <b class="mono">{{ detail.deviceCode || '—' }}</b>
          <span>{{ detail.deviceName || detail.entity || '—' }}</span>
          <span class="tag tag-gray">{{ detail.areaName || t('区域未识别') }}</span>
          <span class="tag" :class="lvlTag(detail.level)">{{ detail.level || '—' }}</span>
          <span class="tag" :class="statusTone(detail.status)">{{ detail.status || '—' }}</span>
        </div>
        <button v-if="evJump && !hideEvidenceJump" class="btn btn-sm btn-primary" type="button" @click="goEvidence">
          {{ evJump.label }}
        </button>
      </div>

      <div class="wfd-grid">
        <div><span>{{ t('告警编号') }}</span><b class="mono">{{ detail.alarmId || '—' }}</b></div>
        <div><span>{{ t('工单号') }}</span><b class="mono">{{ detail.ticketNo || '—' }}</b></div>
        <div><span>{{ t('发生时间') }}</span><b>{{ detail.occurredAt || '—' }}</b></div>
        <div><span>{{ t('异常时段') }}</span><b>{{ shortTime(detail.windowStart) }} ~ {{ shortTime(detail.windowEnd) }}</b></div>
        <div><span>{{ t('类型 / 规则') }}</span><b>{{ detail.kindName || '—' }} {{ detail.ruleCode || '' }}</b></div>
        <div><span>{{ t('主责人 / 部门') }}</span><b>{{ detail.assigneeName || '—' }}{{ detail.assigneeDept ? ' · ' + detail.assigneeDept : '' }}</b></div>
        <div><span>{{ t('责任来源 / 备份') }}</span><b>{{ sourceLabel(t, detail.assignSource) || '—' }}{{ detail.backupAssigneeName ? ' · ' + t('备份 {n}', { n: detail.backupAssigneeName }) : '' }}</b></div>
        <div><span>{{ t('处理时限') }}</span><b>{{ detail.handleDueAt || '—' }}<template v-if="detail.overdue"> · {{ t('已超时') }}</template></b></div>
        <div><span>{{ t('关联整改单') }}</span><b>{{ detail.rwNo || '—' }}<template v-if="detail.linkedRectify"> · {{ detail.linkedRectify.status }}</template></b></div>
        <div><span>{{ t('状态说明') }}</span><b>{{ detail.status || '—' }}</b></div>
      </div>

      <div class="wfd-block">
        <span>{{ t('预警说明') }}</span>
        <p>{{ detail.title || '—' }}</p>
        <p class="wfd-mini">{{ detail.detail || '—' }}</p>
      </div>

      <div v-if="maskInfo" class="wfd-block">
        <span>{{ t('非生产上下文') }}</span>
        <p>
          {{ t('生产状态：{s}', { s: maskInfo.productionStatus }) }}
          <template v-if="maskInfo.maskReason"> · {{ t('掩码原因：{r}', { r: maskInfo.maskReason }) }}</template>
        </p>
        <p v-if="maskInfo.activeSamples != null" class="wfd-mini">
          {{ t('有效 / 排除样本') }}：{{ maskInfo.activeSamples ?? 0 }} / {{ maskInfo.excludedSamples ?? 0 }}
          <template v-if="maskInfo.usedFallbackMetric"> · {{ t('指标回退') }}</template>
          <template v-if="maskInfo.maskVersion"> · {{ t('掩码版本') }} {{ maskInfo.maskVersion }}</template>
        </p>
        <p v-if="maskInfo.manualOverride" class="wfd-mini">
          {{ t('手动覆盖') }}：{{ maskInfo.manualOverride.productionDay ? t('生产日') : t('非生产日') }}
          <template v-if="maskInfo.manualOverride.reasonLabel || maskInfo.manualOverride.reasonCode">
            · {{ maskInfo.manualOverride.reasonLabel || maskInfo.manualOverride.reasonCode }}
          </template>
          <template v-if="maskInfo.manualOverride.updatedBy"> · {{ maskInfo.manualOverride.updatedBy }}</template>
        </p>
      </div>

      <div v-if="detail.closeType" class="wfd-block">
        <span>{{ t('闭环结论') }}</span>
        <p><b>{{ detail.closeType }}</b> · {{ detail.closedByName || '—' }} · {{ detail.closedAt || '—' }}</p>
        <p>{{ detail.closeNote || '—' }}</p>
      </div>

      <div class="wfd-block">
        <span>{{ t('通知记录') }}<template v-if="(detail.notifications || []).length"> · {{ detail.notifications.length }}</template></span>
        <div v-if="!(detail.notifications || []).length" class="wfd-help">{{ t('暂无通知记录') }}</div>
        <div v-else class="wfd-table-wrap">
          <table class="wfd-table">
            <thead>
              <tr>
                <th>{{ t('事件') }}</th>
                <th>{{ t('渠道') }}</th>
                <th>{{ t('接收人') }}</th>
                <th>{{ t('状态') }}</th>
                <th>{{ t('操作') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="n in detail.notifications" :key="n.id">
                <td>
                  {{ n.eventLabel }}
                  <div v-if="n.cancelReason" class="wfd-mini">{{ n.cancelReason }}</div>
                </td>
                <td>{{ n.channelLabel }}</td>
                <td>
                  {{ n.recipientName || '—' }}
                  <div v-if="n.targetMasked" class="wfd-mini">{{ n.targetMasked }}</div>
                </td>
                <td>
                  <span class="tag" :class="notifyTone(n.status)">{{ n.statusLabel }}</span>
                  <div v-if="n.lastError" class="wfd-mini wfd-mini--warn" :title="n.lastError">{{ n.lastError }}</div>
                  <div v-if="n.attempts" class="wfd-mini">{{ t('尝试 {n} 次', { n: n.attempts }) }}</div>
                </td>
                <td>
                  <button v-if="canRetry(n)" class="btn btn-sm" type="button" :disabled="notifyBusy" @click="retryNotify(n)">
                    {{ t('重发') }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="wfd-block">
        <span>{{ t('操作流水') }}</span>
        <div class="wfd-timeline">
          <div v-for="a in detail.timeline || []" :key="a.id" class="wfd-timeline__item">
            <i :class="{ voided: a.voidedByActionId }"></i>
            <div>
              <b>{{ actionLabel(t, a.action) }}</b>
              <span>{{ a.at }} · {{ a.actorName || t('系统') }}</span>
              <p v-if="a.note">{{ a.note }}<template v-if="a.reasonCode"> · {{ a.reasonCode }}</template></p>
              <p v-if="a.voidedByActionId" class="wfd-mini wfd-mini--warn">{{ t('该闭环已被回撤作废') }}</p>
            </div>
          </div>
          <div v-if="!(detail.timeline || []).length" class="wfd-help">{{ t('暂无操作流水') }}</div>
        </div>
      </div>

      <div v-if="notice" class="wfd-notice">{{ notice }}</div>
      <div v-if="actionError" class="wfd-error">{{ actionError }}</div>
    </div>

    <template #footer>
      <button v-if="canNotify" class="btn btn-sm" type="button" :disabled="notifyBusy || !detail"
              @click="notifyCurrentOwner">
        {{ notifyBusy ? t('提交中…') : t('再次通知责任人') }}
      </button>
      <button class="btn btn-sm" type="button" @click="close">{{ t('关闭') }}</button>
    </template>
  </AppModal>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import AppModal from '@/components/ui/AppModal.vue';
import {
  getWarningTicket,
  notifyWarningTicket,
  retryWarningNotification,
} from '@/api';
import { hasPermission } from '@/store/auth';
import { lvlTag } from '@/utils/format';
import {
  actionLabel,
  errMsg,
  evidenceJump,
  nextRequestId,
  notifyTone,
  shortTime,
  sourceLabel,
  statusTone,
} from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  ticketNo: { type: String, default: '' },
  alarm: { type: Object, default: null },
  meta: { type: Object, default: () => ({}) },
  domain: { type: String, default: '' },
  hideEvidenceJump: { type: Boolean, default: false },
});
const emit = defineEmits(['close', 'changed']);
const { t } = useLocale();
const router = useRouter();
const apiDomain = computed(() => (
  props.domain || props.alarm?.warningTicket?.domain || 'paint'
));

const detail = ref(null);
const loading = ref(false);
const loadError = ref('');
const actionError = ref('');
const notice = ref('');
const notifyBusy = ref(false);

const modalTitle = computed(() => {
  const no = detail.value?.ticketNo || props.ticketNo;
  return no ? `${t('预警工单')} ${no}` : t('预警工单详情');
});
const evJump = computed(() => evidenceJump(t, detail.value));
const maskInfo = computed(() => {
  const payload = detail.value && detail.value.payload;
  if (!payload || typeof payload !== 'object') return null;
  const m = (payload.mask && typeof payload.mask === 'object') ? payload.mask : payload;
  if (!m.productionStatus && !m.maskReason && !m.maskVersion) return null;
  return {
    productionStatus: m.productionStatus || 'production',
    maskReason: m.maskReason || null,
    activeSamples: m.activeSamples ?? null,
    excludedSamples: m.excludedSamples ?? null,
    usedFallbackMetric: Boolean(m.usedFallbackMetric),
    maskVersion: m.maskVersion || null,
    calendarSource: m.calendarSource || null,
    manualOverride: (m.manualOverride && typeof m.manualOverride === 'object') ? m.manualOverride : null,
  };
});

function hasPerm(permission) {
  const list = (props.meta && props.meta.permissions) || [];
  return list.includes(permission) || hasPermission(permission);
}

const canNotify = computed(() => Boolean(
  detail.value && detail.value.assigneeUid && detail.value.status !== '已闭环'
  && hasPerm('warning:dispatch')
));

function canRetry(n) {
  return hasPerm('warning:config')
    && ['failed', 'dead', 'blocked', 'unknown'].includes(n && n.status);
}

function close() {
  if (notifyBusy.value) return;
  emit('close');
}

function goEvidence() {
  if (!evJump.value) return;
  router.push({ path: evJump.value.path, query: evJump.value.query });
}

async function load() {
  if (!props.open || !props.ticketNo) return;
  loading.value = true;
  loadError.value = '';
  actionError.value = '';
  notice.value = '';
  detail.value = null;
  try {
    detail.value = await getWarningTicket(props.ticketNo, apiDomain.value);
  } catch (e) {
    loadError.value = errMsg(e);
  } finally {
    loading.value = false;
  }
}

async function refreshDetail() {
  try {
    detail.value = await getWarningTicket(props.ticketNo, apiDomain.value);
  } catch (e) {
    actionError.value = errMsg(e);
  }
}

async function notifyCurrentOwner() {
  if (!detail.value || notifyBusy.value) return;
  notifyBusy.value = true;
  actionError.value = '';
  notice.value = '';
  try {
    const res = await notifyWarningTicket(
      detail.value.ticketNo, { requestId: nextRequestId('nt') }, apiDomain.value,
    );
    notice.value = t('通知已加入队列（{n} 条）', { n: res.enqueued || 0 });
    await refreshDetail();
    emit('changed');
  } catch (e) {
    actionError.value = errMsg(e);
  } finally {
    notifyBusy.value = false;
  }
}

async function retryNotify(n) {
  if (!detail.value || notifyBusy.value) return;
  notifyBusy.value = true;
  actionError.value = '';
  notice.value = '';
  try {
    await retryWarningNotification(n.id, apiDomain.value);
    notice.value = t('通知任务已重置为待发送');
    await refreshDetail();
    emit('changed');
  } catch (e) {
    actionError.value = errMsg(e);
  } finally {
    notifyBusy.value = false;
  }
}

watch(
  () => [props.open, props.ticketNo, apiDomain.value],
  ([open]) => { if (open) load(); },
  { immediate: true },
);
</script>

<style scoped>
.wfd-body { display: flex; flex-direction: column; gap: 12px; }
:deep(.modal:has(.wfd-body)) { width: min(980px, 96vw); max-width: 980px; }
.wfd-loading, .wfd-help { color: var(--c-text-3); font-size: var(--fs-sm); }
.wfd-error {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg);
  color: var(--c-danger); font-size: var(--fs-sm);
}
.wfd-notice {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-success-bg);
  color: var(--c-success); font-size: var(--fs-sm);
}
.wfd-detail { display: flex; flex-direction: column; gap: 12px; }
.wfd-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.wfd-device { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.wfd-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.wfd-grid > div {
  border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg-fill);
  padding: 8px 10px; display: flex; flex-direction: column; gap: 3px; min-width: 0;
}
.wfd-grid span { font-size: var(--fs-xs); color: var(--c-text-3); }
.wfd-grid b { font-size: var(--fs-sm); color: var(--c-text-1); word-break: break-word; }
.wfd-block { display: flex; flex-direction: column; gap: 5px; border-top: 1px dashed var(--c-line); padding-top: 10px; }
.wfd-block > span { font-size: var(--fs-sm); font-weight: 700; color: var(--c-text-2); }
.wfd-block p { margin: 0; font-size: var(--fs-sm); line-height: 1.6; color: var(--c-text-1); }
.wfd-mini { font-size: var(--fs-xs); color: var(--c-text-3); line-height: 1.5; }
.wfd-mini--warn { color: var(--c-warning); }
.wfd-table-wrap { overflow-x: auto; border: 1px solid var(--c-line); border-radius: var(--r-sm); }
.wfd-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); }
.wfd-table th { text-align: left; padding: 7px 9px; color: var(--c-text-3); background: var(--c-bg-fill); white-space: nowrap; }
.wfd-table td { padding: 7px 9px; border-top: 1px dashed var(--c-line); vertical-align: top; color: var(--c-text-2); }
.wfd-timeline { display: flex; flex-direction: column; gap: 9px; }
.wfd-timeline__item { display: flex; gap: 9px; align-items: flex-start; }
.wfd-timeline__item > i { width: 9px; height: 9px; border-radius: 50%; background: var(--c-primary); margin-top: 5px; flex-shrink: 0; }
.wfd-timeline__item > i.voided { background: var(--c-line-strong); }
.wfd-timeline__item b { font-size: var(--fs-sm); }
.wfd-timeline__item span { margin-left: 8px; font-size: var(--fs-xs); color: var(--c-text-3); }
.wfd-timeline__item p { margin: 2px 0 0; font-size: var(--fs-xs); color: var(--c-text-2); line-height: 1.5; }
@media (max-width: 720px) {
  .wfd-grid { grid-template-columns: 1fr; }
}
</style>
