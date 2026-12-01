<script setup lang="ts">
/**
 * 按元数据渲染单个字段控件（F-PLT-009）。
 *
 * 入参是 `EntityMeta.fields[i]`（`/api/v1/meta/{entity}`），因此新增一个自定义
 * 字段**不需要改任何页面**：后端改定义 → 前端重拉 meta → 表单自动多一个控件。
 *
 * 值类型约定（与后端 `cf_ext` 投影一致，均为 JSON 原生类型）：
 * `TEXT/SELECT/DATE` → string，`NUMBER/MONEY` → number，`BOOL` → boolean，
 * `MULTI` → string[]。
 */
import { computed } from 'vue'

import AppInput from '@/components/ui/AppInput.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import type { MetaField } from '@/services/metaApi'
import type { ControlSize, SelectOption } from '@/types/ui'

const props = withDefaults(defineProps<{
  field: MetaField
  modelValue?: unknown
  readonly?: boolean
  size?: ControlSize
  error?: string
  /** 是否显示字段标签（表格内嵌时关掉）。 */
  showLabel?: boolean
}>(), {
  readonly: false,
  size: 'md',
  error: '',
  showLabel: true,
})

const emit = defineEmits<{ 'update:modelValue': [value: unknown] }>()

const label = computed(() => (props.showLabel ? props.field.label : undefined))
const disabled = computed(() => props.readonly || props.field.readOnly)
const isNumber = computed(() => props.field.type === 'NUMBER' || props.field.type === 'MONEY')

/** 后端 DATE 存 `YYYY-MM-DD HH:mm:ss`，`<input type=date>` 只认前 10 位。 */
const dateValue = computed(() => {
  const raw = props.modelValue
  if (typeof raw !== 'string' || !raw) return ''
  return raw.slice(0, 10)
})

const textValue = computed(() => {
  const raw = props.modelValue
  if (raw === null || raw === undefined) return ''
  return typeof raw === 'object' ? '' : String(raw)
})

const numberValue = computed(() => {
  const raw = props.modelValue
  if (raw === null || raw === undefined || raw === '') return ''
  const value = Number(raw)
  return Number.isFinite(value) ? value : ''
})

const boolValue = computed(() => {
  const raw = props.modelValue
  if (typeof raw === 'boolean') return raw
  if (typeof raw === 'number') return raw !== 0
  return ['1', 'true', 'yes', '是'].includes(String(raw ?? '').trim().toLowerCase())
})

const multiValue = computed<string[]>(() => {
  const raw = props.modelValue
  if (Array.isArray(raw)) return raw.map((item) => String(item))
  if (raw === null || raw === undefined || raw === '') return []
  return [String(raw)]
})

const selectOptions = computed<SelectOption[]>(() => {
  const raw = props.field.options
  if (!Array.isArray(raw)) return []
  return raw.map((item) => {
    if (item && typeof item === 'object') {
      const option = item as { value?: unknown; label?: unknown }
      const value = option.value ?? option.label ?? ''
      return { value: String(value), label: String(option.label ?? value) }
    }
    return { value: String(item), label: String(item) }
  })
})

const unit = computed(() => (props.field.type === 'MONEY' ? '元' : undefined))

function emitNumber(raw: string): void {
  const text = String(raw ?? '').trim()
  emit('update:modelValue', text === '' ? null : Number(text))
}

function emitText(raw: string): void {
  emit('update:modelValue', raw === '' ? null : raw)
}

function toggleBool(): void {
  if (disabled.value) return
  emit('update:modelValue', !boolValue.value)
}

function toggleMulti(option: string): void {
  if (disabled.value) return
  const current = multiValue.value
  const next = current.includes(option)
    ? current.filter((item) => item !== option)
    : [...current, option]
  emit('update:modelValue', next)
}

/** 只读态：值 → 可直接展示的中文文本。 */
const displayText = computed(() => {
  const field = props.field
  if (field.type === 'BOOL') return boolValue.value ? '是' : '否'
  if (field.type === 'SELECT') {
    const hit = selectOptions.value.find((item) => item.value === textValue.value)
    return hit?.label ?? textValue.value
  }
  if (field.type === 'MULTI') return multiValue.value.join('、')
  if (field.type === 'DATE') return dateValue.value
  if (isNumber.value) return numberValue.value === '' ? '' : String(numberValue.value)
  return textValue.value
})
</script>

<template>
  <div class="dyn-field" :data-field-key="field.key">
    <span v-if="readonly && label" class="dyn-field__label">
      {{ label }}
      <span v-if="field.source === 'custom'" class="dyn-field__flag">自定义</span>
    </span>

    <!-- 只读态 -->
    <span v-if="readonly" class="dyn-field__text">
      {{ displayText || '—' }}
      <span v-if="isNumber && displayText && unit" class="dyn-field__unit">{{ unit }}</span>
    </span>

    <!-- SELECT -->
    <AppSelect
      v-else-if="field.type === 'SELECT'"
      :model-value="textValue"
      :label="label"
      :options="selectOptions"
      :size="size"
      :disabled="disabled"
      :required="field.required"
      :error="error"
      :testid="`dyn-${field.key}`"
      @update:model-value="(value) => emit('update:modelValue', value === '' ? null : value)"
    />

    <!-- BOOL -->
    <div v-else-if="field.type === 'BOOL'" class="dyn-field__bool">
      <span v-if="label" class="dyn-field__label" :class="{ 'is-required': field.required }">
        {{ label }}
      </span>
      <button
        type="button"
        class="dyn-bool"
        :class="{ 'dyn-bool--on': boolValue }"
        :disabled="disabled"
        :aria-pressed="boolValue"
        :data-testid="`dyn-${field.key}`"
        @click="toggleBool"
      >
        <span class="dyn-bool__dot" />
        {{ boolValue ? '是' : '否' }}
      </button>
      <p v-if="error" class="dyn-field__error">{{ error }}</p>
    </div>

    <!-- MULTI -->
    <div v-else-if="field.type === 'MULTI'" class="dyn-field__multi">
      <span v-if="label" class="dyn-field__label" :class="{ 'is-required': field.required }">
        {{ label }}
      </span>
      <div v-if="selectOptions.length" class="dyn-multi">
        <label
          v-for="option in selectOptions"
          :key="option.value"
          class="dyn-multi__item"
          :class="{ 'is-on': multiValue.includes(String(option.value)) }"
        >
          <input
            type="checkbox"
            :checked="multiValue.includes(String(option.value))"
            :disabled="disabled"
            @change="toggleMulti(String(option.value))"
          >
          {{ option.label }}
        </label>
      </div>
      <p v-else class="dyn-field__hint">该字段未配置可选项</p>
      <p v-if="error" class="dyn-field__error">{{ error }}</p>
    </div>

    <!-- DATE -->
    <AppInput
      v-else-if="field.type === 'DATE'"
      :model-value="dateValue"
      type="date"
      :label="label"
      :size="size"
      :readonly="disabled"
      :required="field.required"
      :error="error"
      :testid="`dyn-${field.key}`"
      @update:model-value="emitText"
    />

    <!-- NUMBER / MONEY -->
    <AppInput
      v-else-if="isNumber"
      :model-value="numberValue"
      type="number"
      inputmode="decimal"
      :label="label"
      :size="size"
      :readonly="disabled"
      :required="field.required"
      :error="error"
      :unit="unit"
      :testid="`dyn-${field.key}`"
      @update:model-value="emitNumber"
    />

    <!-- TEXT / 其它 -->
    <AppInput
      v-else
      :model-value="textValue"
      type="text"
      :label="label"
      :size="size"
      :readonly="disabled"
      :required="field.required"
      :error="error"
      :testid="`dyn-${field.key}`"
      @update:model-value="emitText"
    />
  </div>
</template>

<style scoped>
.dyn-field {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  min-width: 0;
}
.dyn-field__label {
  font-size: var(--fs-12);
  color: var(--text-2);
}
.dyn-field__label.is-required::after {
  content: '*';
  margin-left: 2px;
  color: var(--danger);
}
.dyn-field__flag {
  margin-left: var(--sp-1);
  padding: 0 4px;
  border-radius: var(--r-sm);
  background: var(--brand-50);
  color: var(--brand-600);
  font-size: var(--fs-10);
}
.dyn-field__text {
  font-size: var(--fs-14);
  color: var(--text-1);
  word-break: break-all;
}
.dyn-field__unit {
  margin-left: 2px;
  color: var(--text-3);
  font-size: var(--fs-12);
}
.dyn-field__bool,
.dyn-field__multi {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}
.dyn-field__hint,
.dyn-field__error {
  margin: 0;
  font-size: var(--fs-12);
}
.dyn-field__hint {
  color: var(--text-3);
}
.dyn-field__error {
  color: var(--danger);
}
.dyn-bool {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  height: var(--ctl-h);
  padding: 0 var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  color: var(--text-2);
  font-size: var(--fs-13);
  cursor: pointer;
}
.dyn-bool--on {
  border-color: var(--brand-500);
  color: var(--brand-600);
  background: var(--brand-50);
}
.dyn-bool__dot {
  width: 10px;
  height: 10px;
  border-radius: var(--r-full);
  background: var(--line-strong);
}
.dyn-bool--on .dyn-bool__dot {
  background: var(--brand-500);
}
.dyn-multi {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
}
.dyn-multi__item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--r-full);
  font-size: var(--fs-13);
  color: var(--text-2);
  cursor: pointer;
}
.dyn-multi__item.is-on {
  border-color: var(--brand-500);
  background: var(--brand-50);
  color: var(--brand-600);
}
.dyn-multi__item input {
  display: none;
}
</style>
