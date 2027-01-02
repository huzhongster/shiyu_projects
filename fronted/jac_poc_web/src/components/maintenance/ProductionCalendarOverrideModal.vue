<template>
  <AppModal :open="open" :title="t('设置生产日 / 非生产日')" body-class="pco-body" @close="close">
    <div class="pco-body">
      <div class="pco-warn">
        {{ t('手动覆盖只修正生产日历；优先级为 设备 > 区域 > 产线 > 全厂；区域静默/设备停机窗口仍高于日历。保存默认不改历史快照，如需同步请执行立即重算。') }}
      </div>

      <div class="pco-grid">
        <div class="pco-col">
          <span class="pco-label">{{ t('新建 / 修改覆盖') }}</span>
          <div class="pco-field">
            <label>{{ t('日期') }} <b class="pco-required">*</b></label>
            <input v-model="form.day" type="date" class="pco-input" @change="onDayChange" />
          </div>
          <div class="pco-two">
            <div class="pco-field">
              <label>{{ t('生效范围') }} <b class="pco-required">*</b></label>
              <select v-model="form.scope" class="pco-input" @change="onScopeChange">
                <option value="global">{{ t('全厂') }}</option>
                <option value="line">{{ t('产线') }}</option>
                <option value="area">{{ t('区域') }}</option>
                <option value="device">{{ t('设备') }}</option>
              </select>
            </div>
            <div class="pco-field">
              <label>{{ t('指定为') }} <b class="pco-required">*</b></label>
              <select v-model="form.productionDay" class="pco-input" @change="preview = null">
                <option :value="true">{{ t('生产日') }}</option>
                <option :value="false">{{ t('非生产日') }}</option>
              </select>
            </div>
          </div>
          <div v-if="form.scope === 'line'" class="pco-field">
            <label>{{ t('产线') }} <b class="pco-required">*</b></label>
            <select v-model="form.lineName" class="pco-input" @change="preview = null">
              <option value="">{{ t('请选择产线') }}</option>
              <option v-for="l in options.lines" :key="l" :value="l">{{ l }}</option>
            </select>
          </div>
          <div v-if="form.scope === 'area'" class="pco-field">
            <label>{{ t('区域') }} <b class="pco-required">*</b></label>
            <select v-model="form.areaName" class="pco-input" @change="preview = null">
              <option value="">{{ t('请选择区域') }}</option>
              <option v-for="a in options.areas" :key="a" :value="a">{{ a }}</option>
            </select>
          </div>
          <div v-if="form.scope === 'device'" class="pco-field">
            <label>{{ t('设备') }} <b class="pco-required">*</b></label>
            <select v-model="form.equipmentId" class="pco-input" @change="preview = null">
              <option value="">{{ t('请选择设备') }}</option>
              <option v-for="d in options.devices" :key="d.equipmentId" :value="d.equipmentId">
                {{ d.name }}（{{ d.equipmentCode || d.equipmentId }}）{{ d.areaName ? ' · ' + d.areaName : '' }}
              </option>
            </select>
          </div>
          <div class="pco-field">
            <label>{{ t('原因') }}</label>
            <select v-model="form.reasonCode" class="pco-input" @change="preview = null">
              <option value="production">{{ t('手动指定生产') }}</option>
              <option value="manual_adjust">{{ t('手动调整') }}</option>
              <option value="planned_stop">{{ t('计划停产') }}</option>
              <option value="maintenance">{{ t('设备检修') }}</option>
              <option value="other">{{ t('其他') }}</option>
            </select>
          </div>
          <div class="pco-field">
            <label>{{ t('备注') }}</label>
            <input v-model.trim="form.note" class="pco-input" maxlength="500" :placeholder="t('例如：周末加班生产 / 临时停产')" />
          </div>
          <div class="pco-actions">
            <button class="btn btn-sm" type="button" :disabled="busy || !canSubmit" @click="doPreview">
              {{ t('预览影响') }}
            </button>
            <button class="btn btn-sm btn-primary" type="button" :disabled="busy || !canSubmit" @click="save(false)">
              {{ busy ? t('提交中…') : t('仅保存') }}
            </button>
            <button v-if="canRecalc" class="btn btn-sm btn-primary" type="button" :disabled="busy || !canSubmit" @click="save(true)">
              {{ t('保存并立即重算') }}
            </button>
          </div>

          <div v-if="preview" class="pco-impact">
            <div><b>{{ t('影响设备') }}</b>{{ t('{n} 台', { n: preview.affectedDeviceCount || 0 }) }}</div>
            <div><b>{{ t('目标日已有快照') }}</b>{{ t('MES {m} 行 / 归档 {a} 行', { m: preview.existingRows || 0, a: preview.existingArchiveRows || 0 }) }}</div>
            <div><b>{{ t('日历结果') }}</b>{{ preview.calendarBefore && preview.calendarBefore.productionDay != null ? dayLabel(preview.calendarBefore.productionDay) : t('日历未知') }} → {{ dayLabel(preview.productionDay) }}</div>
            <div v-if="preview.needsRecalc" class="pco-impact-warn">
              {{ t('目标日已有健康快照：仅保存不会改变历史评分，需点击「保存并立即重算」或稍后执行重算。') }}
            </div>
            <div v-else class="pco-impact-help">{{ t('目标日暂无健康快照；保存后将在后续日任务与实时 TS 扫描中生效。') }}</div>
          </div>

          <div v-if="needsClearConfirm" class="pco-confirm">
            <b>{{ t('重算结果为空，需二次确认清空目标日快照') }}</b>
            <div class="pco-help">{{ t('将清空 {n} 条 MES 快照与 {a} 条归档快照，操作不可撤销。', { n: clearInfo.existingRows || 0, a: clearInfo.existingArchiveRows || 0 }) }}</div>
            <div class="pco-actions">
              <button class="btn btn-sm btn-primary" type="button" :disabled="recalcBusy" @click="runRecalc(true)">
                {{ recalcBusy ? t('重算中…') : t('确认清空并重算') }}
              </button>
              <button class="btn btn-sm" type="button" :disabled="recalcBusy" @click="needsClearConfirm = false">{{ t('取消') }}</button>
            </div>
          </div>

          <div v-if="lastImpact && lastImpact.needsRecalc && !preview" class="pco-actions">
            <button class="btn btn-sm" type="button" :disabled="recalcBusy" @click="runRecalc(false)">
              {{ recalcBusy ? t('重算中…') : t('重算目标日') }}
            </button>
          </div>
          <div v-if="notice" class="pco-notice">{{ notice }}</div>
          <div v-if="error" class="pco-error">{{ error }}</div>
        </div>

        <div class="pco-col">
          <span class="pco-label">{{ t('该日生效覆盖（{d}）', { d: form.day || '—' }) }}</span>
          <button class="btn btn-sm" type="button" :disabled="busy" @click="loadOverrides">{{ t('刷新覆盖') }}</button>
          <div v-if="!overrides.length" class="pco-help">{{ t('该日暂无手动覆盖') }}</div>
          <div v-for="o in overrides" :key="o.id" class="pco-item">
            <div class="pco-item__head">
              <b>{{ scopeLabel(o.scope) }} · {{ overrideTarget(o) }}</b>
              <span class="tag" :class="o.productionDay ? 'tag-green' : 'tag-gray'">{{ dayLabel(o.productionDay) }}</span>
              <span class="tag tag-blue">{{ t('手动') }}</span>
            </div>
            <div class="pco-help">{{ o.reasonLabel || o.reasonCode }} {{ o.note ? '· ' + o.note : '' }}</div>
            <div class="pco-help">{{ t('更新人：{u}', { u: o.updatedBy || o.createdBy || '—' }) }} · {{ o.updatedAt || o.createdAt || '—' }}</div>
            <div class="pco-actions">
              <button class="btn btn-sm" type="button" :disabled="busy || recalcBusy" @click="revoke(o)">{{ t('撤销覆盖') }}</button>
            </div>
          </div>
        </div>
      </div>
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
  getProductionCalendarOptions,
  getProductionCalendarOverrides,
  previewProductionCalendarOverride,
  recalculateHealthDay,
  revokeProductionCalendarOverride,
  saveProductionCalendarOverride,
} from '@/api';
import { errMsg, nextRequestId } from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  baseDate: { type: String, default: '' },
});
const emit = defineEmits(['close', 'changed']);
const { t } = useLocale();

const options = reactive({ lines: [], areas: [], devices: [] });
const overrides = ref([]);
const preview = ref(null);
const lastImpact = ref(null);
const error = ref('');
const notice = ref('');
const busy = ref(false);
const recalcBusy = ref(false);
const needsClearConfirm = ref(false);
const clearInfo = ref({});
const form = reactive({
  day: '',
  scope: 'global',
  lineName: '',
  areaName: '',
  equipmentId: '',
  productionDay: false,
  reasonCode: 'manual_adjust',
  note: '',
});

function todayText() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${dd}`;
}

function reset() {
  form.day = String(props.baseDate || '').slice(0, 10) || todayText();
  form.scope = 'global';
  form.lineName = options.lines[0] || '';
  form.areaName = options.areas[0] || '';
  form.equipmentId = (options.devices[0] && options.devices[0].equipmentId) || '';
  form.productionDay = false;
  form.reasonCode = 'manual_adjust';
  form.note = '';
  preview.value = null;
  lastImpact.value = null;
  error.value = '';
  notice.value = '';
  needsClearConfirm.value = false;
  clearInfo.value = {};
}

const canSubmit = computed(() => {
  if (!form.day) return false;
  if (form.scope === 'line') return Boolean(form.lineName);
  if (form.scope === 'area') return Boolean(form.areaName);
  if (form.scope === 'device') return Boolean(form.equipmentId);
  return true;
});
const canRecalc = computed(() => Boolean(
  preview.value && preview.value.needsRecalc
  || (lastImpact.value && lastImpact.value.needsRecalc),
));

function targetPayload() {
  const out = {
    day: form.day,
    scope: form.scope,
    productionDay: !!form.productionDay,
    reasonCode: form.reasonCode,
    note: form.note,
  };
  if (form.scope === 'line') out.lineName = form.lineName;
  if (form.scope === 'area') out.areaName = form.areaName;
  if (form.scope === 'device') out.equipmentId = form.equipmentId;
  return out;
}

function dayLabel(v) {
  if (v == null) return t('日历未知');
  return v ? t('生产日') : t('非生产日');
}
function scopeLabel(scope) {
  return { global: t('全厂'), line: t('产线'), area: t('区域'), device: t('设备') }[scope] || scope;
}
function overrideTarget(o) {
  if (!o) return '—';
  if (o.scope === 'global') return t('全部设备');
  if (o.scope === 'line') return o.lineName || o.targetKey || '—';
  if (o.scope === 'area') return o.areaName || o.targetKey || '—';
  const dev = options.devices.find((d) => d.equipmentId === o.equipmentId);
  return dev ? `${dev.name}（${dev.equipmentCode || o.equipmentId}）` : (o.equipmentId || o.targetKey || '—');
}

async function loadOptions() {
  try {
    const data = await getProductionCalendarOptions();
    options.lines = data.lines || [];
    options.areas = data.areas || [];
    options.devices = data.devices || [];
    if (!form.lineName) form.lineName = options.lines[0] || '';
    if (!form.areaName) form.areaName = options.areas[0] || '';
    if (!form.equipmentId) form.equipmentId = (options.devices[0] && options.devices[0].equipmentId) || '';
  } catch (e) {
    error.value = errMsg(e);
  }
}

async function loadOverrides() {
  if (!form.day) {
    overrides.value = [];
    return;
  }
  try {
    const data = await getProductionCalendarOverrides({
      start: form.day, end: form.day, status: 'active', limit: 100,
    });
    overrides.value = data.items || [];
  } catch (e) {
    overrides.value = [];
    error.value = errMsg(e);
  }
}

async function doPreview() {
  if (!canSubmit.value) return;
  error.value = '';
  try {
    preview.value = await previewProductionCalendarOverride(targetPayload());
    lastImpact.value = preview.value;
    needsClearConfirm.value = false;
  } catch (e) {
    error.value = errMsg(e);
  }
}

async function runRecalc(confirmEmpty) {
  recalcBusy.value = true;
  error.value = '';
  needsClearConfirm.value = false;
  try {
    const res = await recalculateHealthDay({
      day: form.day,
      requestId: nextRequestId('pcr'),
      confirmEmptyClear: !!confirmEmpty,
    });
    if (res && res.needsConfirmEmptyClear) {
      needsClearConfirm.value = true;
      clearInfo.value = res;
      notice.value = t('重算结果为空，需确认是否清空目标日已有快照');
      return;
    }
    notice.value = t('目标日健康快照已重算完成');
    lastImpact.value = null;
    preview.value = null;
    emit('changed');
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    recalcBusy.value = false;
  }
}

async function save(andRecalc) {
  if (!canSubmit.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  needsClearConfirm.value = false;
  try {
    const res = await saveProductionCalendarOverride({
      ...targetPayload(),
      requestId: nextRequestId('pco'),
    });
    lastImpact.value = (res && res.impact) || null;
    if (lastImpact.value) preview.value = lastImpact.value;
    notice.value = t('生产日历覆盖已保存');
    emit('changed');
    await loadOverrides();
    if (andRecalc) {
      busy.value = false;
      await runRecalc(false);
    }
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    busy.value = false;
  }
}

async function revoke(o) {
  if (!o || busy.value || recalcBusy.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  needsClearConfirm.value = false;
  try {
    const res = await revokeProductionCalendarOverride(o.id, {
      requestId: nextRequestId('pcrv'),
    });
    lastImpact.value = (res && res.impact) || null;
    preview.value = null;
    notice.value = t('生产日历覆盖已撤销');
    emit('changed');
    await loadOverrides();
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    busy.value = false;
  }
}

function onScopeChange() {
  preview.value = null;
  if (form.scope === 'line' && !form.lineName) form.lineName = options.lines[0] || '';
  if (form.scope === 'area' && !form.areaName) form.areaName = options.areas[0] || '';
  if (form.scope === 'device' && !form.equipmentId) {
    form.equipmentId = (options.devices[0] && options.devices[0].equipmentId) || '';
  }
}

async function onDayChange() {
  preview.value = null;
  lastImpact.value = null;
  needsClearConfirm.value = false;
  notice.value = '';
  await loadOverrides();
}

function close() {
  if (busy.value || recalcBusy.value) return;
  emit('close');
}

watch(
  () => [props.open, props.baseDate],
  async ([open]) => {
    if (!open) return;
    await loadOptions();
    reset();
    await loadOverrides();
    await doPreview();
  },
  { immediate: true },
);
</script>

<style scoped>
.pco-body { display: flex; flex-direction: column; gap: 12px; }
:deep(.modal:has(.pco-body)) { width: min(980px, 96vw); max-width: 980px; }
.pco-warn {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-warning-bg);
  color: var(--c-text-2); font-size: var(--fs-xs); line-height: 1.6; border-left: 3px solid var(--c-warning);
}
.pco-grid { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr); gap: 14px; }
.pco-col { display: flex; flex-direction: column; gap: 9px; border-top: 1px dashed var(--c-line); padding-top: 10px; }
.pco-label { font-size: var(--fs-sm); font-weight: 700; color: var(--c-text-2); }
.pco-field { display: flex; flex-direction: column; gap: 6px; }
.pco-field > label { font-size: var(--fs-xs); font-weight: 700; color: var(--c-text-2); }
.pco-required { color: var(--c-danger); }
.pco-input {
  width: 100%; border: 1px solid var(--c-line-strong); border-radius: var(--r-md);
  background: var(--c-bg); color: var(--c-text-1); font: inherit; font-size: var(--fs-sm);
  padding: 8px 10px; box-sizing: border-box;
}
.pco-two { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.pco-actions { display: flex; gap: 7px; flex-wrap: wrap; }
.pco-help { font-size: var(--fs-xs); color: var(--c-text-3); line-height: 1.55; }
.pco-impact {
  padding: 8px 10px; border: 1px solid var(--c-line); border-radius: var(--r-sm);
  background: var(--c-bg-fill); display: flex; flex-direction: column; gap: 4px;
  font-size: var(--fs-xs); color: var(--c-text-2);
}
.pco-impact b { margin-right: 6px; }
.pco-impact-warn { color: var(--c-warning); margin-top: 2px; }
.pco-impact-help { color: var(--c-text-3); margin-top: 2px; }
.pco-confirm {
  padding: 8px 10px; border: 1px solid var(--c-warning); border-radius: var(--r-sm);
  background: var(--c-warning-bg); display: flex; flex-direction: column; gap: 6px;
  font-size: var(--fs-xs);
}
.pco-error {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg);
  color: var(--c-danger); font-size: var(--fs-sm);
}
.pco-notice {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-success-bg);
  color: var(--c-success); font-size: var(--fs-sm);
}
.pco-item {
  padding: 8px 10px; border: 1px solid var(--c-line); border-radius: var(--r-sm);
  background: var(--c-bg-fill); display: flex; flex-direction: column; gap: 4px;
}
.pco-item__head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
@media (max-width: 760px) {
  .pco-grid, .pco-two { grid-template-columns: 1fr; }
}
</style>
