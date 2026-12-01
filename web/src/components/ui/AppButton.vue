<script setup lang="ts">
import type { ButtonVariant, ControlSize } from '@/types/ui'

const props = withDefaults(defineProps<{
  variant?: ButtonVariant
  size?: ControlSize
  loading?: boolean
  disabled?: boolean
  type?: 'button' | 'submit' | 'reset'
  block?: boolean
  ariaLabel?: string
}>(), {
  variant: 'secondary',
  size: 'md',
  loading: false,
  disabled: false,
  type: 'button',
  block: false,
  ariaLabel: undefined,
})

const emit = defineEmits<{
  click: [event: MouseEvent]
}>()

function onClick(event: MouseEvent): void {
  if (props.loading || props.disabled) return
  emit('click', event)
}
</script>

<template>
  <button
    class="app-button"
    :class="[`app-button--${variant}`, `app-button--${size}`, { 'app-button--block': block, 'is-loading': loading }]"
    :type="type"
    :disabled="disabled || loading"
    :aria-busy="loading"
    :aria-label="ariaLabel"
    @click="onClick"
  >
    <span v-if="loading" class="app-button__spinner spin" aria-hidden="true" />
    <span v-else-if="$slots.prefix" class="app-button__prefix"><slot name="prefix" /></span>
    <span class="app-button__label"><slot /></span>
    <slot name="suffix" />
  </button>
</template>

<style scoped>
.app-button {
  --btn-bg: var(--surface);
  --btn-fg: var(--text-1);
  --btn-border: var(--border-control);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  gap: var(--sp-1);
  min-width: 0;
  height: var(--ctl-h);
  padding: 0 var(--sp-4);
  border: 1px solid var(--btn-border);
  border-radius: var(--r-xs);
  color: var(--btn-fg);
  background: var(--btn-bg);
  font-size: var(--fs-13);
  font-weight: 400;
  line-height: 1;
  white-space: nowrap;
  transition: color var(--dur-fast) var(--ease-standard), border-color var(--dur-fast) var(--ease-standard), background-color var(--dur-fast) var(--ease-standard);
}

.app-button--primary {
  --btn-bg: var(--brand-500);
  --btn-fg: var(--text-on-brand);
  --btn-border: var(--brand-500);
  font-weight: 500;
}

.app-button--text {
  --btn-bg: transparent;
  --btn-fg: var(--link-action);
  --btn-border: transparent;
  padding-inline: 0;
}

.app-button--danger {
  --btn-bg: var(--danger);
  --btn-fg: var(--text-on-brand);
  --btn-border: var(--danger);
  font-weight: 500;
}

.app-button--sm {
  height: var(--ctl-h-sm);
  padding-inline: var(--sp-3);
}

.app-button--lg {
  height: var(--ctl-h-lg);
  padding-inline: var(--sp-5);
  font-size: var(--fs-14);
  font-weight: 500;
}

.app-button--block {
  width: 100%;
}

.app-button:not(:disabled):hover {
  --btn-bg: var(--brand-50);
  --btn-fg: var(--brand-500);
  --btn-border: var(--brand-500);
}

.app-button--primary:not(:disabled):hover {
  --btn-bg: var(--brand-600);
  --btn-fg: var(--text-on-brand);
  --btn-border: var(--brand-600);
}

.app-button--text:not(:disabled):hover {
  --btn-bg: transparent;
  --btn-fg: var(--brand-600);
  --btn-border: transparent;
}

.app-button--danger:not(:disabled):hover {
  --btn-bg: var(--danger-hover);
  --btn-fg: var(--text-on-brand);
  --btn-border: var(--danger-hover);
}

.app-button--primary:not(:disabled):active {
  --btn-bg: var(--brand-active);
  --btn-border: var(--brand-active);
}

.app-button:disabled {
  --btn-bg: var(--fill-2);
  --btn-fg: var(--text-3);
  --btn-border: var(--line-strong);
  cursor: not-allowed;
}

.app-button--text:disabled {
  --btn-bg: transparent;
  --btn-border: transparent;
}

.app-button__prefix,
.app-button__spinner {
  width: var(--icon-sm);
  height: var(--icon-sm);
}

.app-button__spinner {
  border: 1.5px solid currentColor;
  border-right-color: transparent;
  border-radius: var(--r-full);
}

.app-button__label {
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
