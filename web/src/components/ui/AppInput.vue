<script setup lang="ts">
import { useId } from 'vue'
import type { ControlSize } from '@/types/ui'

withDefaults(defineProps<{
  modelValue?: string | number | null
  label?: string
  type?: 'text' | 'number' | 'password' | 'search' | 'date'
  size?: ControlSize
  placeholder?: string
  disabled?: boolean
  readonly?: boolean
  required?: boolean
  error?: string
  unit?: string
  name?: string
  inputmode?: 'text' | 'decimal' | 'numeric' | 'search'
  testid?: string
}>(), {
  modelValue: '',
  label: undefined,
  type: 'text',
  size: 'md',
  placeholder: '',
  disabled: false,
  readonly: false,
  required: false,
  error: '',
  unit: '',
  name: undefined,
  inputmode: 'text',
  testid: undefined,
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  blur: [event: FocusEvent]
  enter: [event: KeyboardEvent]
}>()

const id = useId()
const errorId = `${id}-err`

function onInput(event: Event): void {
  emit('update:modelValue', (event.target as HTMLInputElement).value)
}
</script>

<template>
  <div class="app-field" :class="{ 'app-field--error': error, 'app-field--with-label': label }">
    <label v-if="label" class="app-field__label" :class="{ 'is-required': required }" :for="id">{{ label }}</label>
    <div class="app-field__main">
      <div class="app-field__control" :class="`app-field__control--${size}`">
        <input
          :id="id"
          class="app-field__input"
          :class="{ 'app-field__input--number': type === 'number' }"
          :value="modelValue ?? ''"
          :type="type"
          :name="name"
          :placeholder="placeholder"
          :disabled="disabled"
          :readonly="readonly"
          :required="required"
          :inputmode="inputmode"
          :aria-invalid="Boolean(error)"
          :aria-describedby="error ? errorId : undefined"
          :data-testid="testid"
          @input="onInput"
          @blur="emit('blur', $event)"
          @keydown.enter="emit('enter', $event)"
        />
        <span v-if="unit" class="app-field__unit">{{ unit }}</span>
      </div>
      <div v-if="error" :id="errorId" class="app-field__error" role="alert">{{ error }}</div>
    </div>
  </div>
</template>

<style scoped>
.app-field {
  --field-bg: var(--surface);
  --field-border: var(--border-control);
  --field-fg: var(--text-1);
  min-width: 0;
}

.app-field--with-label {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: var(--sp-4);
  align-items: start;
}

.app-field__label {
  position: relative;
  padding-top: var(--sp-1);
  color: var(--text-1);
  font-weight: 600;
  line-height: var(--lh-tight);
  text-align: right;
}

.app-field__label.is-required::before {
  position: absolute;
  left: calc(-1 * var(--sp-2));
  color: var(--danger);
  content: '*';
}

.app-field__main {
  min-width: 0;
}

.app-field__control {
  display: flex;
  align-items: center;
  width: 100%;
  height: var(--ctl-h);
  overflow: hidden;
  border: 1px solid var(--field-border);
  border-radius: var(--r-xs);
  background: var(--field-bg);
  transition: border-color var(--dur-fast) var(--ease-standard);
}

.app-field__control--sm {
  height: var(--ctl-h-sm);
}

.app-field__control--lg {
  height: var(--ctl-h-lg);
}

.app-field__control:hover {
  --field-border: var(--control-hover);
}

.app-field__control:focus-within {
  --field-border: var(--brand-500);
  box-shadow: var(--ring-field);
}

.app-field__input {
  width: 100%;
  min-width: 0;
  height: 100%;
  padding: 0 var(--sp-2);
  border: 0;
  outline: 0;
  color: var(--field-fg);
  background: transparent;
  font-size: var(--fs-13);
}

.app-field__input:focus-visible {
  box-shadow: none;
}

.app-field__input--number {
  font-variant-numeric: tabular-nums;
  text-align: right;
}

.app-field__input:disabled,
.app-field__input:read-only {
  color: var(--text-3);
  cursor: not-allowed;
}

.app-field__control:has(.app-field__input:disabled),
.app-field__control:has(.app-field__input:read-only) {
  --field-bg: var(--fill-2);
  --field-border: var(--line-strong);
}

.app-field__unit {
  display: grid;
  place-items: center;
  align-self: stretch;
  min-width: var(--ctl-h-lg);
  padding-inline: var(--sp-2);
  border-left: 1px solid var(--line);
  color: var(--text-3);
  font-size: var(--fs-12);
}

.app-field--error .app-field__control {
  --field-border: var(--danger);
  box-shadow: var(--ring-error);
}

.app-field__error {
  padding-top: var(--sp-2);
  color: var(--danger);
  font-size: var(--fs-12);
  line-height: 18px;
}
</style>
