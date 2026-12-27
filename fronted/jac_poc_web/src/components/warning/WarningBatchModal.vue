<template>
  <AppModal :open="open" :title="modalTitle" body-class="wbm-body" @close="close">
    <div class="wbm-body">
      <div v-if="tickets.length" class="wbm-chips">
        <span v-for="t in tickets" :key="t.ticketNo" class="wbm-chip">
          {{ t.ticketNo }} · {{ t.deviceCode || t.entity || '—' }}
        </span>
      </div>

      <template v-if="mode === 'confirm'">
        <div class="wbm-field">
          <label>{{ t('处理时限') }} <b class="wbm-required">*</b></label>
          <div class="wbm-presets">
            <button v-for="p in duePresets" :key="p.minutes" type="button" class="wbm-preset"
                    :class="{ on: form.duePreset === String(p.minutes) }"
                    @click="form.duePreset = String(p.minutes)">{{ p.label }}</button>
            <button type="button" class="wbm-preset" :class="{ on: form.duePreset === 'custom' }"
                    @click="form.duePreset = 'custom'">{{ t('自定义') }}</button>
          </div>
          <input v-if="form.duePreset === 'custom'" v-model="form.customDue" type="datetime-local" class="wbm-input" />
        </div>
        <div class="wbm-field">
          <label>{{ t('确认说明（可选）') }}</label>
          <textarea v-model.trim="form.note" class="wbm-textarea" rows="2" maxlength="500"
                    :placeholder="t('统一说明：将写入每一张选中的工单')"></textarea>
        </div>
      </template>

      <template v-else>
        <div class="wbm-field">
          <label>{{ t('闭环类型') }} <b class="wbm-required">*</b></label>
          <div class="wbm-presets">
            <button v-for="ct in closeTypes" :key="ct.code" type="button" class="wbm-preset"
                    :class="{ on: form.closeType === ct.code, danger: ct.code === '误报' && form.closeType === ct.code }"
                    @click="setCloseType(ct.code)">{{ ct.label || ct.code }}</button>
          </div>
        </div>
        <div v-if="activeCloseType && activeCloseType.requiresReason" class="wbm-field">
          <label>{{ t('误报原因') }} <b class="wbm-required">*</b></label>
          <select v-model="form.reasonCode" class="wbm-input">
            <option value="">{{ t('请选择原因码') }}</option>
            <option v-for="rc in activeCloseType.reasonCodes || []" :key="rc.code" :value="rc.code">
              {{ rc.label || rc.code }}
            </option>
          </select>
        </div>
        <div class="wbm-field">
          <label>{{ t('统一闭环处置说明') }} <b v-if="!form.perRow" class="wbm-required">*</b></label>
          <textarea v-model.trim="form.note" class="wbm-textarea" rows="2" maxlength="1000" :disabled="form.perRow"
                    :placeholder="t('统一说明：将写入每一张选中的工单')"></textarea>
          <label class="wbm-check">
            <input v-model="form.perRow" type="checkbox" />{{ t('按工单分别填写说明') }}
          </label>
        </div>
        <div v-if="form.perRow" class="wbm-per-row">
          <div v-for="t in tickets" :key="t.ticketNo" class="wbm-field">
            <label>{{ t.ticketNo }} <b class="wbm-required">*</b></label>
            <textarea v-model.trim="form.rowNotes[t.ticketNo]" class="wbm-textarea" rows="2" maxlength="1000"
                      :placeholder="t('填写该工单的处置说明')"></textarea>
          </div>
        </div>
        <p class="wbm-help">{{ t('批量闭环逐单校验，一项失败不影响其他项。') }}</p>
      </template>

      <div v-if="result" class="wbm-result">
        <div class="wbm-result__head">
          {{ t('批量结果：成功 {a} / 失败 {b}', { a: result.succeeded || 0, b: result.failed || 0 }) }}
        </div>
        <div v-for="item in result.results || []" :key="item.id" class="wbm-result__row" :class="{ fail: !item.ok }">
          <b>{{ item.id }}</b>
          <span>{{ item.ok ? t('成功') : (item.error && item.error.message) || t('失败') }}</span>
        </div>
      </div>

      <div v-if="error" class="wbm-error">{{ error }}</div>
    </div>

    <template #footer>
      <button class="btn btn-sm" type="button" :disabled="busy" @click="close">
        {{ result ? t('关闭') : t('取消') }}
      </button>
      <button v-if="!result" class="btn btn-sm btn-primary" type="button" :disabled="submitDisabled" @click="submit">
        {{ busy ? t('提交中…') : submitLabel }}
      </button>
    </template>
  </AppModal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue';
import AppModal from '@/components/ui/AppModal.vue';
import { batchCloseWarning, batchConfirmWarning } from '@/api';
import { errMsg, nextRequestId, toApiTime } from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: 'confirm' },
  tickets: { type: Array, default: () => [] },
  meta: { type: Object, default: () => ({}) },
  domain: { type: String, default: 'paint' },
});
const emit = defineEmits(['close', 'done', 'changed']);
const { t } = useLocale();

const busy = ref(false);
const error = ref('');
const result = ref(null);
const requestId = ref('');
const form = reactive({
  duePreset: '120',
  customDue: '',
  note: '',
  closeType: '已处置',
  reasonCode: '',
  perRow: false,
  rowNotes: {},
});

const modalTitle = computed(() => {
  const n = props.tickets.length;
  if (props.mode === 'close') return t('批量闭环（{n} 条）', { n });
  return t('批量确认并认领（{n} 条）', { n });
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
const submitLabel = computed(() => (props.mode === 'close' ? t('提交闭环') : t('确认并认领')));
const submitDisabled = computed(() => {
  if (busy.value || !props.tickets.length) return true;
  if (props.mode === 'confirm') return form.duePreset === 'custom' && !form.customDue;
  if (activeCloseType.value?.requiresReason && !form.reasonCode) return true;
  if (form.perRow) return props.tickets.some((x) => !(form.rowNotes[x.ticketNo] || '').trim());
  return !form.note.trim();
});

function reset() {
  const firstType = (props.meta?.closeTypes || [])[0]?.code || '已处置';
  form.duePreset = String(props.meta?.defaultDueMinutes || 120);
  form.customDue = '';
  form.note = '';
  form.closeType = firstType;
  form.reasonCode = '';
  form.perRow = false;
  form.rowNotes = Object.fromEntries(props.tickets.map((x) => [x.ticketNo, '']));
  error.value = '';
  result.value = null;
  requestId.value = nextRequestId(props.mode === 'close' ? 'bcl' : 'bcf');
}

function setCloseType(code) {
  form.closeType = code;
  form.reasonCode = '';
}

function close() {
  if (busy.value) return;
  if (result.value) {
    emit('done', { message: '', batchOnly: true });
    return;
  }
  emit('close');
}

async function submit() {
  if (submitDisabled.value) return;
  busy.value = true;
  error.value = '';
  try {
    const due = form.duePreset === 'custom'
      ? { dueAt: toApiTime(form.customDue) }
      : { dueMinutes: Number(form.duePreset) };
    // 巡检告警闭环列表可能同时勾选多个业务域的工单，按 domain 分组调用各自工单表
    const groups = {};
    for (const ticket of props.tickets) {
      const dom = ticket.domain || props.domain || 'paint';
      (groups[dom] ||= []).push(ticket);
    }
    let succeeded = 0;
    let failed = 0;
    const results = [];
    for (const [dom, tickets] of Object.entries(groups)) {
      const domRequestId = `${requestId.value}-${dom}`.slice(0, 80);
      try {
        let res;
        if (props.mode === 'confirm') {
          res = await batchConfirmWarning({
            requestId: domRequestId,
            items: tickets.map((x) => ({ id: x.ticketNo, version: x.version })),
            ...due,
            note: form.note || '',
          }, dom);
        } else {
          const items = tickets.map((x) => ({
            id: x.ticketNo,
            version: x.version,
            closeType: form.closeType,
            reasonCode: form.reasonCode || undefined,
            note: (form.perRow ? form.rowNotes[x.ticketNo] : form.note) || '',
          }));
          res = await batchCloseWarning({ requestId: domRequestId, items }, dom);
        }
        succeeded += Number(res?.succeeded || 0);
        failed += Number(res?.failed || 0);
        for (const item of res?.results || []) results.push({ ...item, domain: dom });
      } catch (e) {
        failed += tickets.length;
        results.push({
          id: `${dom} (${tickets.length})`,
          ok: false,
          error: { message: errMsg(e) },
        });
      }
    }
    emit('changed');
    const merged = { succeeded, failed, results };
    if (failed > 0) {
      result.value = merged;
    } else {
      emit('done', {
        message: props.mode === 'close'
          ? t('批量闭环完成：成功 {n} 条', { n: succeeded || props.tickets.length })
          : t('批量确认完成：成功 {n} 条', { n: succeeded || props.tickets.length }),
      });
    }
  } catch (e) {
    error.value = errMsg(e);
  } finally {
    busy.value = false;
  }
}

watch(
  () => [props.open, props.mode],
  ([open]) => { if (open) reset(); },
  { immediate: true },
);
</script>

<style scoped>
.wbm-body { display: flex; flex-direction: column; gap: 11px; }
:deep(.modal:has(.wbm-body)) { width: min(760px, 96vw); max-width: 760px; }
.wbm-chips { display: flex; flex-wrap: wrap; gap: 6px; max-height: 90px; overflow: auto; }
.wbm-chip { font-size: var(--fs-xs); font-family: var(--font-num); padding: 3px 8px; border-radius: 999px; background: var(--c-bg-fill); color: var(--c-text-2); }
.wbm-field { display: flex; flex-direction: column; gap: 6px; }
.wbm-field > label { font-size: var(--fs-xs); font-weight: 700; color: var(--c-text-2); }
.wbm-required { color: var(--c-danger); }
.wbm-input, .wbm-textarea {
  width: 100%; border: 1px solid var(--c-line-strong); border-radius: var(--r-md);
  background: var(--c-bg); color: var(--c-text-1); font: inherit; font-size: var(--fs-sm);
  padding: 8px 10px; box-sizing: border-box;
}
.wbm-textarea { resize: vertical; line-height: 1.55; }
.wbm-presets { display: flex; flex-wrap: wrap; gap: 6px; }
.wbm-preset {
  border: 1px solid var(--c-line-strong); background: var(--c-bg); color: var(--c-text-2);
  border-radius: 999px; padding: 5px 12px; font: inherit; font-size: var(--fs-xs); cursor: pointer;
}
.wbm-preset.on { border-color: var(--c-primary); background: var(--c-primary-10); color: var(--c-primary); font-weight: 700; }
.wbm-preset.on.danger { border-color: var(--c-danger); background: var(--c-danger-bg); color: var(--c-danger); }
.wbm-check { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-xs); color: var(--c-text-2); }
.wbm-per-row { display: flex; flex-direction: column; gap: 8px; max-height: 200px; overflow: auto; }
.wbm-help { margin: 0; font-size: var(--fs-xs); color: var(--c-text-3); line-height: 1.5; }
.wbm-error { padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg); color: var(--c-danger); font-size: var(--fs-sm); }
.wbm-result { border: 1px solid var(--c-line); border-radius: var(--r-sm); padding: 9px 10px; max-height: 200px; overflow: auto; }
.wbm-result__head { font-size: var(--fs-sm); font-weight: 700; margin-bottom: 6px; }
.wbm-result__row { display: flex; justify-content: space-between; gap: 10px; padding: 4px 0; border-top: 1px dashed var(--c-line); font-size: var(--fs-xs); }
.wbm-result__row.fail { color: var(--c-danger); }
</style>
