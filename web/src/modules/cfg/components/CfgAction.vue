<script setup lang="ts">
/**
 * 行内操作胶囊：表格「操作」列、画布字段操作、排序按钮等。
 * 26px 高的圆角胶囊，带浅底色与 hover 反色，替代原来无修饰的裸文字按钮。
 */
import CfgIcon from './CfgIcon.vue'
import type { CfgIconName } from './icons'
import type { CfgActionTone } from './types'

const props = withDefaults(
  defineProps<{
    tone?: CfgActionTone
    icon?: CfgIconName
    disabled?: boolean
    type?: 'button' | 'submit' | 'reset'
    title?: string
  }>(),
  {
    tone: 'neutral',
    icon: undefined,
    disabled: false,
    type: 'button',
    title: undefined,
  },
)

const emit = defineEmits<{ click: [event: MouseEvent] }>()

function onClick(event: MouseEvent): void {
  if (props.disabled) return
  emit('click', event)
}
</script>

<template>
  <button
    class="cfg-action"
    :class="`cfg-action--${tone}`"
    :type="type"
    :disabled="disabled"
    :title="title"
    @click="onClick"
  >
    <CfgIcon v-if="icon" :name="icon" :size="13" />
    <slot />
  </button>
</template>

<style scoped>
.cfg-action {
  --act-fg: var(--text-2);
  --act-bg: transparent;
  --act-border: transparent;
  --act-fg-hover: var(--cfg-soft-fg);
  --act-bg-hover: var(--cfg-soft-bg);
  --act-border-hover: var(--cfg-soft-border);

  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  gap: 4px;
  height: var(--cfg-chip-h);
  padding: 0 9px;
  border: 1px solid var(--act-border);
  border-radius: var(--cfg-chip-r);
  color: var(--act-fg);
  background: var(--act-bg);
  font: inherit;
  font-size: var(--fs-12);
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--dur-fast) var(--ease-standard),
    background-color var(--dur-fast) var(--ease-standard),
    border-color var(--dur-fast) var(--ease-standard);
}

.cfg-action:not(:disabled):hover {
  color: var(--act-fg-hover);
  background: var(--act-bg-hover);
  border-color: var(--act-border-hover);
}

.cfg-action:not(:disabled):active {
  filter: brightness(0.96);
}

.cfg-action:focus-visible {
  outline: none;
  box-shadow: var(--cfg-ring);
}

/* brand：编辑、格式化等中性正向操作 */
.cfg-action--brand {
  --act-fg: var(--cfg-soft-fg);
  --act-bg: var(--cfg-soft-bg);
  --act-border: var(--cfg-soft-border);
  --act-fg-hover: #ffffff;
  --act-bg-hover: var(--brand-600);
  --act-border-hover: var(--brand-600);
}

/* warn：停用 / 启用等状态切换 */
.cfg-action--warn {
  --act-fg: var(--cfg-warn-fg);
  --act-fg-hover: var(--cfg-warn-fg);
  --act-bg-hover: var(--cfg-warn-bg);
  --act-border-hover: var(--cfg-warn-border);
}

/* danger：删除 / 移除 */
.cfg-action--danger {
  --act-fg: var(--cfg-danger);
  --act-fg-hover: var(--cfg-danger);
  --act-bg-hover: var(--cfg-danger-bg);
  --act-border-hover: var(--cfg-danger-border);
}

.cfg-action:disabled {
  --act-fg: var(--text-3);
  --act-bg: transparent;
  --act-border: transparent;
  opacity: 0.6;
  cursor: not-allowed;
}
</style>
