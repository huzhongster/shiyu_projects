<script setup lang="ts">
import { useId } from 'vue'
import type { ControlSize, SelectOption, SelectValue } from '@/types/ui'

const props = withDefaults(defineProps<{
  modelValue?: SelectValue | null
  options?: SelectOption[]
  label?: string
  size?: ControlSize
  placeholder?: string
  disabled?: boolean
  required?: boolean
  error?: string
  testid?: string
}>(), {
  modelValue: null,
  options: () => [],
  label: undefined,
  size: 'md',
  placeholder: '请选择',
  disabled: false,
  required: false,
  error: '',
  testid: undefined,
})

const emit = defineEmits<{
  'update:modelValue': [value: SelectValue]
  change: [value: SelectValue]
}>()

const id = useId()

function onChange(event: Event): void {
  const raw = (event.target as HTMLSelectElement).value
  const selected = props.options.find((item) => String(item.value) === raw)
  if (selected) {
    emit('update:modelValue', selected.value)
    emit('change', selected.value)
  }
}
</script>

<template>
  <div class="app-select" :class="{ 'app-select--with-label': label, 'app-select--error': error }">
    <label v-if="label" class="app-select__label" :class="{ 'is-required': required }" :for="id">{{ label }}</label>
    <div class="app-select__main">
      <div class="app-select__control" :class="`app-select__control--${size}`">
        <select
          :id="id"
          :value="modelValue ?? ''"
          :disabled="disabled"
          :required="required"
          :aria-invalid="Boolean(error)"
          :data-testid="testid"
          @change="onChange"
        >
          <option value="" disabled>{{ placeholder }}</option>
          <option v-for="option in options" :key="String(option.value)" :value="String(option.value)" :disabled="option.disabled">
            {{ option.label }}
          </option>
        </select>
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
          <path d="m7 10 5 5 5-5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </div>
      <div v-if="error" class="app-select__error" role="alert">{{ error }}</div>
    </div>
  </div>
</template>

<style scoped>
.app-select {
  --field-bg: var(--surface);
  --field-border: var(--border-control);
  --field-fg: var(--text-1);
  min-width: 0;
}

.app-select--with-label {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: var(--sp-4);
}

.app-select__label {
  position: relative;
  padding-top: var(--sp-1);
  color: var(--text-1);
  font-weight: 600;
  line-height: var(--lh-tight);
  text-align: right;
}

.app-select__label.is-required::before {
  position: absolute;
  left: calc(-1 * var(--sp-2));
  color: var(--danger);
  content: '*';
}

.app-select__main {
  min-width: 0;
}

.app-select__control {
  display: flex;
  align-items: center;
  height: var(--ctl-h);
  border: 1px solid var(--field-border);
  border-radius: var(--r-xs);
  background: var(--field-bg);
}

.app-select__control--sm {
  height: var(--ctl-h-sm);
}

.app-select__control--lg {
  height: var(--ctl-h-lg);
}

.app-select__control:hover,
.app-select__control:focus-within {
  --field-border: var(--brand-500);
}

.app-select__control:focus-within {
  box-shadow: var(--ring-field);
}

.app-select select {
  width: 100%;
  min-width: 0;
  height: 100%;
  padding: 0 var(--sp-2);
  border: 0;
  outline: 0;
  appearance: none;
  color: var(--field-fg);
  background: transparent;
  font-size: var(--fs-13);
}

.app-select select:focus-visible {
  box-shadow: none;
}

.app-select select:disabled {
  color: var(--text-3);
  cursor: not-allowed;
}

.app-select__control:has(select:disabled) {
  --field-bg: var(--fill-2);
  --field-border: var(--line-strong);
}

.app-select__control svg {
  margin-right: var(--sp-2);
  color: var(--text-3);
  pointer-events: none;
}

.app-select--error .app-select__control {
  --field-border: var(--danger);
  box-shadow: var(--ring-error);
}

.app-select__error {
  padding-top: var(--sp-2);
  color: var(--danger);
  font-size: var(--fs-12);
}
</style>
