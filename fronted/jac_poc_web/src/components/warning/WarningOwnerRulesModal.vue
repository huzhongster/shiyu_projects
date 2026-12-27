<template>
  <AppModal :open="open" :title="t('责任人推荐规则')" body-class="wro-body" @close="close">
    <div class="wro-body">
      <div class="wro-warn">
        {{ t('规则只用于推荐主责人和备份人，派单仍需人工确认；同级规则冲突时不会自动选人。') }}
      </div>
      <div class="wro-list">
        <div v-if="!rules.length" class="wro-help">{{ t('暂无责任人规则，可在下方新增。') }}</div>
        <div v-for="r in rules" :key="r.id" class="wro-item">
          <div class="wro-item__main">
            <b>{{ r.ruleName || t('未命名规则') }}</b>
            <span class="tag" :class="r.enabled ? 'tag-green' : 'tag-gray'">{{ r.enabled ? t('启用') : t('停用') }}</span>
            <span class="wro-mini">
              {{ ruleScope(r) }} · {{ t('主责') }} {{ r.primaryName }}（{{ r.primaryDept || '—' }}）
              · {{ t('备份') }} {{ r.backupName || '—' }} · {{ t('组') }} {{ r.escalationGroup }}
              · {{ t('优先级') }} {{ r.priority }}
            </span>
          </div>
          <button class="btn btn-sm" type="button" @click="editRule(r)">{{ t('编辑') }}</button>
        </div>
      </div>

      <div class="wro-form">
        <span class="wro-form__title">{{ editingId ? t('编辑规则') : t('新增规则') }}</span>
        <div class="wro-grid">
          <div class="wro-field">
            <label>{{ t('规则名称') }}</label>
            <input v-model.trim="form.ruleName" class="wro-input" maxlength="64" :placeholder="t('例如：涂装车间时序异常')" />
          </div>
          <div class="wro-field">
            <label>{{ t('优先级') }}</label>
            <input v-model.number="form.priority" class="wro-input" type="number" step="1" />
          </div>
          <div class="wro-field">
            <label>{{ t('区域（可空）') }}</label>
            <input v-model.trim="form.areaName" class="wro-input" maxlength="128" />
          </div>
          <div class="wro-field">
            <label>{{ t('设备号（可空，优先级最高）') }}</label>
            <input v-model.trim="form.deviceCode" class="wro-input" maxlength="128" />
          </div>
          <div class="wro-field">
            <label>{{ t('异常类型（可空）') }}</label>
            <select v-model="form.kind" class="wro-input">
              <option value="">{{ t('不限') }}</option>
              <option v-for="k in kindOptions" :key="k.value" :value="k.value">{{ k.label }}</option>
            </select>
          </div>
          <div class="wro-field">
            <label>{{ t('等级（可空）') }}</label>
            <select v-model="form.level" class="wro-input">
              <option value="">{{ t('不限') }}</option>
              <option v-for="lv in LEVELS" :key="lv" :value="lv">{{ lv }}</option>
            </select>
          </div>
          <div class="wro-field">
            <label>{{ t('推荐主责人') }} <b class="wro-required">*</b></label>
            <select v-model="form.primaryUid" class="wro-input">
              <option value="">{{ t('请选择') }}</option>
              <option v-for="u in assignees" :key="u.uid" :value="u.uid">
                {{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}
              </option>
            </select>
          </div>
          <div class="wro-field">
            <label>{{ t('推荐备份人（可选）') }}</label>
            <select v-model="form.backupUid" class="wro-input">
              <option value="">{{ t('不设置') }}</option>
              <option v-for="u in assignees" :key="u.uid" :value="u.uid" :disabled="u.uid === form.primaryUid">
                {{ u.name }}{{ u.dept ? ' · ' + u.dept : '' }}
              </option>
            </select>
          </div>
          <div class="wro-field">
            <label>{{ t('升级组键') }}</label>
            <input v-model.trim="form.escalationGroup" class="wro-input" maxlength="64" placeholder="area_ops" />
          </div>
          <label class="wro-check">
            <input v-model="form.enabled" type="checkbox" />{{ t('启用规则') }}
          </label>
        </div>
        <div v-if="error" class="wro-error">{{ error }}</div>
        <div v-if="notice" class="wro-notice">{{ notice }}</div>
        <div class="wro-actions">
          <button class="btn btn-sm btn-primary" type="button" :disabled="busy || !form.primaryUid" @click="submit">
            {{ busy ? t('保存中…') : (editingId ? t('保存修改') : t('新增规则')) }}
          </button>
          <button class="btn btn-sm" type="button" :disabled="busy" @click="resetForm">{{ t('重置') }}</button>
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
  createWarningOwnerRule,
  getWarningOwnerRules,
  updateWarningOwnerRule,
} from '@/api';
import { errMsg } from '@/utils/warningWorkflow';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  meta: { type: Object, default: () => ({}) },
  assignees: { type: Array, default: () => [] },
  domain: { type: String, default: 'paint' },
});
const emit = defineEmits(['close', 'changed']);
const { t } = useLocale();
const apiDomain = computed(() => props.domain || 'paint');

const LEVELS = ['红灯', '判异', '预警'];
const rules = ref([]);
const editingId = ref(null);
const busy = ref(false);
const error = ref('');
const notice = ref('');
const form = reactive({
  ruleName: '', areaName: '', deviceCode: '', kind: '', level: '',
  primaryUid: '', backupUid: '', escalationGroup: 'area_ops', priority: 0,
  enabled: true, version: null,
});

const kindOptions = computed(() => {
  const fromMeta = props.meta && props.meta.kinds;
  return Array.isArray(fromMeta) && fromMeta.length
    ? fromMeta
    : [
      { value: 'spc', label: 'SPC 判异' },
      { value: 'cpk', label: '过程能力' },
      { value: 'equipment', label: '设备健康' },
      { value: 'ts_limit', label: '时序越限' },
      { value: 'ts_anomaly', label: '时序异常' },
    ];
});

function scopeLabel(r) {
  const parts = [];
  if (r.deviceCode) parts.push(`${t('设备')} ${r.deviceCode}`);
  if (r.areaName) parts.push(`${t('区域')} ${r.areaName}`);
  if (r.kind) parts.push(`${t('类型')} ${r.kind}`);
  if (r.level) parts.push(`${t('等级')} ${r.level}`);
  return parts.join(' · ') || t('默认规则');
}

function resetForm() {
  editingId.value = null;
  error.value = '';
  notice.value = '';
  Object.assign(form, {
    ruleName: '', areaName: '', deviceCode: '', kind: '', level: '',
    primaryUid: '', backupUid: '', escalationGroup: 'area_ops', priority: 0,
    enabled: true, version: null,
  });
}

async function loadRules() {
  error.value = '';
  try {
    rules.value = (await getWarningOwnerRules(undefined, apiDomain.value)) || [];
  } catch (e) {
    error.value = errMsg(e);
    rules.value = [];
  }
}

function editRule(r) {
  editingId.value = r.id;
  error.value = '';
  notice.value = '';
  Object.assign(form, {
    ruleName: r.ruleName || '',
    areaName: r.areaName || '',
    deviceCode: r.deviceCode || '',
    kind: r.kind || '',
    level: r.level || '',
    primaryUid: r.primaryUid || '',
    backupUid: r.backupUid || '',
    escalationGroup: r.escalationGroup || 'area_ops',
    priority: Number(r.priority || 0),
    enabled: !!r.enabled,
    version: r.version || 1,
  });
}

async function submit() {
  if (!form.primaryUid) {
    error.value = t('请选择推荐主责人');
    return;
  }
  busy.value = true;
  error.value = '';
  notice.value = '';
  const payload = {
    ruleName: form.ruleName || '',
    areaName: form.areaName || '',
    deviceCode: form.deviceCode || '',
    kind: form.kind || '',
    level: form.level || '',
    primaryUid: form.primaryUid,
    backupUid: form.backupUid || null,
    escalationGroup: form.escalationGroup || 'area_ops',
    priority: Number(form.priority || 0),
    enabled: !!form.enabled,
  };
  try {
    if (editingId.value) {
      await updateWarningOwnerRule(
        editingId.value, { ...payload, version: form.version }, apiDomain.value,
      );
      notice.value = t('责任人规则已更新');
    } else {
      await createWarningOwnerRule(payload, apiDomain.value);
      notice.value = t('责任人规则已新增');
    }
    resetForm();
    notice.value = t('责任人规则已保存');
    await loadRules();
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
  () => [props.open, props.domain],
  ([open]) => {
    if (!open) return;
    resetForm();
    loadRules();
  },
  { immediate: true },
);
</script>

<style scoped>
.wro-body { display: flex; flex-direction: column; gap: 11px; }
:deep(.modal:has(.wro-body)) { width: min(920px, 96vw); max-width: 920px; }
.wro-warn {
  padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-warning-bg);
  color: var(--c-text-2); font-size: var(--fs-xs); line-height: 1.6; border-left: 3px solid var(--c-warning);
}
.wro-list { display: flex; flex-direction: column; gap: 7px; max-height: 220px; overflow: auto; }
.wro-help { font-size: var(--fs-xs); color: var(--c-text-3); }
.wro-item {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 10px;
  padding: 8px 10px; border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg-fill);
}
.wro-item__main { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
.wro-mini { flex-basis: 100%; font-size: var(--fs-xs); color: var(--c-text-3); }
.wro-form { border-top: 1px dashed var(--c-line); padding-top: 10px; display: flex; flex-direction: column; gap: 9px; }
.wro-form__title { font-size: var(--fs-sm); font-weight: 700; color: var(--c-text-2); }
.wro-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.wro-field { display: flex; flex-direction: column; gap: 6px; }
.wro-field > label { font-size: var(--fs-xs); font-weight: 700; color: var(--c-text-2); }
.wro-required { color: var(--c-danger); }
.wro-input {
  width: 100%; border: 1px solid var(--c-line-strong); border-radius: var(--r-md);
  background: var(--c-bg); color: var(--c-text-1); font: inherit; font-size: var(--fs-sm);
  padding: 8px 10px; box-sizing: border-box;
}
.wro-check { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-xs); color: var(--c-text-2); align-self: end; padding-bottom: 8px; }
.wro-actions { display: flex; gap: 7px; flex-wrap: wrap; }
.wro-error { padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg); color: var(--c-danger); font-size: var(--fs-sm); }
.wro-notice { padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-success-bg); color: var(--c-success); font-size: var(--fs-sm); }
</style>
