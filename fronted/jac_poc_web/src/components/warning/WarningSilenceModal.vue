<template>
  <AppModal :open="open" :title="t('区域不生产静默')" body-class="wfs-body" @close="close">
    <div class="wfs-body">
      <div class="wfs-warn">
        {{ t('静默只抑制区域内与时段重叠的未闭环预警（不提示、不计超时），不删除数据；可在下方撤销并恢复。') }}
      </div>

      <div class="wfs-grid">
        <div class="wfs-col">
          <span class="wfs-label">{{ t('新建静默窗口') }}</span>
          <div class="wfs-field">
            <label>{{ t('区域') }} <b class="wfs-required">*</b></label>
            <select v-model="form.areaName" class="wfs-input" @change="preview = null">
              <option value="">{{ t('请选择区域') }}</option>
              <option v-for="a in areas" :key="a.areaName" :value="a.areaName">
                {{ a.areaName }}（{{ t('未闭环') }} {{ a.openCount }}）{{ a.silenced ? ' · ' + t('静默中') : '' }}
              </option>
            </select>
          </div>
          <div class="wfs-times">
            <div class="wfs-field">
              <label>{{ t('开始') }}</label>
              <input v-model="form.start" type="datetime-local" class="wfs-input" />
            </div>
            <div class="wfs-field">
              <label>{{ t('结束') }}</label>
              <input v-model="form.end" type="datetime-local" class="wfs-input" />
            </div>
          </div>
          <div class="wfs-field">
            <label>{{ t('原因') }}</label>
            <select v-model="form.reasonCode" class="wfs-input">
              <option value="planned_stop">{{ t('计划停产') }}</option>
              <option value="maintenance">{{ t('设备检修') }}</option>
              <option value="model_change">{{ t('换型/换线') }}</option>
              <option value="line_stop">{{ t('临时停线') }}</option>
              <option value="other">{{ t('其他') }}</option>
            </select>
          </div>
          <div class="wfs-field">
            <label>{{ t('备注') }}</label>
            <input v-model.trim="form.note" class="wfs-input" maxlength="500" :placeholder="t('例如：计划停产一天')" />
          </div>
          <label class="wfs-check">
            <input v-model="form.suppressOpen" type="checkbox" />
            {{ t('同时抑制时段内已有未闭环工单') }}
          </label>
          <div class="wfs-actions">
            <button class="btn btn-sm" type="button" :disabled="busy || !form.areaName" @click="doPreview">
              {{ t('预览影响') }}
            </button>
            <button class="btn btn-sm btn-primary" type="button" :disabled="busy || !form.areaName" @click="submit">
              {{ busy ? t('提交中…') : t('确认静默') }}
            </button>
          </div>
          <div v-if="preview" class="wfs-help">
            {{ t('将影响 {n} 张未闭环工单', { n: preview.affected }) }}
            <template v-if="preview.sampleTicketNos && preview.sampleTicketNos.length">
              ：{{ preview.sampleTicketNos.join('、') }}
            </template>
          </div>
          <div v-if="error" class="wfs-error">{{ error }}</div>
        </div>

        <div class="wfs-col">
          <span class="wfs-label">{{ t('当前 / 历史静默') }}</span>
          <div v-if="!silences.length" class="wfs-help">{{ t('暂无静默记录') }}</div>
          <div v-for="s in silences" :key="s.id" class="wfs-item">
            <div class="wfs-item__head">
              <b>{{ s.areaName }}</b>
              <span class="tag" :class="silenceTone(s.status)">{{ silenceLabel(s.status) }}</span>
            </div>
            <div class="wfs-help">{{ s.startAt }} ~ {{ s.endAt }} · {{ s.createdBy || '—' }}</div>
            <div class="wfs-help">{{ s.reasonLabel }} {{ s.note ? '· ' + s.note : '' }}</div>
            <template v-if="s.status === 'active' || s.status === 'upcoming'">
              <div v-if="revokeId === s.id" class="wfs-revoke">
                <label class="wfs-check">
                  <input v-model="revokeRestore" type="checkbox" />
                  {{ t('恢复被该窗口抑制的未闭环工单') }}
                </label>
                <input v-model.trim="revokeNote" class="wfs-input" maxlength="300" :placeholder="t('撤销原因（可选）')" />
                <div class="wfs-actions">
                  <button class="btn btn-sm btn-primary" type="button" :disabled="busy" @click="doRevoke(s)">
                    {{ t('确认撤销') }}
                  </button>
                  <button class="btn btn-sm" type="button" :disabled="busy" @click="revokeId = null">{{ t('取消') }}</button>
                </div>
              </div>
              <button v-else class="btn btn-sm" type="button" @click="startRevoke(s)">{{ t('撤销静默') }}</button>
            </template>
          </div>
        </div>
      </div>

      <div v-if="notice" class="wfs-notice">{{ notice }}</div>
    </div>

    <template #footer>
      <button class="btn btn-sm" type="button" @click="close">{{ t('关闭') }}</button>
    </template>
  </AppModal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue';
import AppModal from '@/components/ui/AppModal.vue';
import {
  createWarningSilence,
  getWarningAreas,
  previewWarningSilence,
  revokeWarningSilence,
} from '@/api';
import {
  addDays,
  errMsg,
  nextRequestId,
  toApiTime,
} from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  presetArea: { type: String, default: '' },
  baseDate: { type: String, default: '' },
  domain: { type: String, default: 'paint' },
});
const emit = defineEmits(['close', 'changed']);
const { t } = useLocale();
const apiDomain = computed(() => props.domain || 'paint');

const areas = ref([]);
const silences = ref([]);
const preview = ref(null);
const error = ref('');
const notice = ref('');
const busy = ref(false);
const revokeId = ref(null);
const revokeNote = ref('');
const revokeRestore = ref(true);
const form = reactive({
  areaName: '',
  start: '',
  end: '',
  reasonCode: 'planned_stop',
  note: '',
  suppressOpen: true,
});

function reset() {
  const base = (props.baseDate || new Date().toISOString().slice(0, 10)).slice(0, 10);
  form.areaName = props.presetArea || '';
  form.start = `${base}T00:00`;
  form.end = `${addDays(base, 1)}T00:00`;
  form.reasonCode = 'planned_stop';
  form.note = '';
  form.suppressOpen = true;
  preview.value = null;
  error.value = '';
  notice.value = '';
  revokeId.value = null;
  revokeNote.value = '';
  revokeRestore.value = true;
}

function silenceLabel(s) {
  return { active: t('生效中'), upcoming: t('待生效'), expired: t('已过期'), revoked: t('已撤销') }[s] || s;
}
function silenceTone(s) {
  return { active: 'tag-red', upcoming: 'tag-yellow', expired: 'tag-gray', revoked: 'tag-gray' }[s] || 'tag-gray';
}

async function loadData() {
  try {
    const data = await getWarningAreas(apiDomain.value);
    areas.value = data.areas || [];
    silences.value = data.silences || [];
  } catch (e) {
    error.value = errMsg(e);
  }
}

async function doPreview() {
  if (!form.areaName) { error.value = t('请选择区域'); return; }
  error.value = '';
  try {
    preview.value = await previewWarningSilence(form.areaName, {
      start: toApiTime(form.start), end: toApiTime(form.end),
    }, apiDomain.value);
  } catch (e) {
    error.value = errMsg(e);
  }
}

async function submit() {
  if (!form.areaName) { error.value = t('请选择区域'); return; }
  if (!form.start || !form.end) { error.value = t('请选择静默时段'); return; }
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const res = await createWarningSilence(form.areaName, {
      requestId: nextRequestId('sil'),
      startAt: toApiTime(form.start),
      endAt: toApiTime(form.end),
      reasonCode: form.reasonCode,
      note: form.note,
      suppressOpen: form.suppressOpen,
    }, apiDomain.value);
    notice.value = t('静默已生效，抑制 {n} 张未闭环工单', { n: res.affected || 0 });
    preview.value = null;
    await loadData();
    emit('changed');
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    busy.value = false;
  }
}

function startRevoke(s) {
  revokeId.value = s.id;
  revokeNote.value = '';
  revokeRestore.value = true;
}

async function doRevoke(s) {
  if (!revokeId.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    const res = await revokeWarningSilence(s.id, {
      note: revokeNote.value || '',
      restoreTickets: !!revokeRestore.value,
    }, apiDomain.value);
    notice.value = t('静默已撤销，恢复 {n} 张工单', { n: res.restored || 0 });
    revokeId.value = null;
    await loadData();
    emit('changed');
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    busy.value = false;
  }
}

function close() {
  if (busy.value) return;
  emit('close');
}

watch(
  () => [props.open, props.presetArea, props.domain],
  ([open]) => {
    if (!open) return;
    reset();
    loadData();
  },
  { immediate: true },
);
</script>

<style scoped>
.wfs-body { display: flex; flex-direction: column; gap: 12px; }
:deep(.modal:has(.wfs-body)) { width: min(960px, 96vw); max-width: 960px; }
.wfs-warn {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-warning-bg);
  color: var(--c-text-2); font-size: var(--fs-xs); line-height: 1.6; border-left: 3px solid var(--c-warning);
}
.wfs-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 14px; }
.wfs-col { display: flex; flex-direction: column; gap: 9px; border-top: 1px dashed var(--c-line); padding-top: 10px; }
.wfs-label { font-size: var(--fs-sm); font-weight: 700; color: var(--c-text-2); }
.wfs-field { display: flex; flex-direction: column; gap: 6px; }
.wfs-field > label { font-size: var(--fs-xs); font-weight: 700; color: var(--c-text-2); }
.wfs-required { color: var(--c-danger); }
.wfs-input {
  width: 100%; border: 1px solid var(--c-line-strong); border-radius: var(--r-md);
  background: var(--c-bg); color: var(--c-text-1); font: inherit; font-size: var(--fs-sm);
  padding: 8px 10px; box-sizing: border-box;
}
.wfs-times { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.wfs-actions { display: flex; gap: 7px; flex-wrap: wrap; }
.wfs-check { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-xs); color: var(--c-text-2); }
.wfs-help { font-size: var(--fs-xs); color: var(--c-text-3); line-height: 1.55; }
.wfs-error {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg);
  color: var(--c-danger); font-size: var(--fs-sm);
}
.wfs-notice {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-success-bg);
  color: var(--c-success); font-size: var(--fs-sm);
}
.wfs-item {
  padding: 8px 10px; border: 1px solid var(--c-line); border-radius: var(--r-sm);
  background: var(--c-bg-fill); display: flex; flex-direction: column; gap: 4px;
}
.wfs-item__head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.wfs-revoke { display: flex; flex-direction: column; gap: 6px; padding-top: 6px; border-top: 1px dashed var(--c-line); }
@media (max-width: 760px) {
  .wfs-grid, .wfs-times { grid-template-columns: 1fr; }
}
</style>
