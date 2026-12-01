<script setup lang="ts">
/**
 * CFG 模块按钮：品牌绿渐变主按钮 + 柔和浅绿底次级按钮。
 *
 * 单独成组件（不复用全局 AppButton）的原因：
 * 1. 渐变 / 双层投影 / 内高光等「饱满」视觉只属于配置中心，避免污染工单、库存等模块；
 * 2. AppButton 的样式是 scoped 的，从 cfg.css 全局覆盖会踩到同优先级平局，行为不稳定。
 */
import CfgIcon from './CfgIcon.vue'
import type { CfgIconName } from './icons'
import type { CfgButtonSize, CfgButtonVariant } from './types'

const props = withDefaults(
  defineProps<{
    variant?: CfgButtonVariant
    size?: CfgButtonSize
    icon?: CfgIconName
    loading?: boolean
    disabled?: boolean
    block?: boolean
    type?: 'button' | 'submit' | 'reset'
    ariaLabel?: string
  }>(),
  {
    variant: 'secondary',
    size: 'md',
    icon: undefined,
    loading: false,
    disabled: false,
    block: false,
    type: 'button',
    ariaLabel: undefined,
  },
)

const emit = defineEmits<{ click: [event: MouseEvent] }>()

function onClick(event: MouseEvent): void {
  if (props.loading || props.disabled) return
  emit('click', event)
}
</script>

<template>
  <button
    class="cfg-button"
    :class="[`cfg-button--${variant}`, `cfg-button--${size}`, { 'cfg-button--block': block, 'is-loading': loading }]"
    :type="type"
    :disabled="disabled || loading"
    :aria-busy="loading"
    :aria-label="ariaLabel"
    @click="onClick"
  >
    <span v-if="loading" class="cfg-button__spinner" aria-hidden="true" />
    <CfgIcon v-else-if="icon" :name="icon" :size="size === 'lg' ? 18 : 15" />
    <span v-if="$slots.default" class="cfg-button__label"><slot /></span>
    <slot name="suffix" />
  </button>
</template>

<style scoped>
.cfg-button {
  --btn-bg: var(--surface);
  --btn-fg: var(--text-1);
  --btn-border: var(--border-control);
  --btn-shadow: none;
  --btn-inset: none;

  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  gap: 6px;
  min-width: 0;
  height: var(--ctl-h);
  padding: 0 14px;
  border: 1px solid var(--btn-border);
  border-radius: var(--cfg-r-btn);
  color: var(--btn-fg);
  background: var(--btn-bg);
  box-shadow: var(--btn-shadow), var(--btn-inset);
  font: inherit;
  font-size: var(--fs-13);
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition:
    transform var(--dur-fast) var(--ease-standard),
    box-shadow var(--dur-fast) var(--ease-standard),
    background-color var(--dur-fast) var(--ease-standard),
    border-color var(--dur-fast) var(--ease-standard),
    color var(--dur-fast) var(--ease-standard);
}

.cfg-button:focus-visible {
  outline: none;
  box-shadow: var(--cfg-ring);
}

/* ---------------- primary：品牌橙渐变 + 双层橙投影 ---------------- */
.cfg-button--primary {
  --btn-bg: var(--cfg-grad-primary);
  --btn-fg: var(--text-on-brand);
  --btn-border: rgba(140, 51, 5, 0.9);
  --btn-shadow: var(--cfg-shadow-primary);
  --btn-inset: var(--cfg-inset-highlight);
  font-weight: 600;
  letter-spacing: 0.2px;
}

.cfg-button--primary:not(:disabled):hover {
  --btn-bg: var(--cfg-grad-primary-hover);
  --btn-border: var(--brand-500);
  --btn-shadow: var(--cfg-shadow-primary-hover);
  --btn-inset: var(--cfg-inset-highlight);
  transform: translateY(-1px);
}

.cfg-button--primary:not(:disabled):active {
  --btn-bg: var(--cfg-grad-primary-active);
  --btn-border: var(--brand-active);
  --btn-shadow: inset 0 2px 6px rgba(140, 51, 5, 0.35);
  --btn-inset: none;
  transform: translateY(0);
}

/* ---------------- secondary：白底 + 绿描边悬停 ---------------- */
.cfg-button--secondary:not(:disabled):hover {
  --btn-bg: var(--cfg-soft-bg);
  --btn-fg: var(--cfg-soft-fg);
  --btn-border: var(--cfg-soft-border);
  --btn-inset: none;
}

.cfg-button--secondary:not(:disabled):active {
  --btn-bg: var(--cfg-soft-bg-hover);
  --btn-fg: var(--cfg-soft-fg);
  --btn-border: var(--cfg-soft-border);
}

/* ---------------- soft：浅绿底，用于面板内小动作 ---------------- */
.cfg-button--soft {
  --btn-bg: var(--cfg-soft-bg);
  --btn-fg: var(--cfg-soft-fg);
  --btn-border: var(--cfg-soft-border);
  font-weight: 500;
}

.cfg-button--soft:not(:disabled):hover {
  --btn-bg: var(--cfg-soft-bg-hover);
  --btn-border: var(--brand-500);
  transform: translateY(-1px);
}

.cfg-button--soft:not(:disabled):active {
  --btn-bg: var(--cfg-soft-bg-active);
  transform: translateY(0);
}

/* ---------------- ghost：无边框，悬停出底色 ---------------- */
.cfg-button--ghost {
  --btn-bg: transparent;
  --btn-fg: var(--text-2);
  --btn-border: transparent;
  padding-inline: 10px;
}

.cfg-button--ghost:not(:disabled):hover {
  --btn-bg: var(--cfg-soft-bg);
  --btn-fg: var(--cfg-soft-fg);
  --btn-border: transparent;
}

.cfg-button--ghost:not(:disabled):active {
  --btn-bg: var(--cfg-soft-bg-hover);
}

/* ---------------- danger：红字描边 / 实心红 ---------------- */
.cfg-button--danger {
  --btn-bg: var(--surface);
  --btn-fg: var(--cfg-danger);
  --btn-border: var(--cfg-danger-border);
}

.cfg-button--danger:not(:disabled):hover {
  --btn-bg: var(--cfg-danger-bg);
  --btn-fg: var(--cfg-danger);
  --btn-border: var(--cfg-danger);
}

.cfg-button--danger-solid {
  --btn-bg: var(--cfg-grad-danger);
  --btn-fg: var(--text-on-brand);
  --btn-border: var(--cfg-danger);
  --btn-shadow: 0 1px 2px rgba(180, 24, 16, 0.3), 0 6px 14px -6px rgba(217, 45, 32, 0.55);
  --btn-inset: var(--cfg-inset-highlight);
  font-weight: 600;
}

.cfg-button--danger-solid:not(:disabled):hover {
  --btn-bg: var(--cfg-grad-danger-hover);
  --btn-shadow: 0 2px 4px rgba(180, 24, 16, 0.32), 0 10px 20px -8px rgba(217, 45, 32, 0.6);
  --btn-inset: var(--cfg-inset-highlight);
  transform: translateY(-1px);
}

/* ---------------- 尺寸 ---------------- */
.cfg-button--sm {
  height: var(--ctl-h-sm);
  padding: 0 10px;
  font-size: var(--fs-12);
}

.cfg-button--lg {
  height: var(--ctl-h-lg);
  padding: 0 20px;
  font-size: var(--fs-14);
}

.cfg-button--block {
  width: 100%;
}

/* ---------------- 禁用 ---------------- */
.cfg-button:disabled {
  --btn-bg: var(--fill-2);
  --btn-fg: var(--text-3);
  --btn-border: var(--line-strong);
  --btn-shadow: none;
  --btn-inset: none;
  cursor: not-allowed;
}

.cfg-button--ghost:disabled {
  --btn-bg: transparent;
  --btn-border: transparent;
}

.cfg-button__label {
  overflow: hidden;
  text-overflow: ellipsis;
}

.cfg-button__spinner {
  width: 14px;
  height: 14px;
  border: 1.5px solid currentColor;
  border-right-color: transparent;
  border-radius: 50%;
  animation: cfg-button-spin 0.7s linear infinite;
}

@keyframes cfg-button-spin {
  to { transform: rotate(360deg); }
}

@media (prefers-reduced-motion: reduce) {
  .cfg-button {
    transition: none;
  }

  .cfg-button:not(:disabled):hover {
    transform: none;
  }

  .cfg-button__spinner {
    animation-duration: 2s;
  }
}
</style>
