<script setup lang="ts">
/** CFG-01 字段新建/编辑抽屉。 */
import { computed, ref, watch } from 'vue'

import DynamicField from '@/components/dynamic/DynamicField.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import type { EntityCatalogItem, MetaField } from '@/services/metaApi'
import CfgButton from '../components/CfgButton.vue'
import CfgField from '../components/CfgField.vue'
import type { CustomField } from '@/services/configApi'
import { FIELD_TYPE_OPTIONS, entityLabel, groupEntities, needsOptions } from '../constants'

const props = withDefaults(
  defineProps<{
    open: boolean
    field: CustomField | null
    defaultEntity?: string
    /** 后端实体目录（`GET /meta/entities`）；拿不到时回落到 `ENTITY_GROUPS`。 */
    entities?: EntityCatalogItem[]
    saving?: boolean
    error?: string
  }>(),
  { defaultEntity: 'work_order', entities: () => [], saving: false, error: '' },
)

const emit = defineEmits<{ close: []; save: [payload: Record<string, unknown>] }>()

interface FormState {
  entity: string
  fieldKey: string
  label: string
  fieldType: string
  required: boolean
  sortNo: number
  enabled: boolean
  defaultValue: string
  optionsText: string
}

function blank(): FormState {
  return {
    entity: props.defaultEntity,
    fieldKey: '',
    label: '',
    fieldType: 'TEXT',
    required: false,
    sortNo: 0,
    enabled: true,
    defaultValue: '',
    optionsText: '',
  }
}

const form = ref<FormState>(blank())
const localError = ref('')

function encodeOptions(options: unknown): string {
  if (!Array.isArray(options)) return ''
  return options
    .map((item) => {
      if (item && typeof item === 'object') {
        const record = item as Record<string, unknown>
        const value = record.value ?? record.label ?? ''
        const label = record.label ?? record.value ?? ''
        return `${String(label)}=${String(value)}`
      }
      return String(item)
    })
    .join('\n')
}

function decodeOptions(text: string): Array<{ label: string; value: string }> {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const index = line.indexOf('=')
      if (index < 0) return { label: line, value: line }
      return { label: line.slice(0, index).trim(), value: line.slice(index + 1).trim() }
    })
}

watch(
  () => [props.open, props.field] as const,
  () => {
    if (!props.open) return
    localError.value = ''
    const source = props.field
    if (!source) {
      form.value = blank()
      return
    }
    form.value = {
      entity: source.entity,
      fieldKey: source.fieldKey,
      label: source.label,
      fieldType: source.fieldType || 'TEXT',
      required: Boolean(source.required),
      sortNo: Number(source.sortNo ?? 0),
      enabled: source.enabled !== false,
      defaultValue: source.defaultValue === null || source.defaultValue === undefined ? '' : String(source.defaultValue),
      optionsText: encodeOptions(source.options),
    }
  },
  { immediate: true },
)

function submit(): void {
  localError.value = ''
  const state = form.value
  if (!state.entity) {
    localError.value = '请选择适用实体'
    return
  }
  if (!state.fieldKey.trim()) {
    localError.value = '请填写字段标识'
    return
  }
  if (!/^[a-z][a-z0-9_]*$/.test(state.fieldKey.trim())) {
    localError.value = '字段标识只能包含小写字母、数字与下划线，且以字母开头'
    return
  }
  if (!state.label.trim()) {
    localError.value = '请填写字段名称'
    return
  }
  const options = needsOptions(state.fieldType) ? decodeOptions(state.optionsText) : null
  if (needsOptions(state.fieldType) && options && options.length === 0) {
    localError.value = '单选/多选字段至少需要一个选项'
    return
  }
  emit('save', {
    entity: state.entity,
    fieldKey: state.fieldKey.trim(),
    label: state.label.trim(),
    fieldType: state.fieldType,
    options,
    required: state.required,
    defaultValue: state.defaultValue.trim() ? state.defaultValue.trim() : null,
    sortNo: Number(state.sortNo) || 0,
    enabled: state.enabled,
  })
}

/* --------------------------------------------------- 实体下拉（目录为准） */
/**
 * 实体下拉：优先用后端目录（`GET /meta/entities`），拿不到才回落 `ENTITY_GROUPS`。
 * 编辑态实体只读，仍要保证「当前值一定在选项里」，否则浏览器会显示成第一项。
 */
const entityGroups = computed(() => {
  const groups = groupEntities(props.entities)
  const current = form.value.entity
  if (!current) return groups
  const known = groups.some((group) => group.options.some((option) => String(option.value) === current))
  if (known) return groups
  return [...groups, { label: '当前实体', options: [{ value: current, label: entityLabel(current) }] }]
})

/* ------------------------------------------------------------- 实时预览 */
/** 预览草稿值：只在前端内存里，不参与提交。 */
const previewValue = ref<unknown>(undefined)

/** 把正在编辑的表单映射成 `DynamicField` 需要的元数据形状。 */
const previewField = computed<MetaField>(() => ({
  key: form.value.fieldKey.trim() || 'preview_field',
  column: null,
  fieldKey: form.value.fieldKey.trim() || 'preview_field',
  label: form.value.label.trim() || '字段名称',
  type: (form.value.fieldType || 'TEXT') as MetaField['type'],
  source: 'custom',
  required: form.value.required,
  readOnly: false,
  hidden: false,
  options: needsOptions(form.value.fieldType) ? decodeOptions(form.value.optionsText) : null,
  defaultValue: form.value.defaultValue || null,
  sortNo: Number(form.value.sortNo) || 0,
  reportable: true,
  searchable: false,
}))

// 类型一换，旧草稿值的语义就变了（数组 / 数字 / 布尔），必须清掉避免串味。
watch(
  () => [props.open, form.value.fieldType] as const,
  () => {
    previewValue.value = undefined
  },
)

const fieldTypes = FIELD_TYPE_OPTIONS
</script>

<template>
  <AppDrawer
    :open="open"
    :title="field ? `编辑字段 · ${field.label}` : '新建自定义字段'"
    :width="640"
    show-footer
    confirm-text="保存"
    :loading="saving"
    @close="emit('close')"
    @confirm="submit"
  >
    <div class="cfg-stack">
      <CfgField label="适用实体" required hint="保存后不可修改">
        <select v-model="form.entity" class="cfg-select" :disabled="Boolean(field)">
          <optgroup v-for="group in entityGroups" :key="group.label" :label="group.label">
            <option v-for="option in group.options" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}
            </option>
          </optgroup>
        </select>
      </CfgField>

      <CfgField label="字段标识" required hint="接口字段名，小写字母/数字/下划线，例如 customer_order_no">
        <input v-model="form.fieldKey" class="cfg-input" :readonly="Boolean(field)" placeholder="customer_order_no" />
      </CfgField>

      <CfgField label="字段名称" required hint="显示在表单与列表上的中文名称">
        <input v-model="form.label" class="cfg-input" placeholder="客户订单号" />
      </CfgField>

      <CfgField label="字段类型">
        <select v-model="form.fieldType" class="cfg-select">
          <option v-for="option in fieldTypes" :key="String(option.value)" :value="String(option.value)">
            {{ option.label }}
          </option>
        </select>
      </CfgField>

      <CfgField
        v-if="needsOptions(form.fieldType)"
        label="选项"
        required
        hint="每行一个，格式「显示名=存储值」，只写一个则两者相同"
      >
        <textarea v-model="form.optionsText" class="cfg-textarea" rows="4" placeholder="普通=&#10;加急=URGENT" />
      </CfgField>

      <CfgField label="默认值" hint="留空表示不设默认值">
        <input v-model="form.defaultValue" class="cfg-input" placeholder="NORMAL" />
      </CfgField>

      <CfgField label="排序号" hint="数字越小越靠前">
        <input v-model.number="form.sortNo" class="cfg-input" type="number" min="0" />
      </CfgField>

      <div class="cfg-inline">
        <label class="cfg-check"><input v-model="form.required" type="checkbox" />必填</label>
        <label class="cfg-check"><input v-model="form.enabled" type="checkbox" />启用</label>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">实时预览</div>
        <div class="cfg-panel__body">
          <DynamicField v-model="previewValue" :field="previewField" />
          <p class="cfg-muted" style="margin: 8px 0 0">
            预览仅用于确认控件形态，值不会保存；保存后该字段会出现在表单、列表与移动端卡片中。
          </p>
        </div>
      </div>

      <p v-if="localError" class="cfg-field__error">{{ localError }}</p>
      <p v-else-if="error" class="cfg-field__error">{{ error }}</p>
    </div>

    <template #footer>
      <CfgButton variant="ghost" :disabled="saving" @click="emit('close')">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" @click="submit">保存</CfgButton>
    </template>
  </AppDrawer>
</template>
