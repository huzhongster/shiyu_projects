<script setup lang="ts">
import type { TabItem } from '@/types/ui'

const props = withDefaults(defineProps<{
  modelValue: string
  items: TabItem[]
  variant?: 'line' | 'pill'
  ariaLabel?: string
}>(), {
  variant: 'line',
  ariaLabel: '页面分区',
})

const emit = defineEmits<{
  'update:modelValue': [value: string]
  change: [value: string]
}>()

function select(item: TabItem): void {
  if (item.disabled || item.key === props.modelValue) return
  emit('update:modelValue', item.key)
  emit('change', item.key)
}
</script>

<template>
  <div class="app-tabs" :class="`app-tabs--${variant}`" role="tablist" :aria-label="ariaLabel">
    <button
      v-for="item in items"
      :key="item.key"
      class="app-tabs__item"
      :class="{ 'is-active': item.key === modelValue }"
      type="button"
      role="tab"
      :aria-selected="item.key === modelValue"
      :disabled="item.disabled"
      @click="select(item)"
    >
      <span>{{ item.label }}</span>
      <span v-if="item.count !== undefined" class="app-tabs__count num">({{ item.count }})</span>
    </button>
  </div>
</template>

<style scoped>
.app-tabs {
  display: flex;
  align-items: center;
  min-width: 0;
  overflow-x: auto;
}

.app-tabs--line {
  height: var(--ctl-h-lg);
  border-bottom: 1px solid var(--line-strong);
}

.app-tabs--pill {
  gap: var(--sp-1);
  height: var(--ctl-h-sm);
  padding: var(--sp-1);
  border-radius: var(--r-full);
  background: var(--fill-2);
}

.app-tabs__item {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  gap: var(--sp-1);
  height: 100%;
  padding: 0 var(--sp-4);
  border: 0;
  color: var(--text-2);
  background: transparent;
  font-size: var(--fs-13);
}

.app-tabs--line .app-tabs__item:hover {
  color: var(--text-1);
  background: var(--canvas);
}

.app-tabs--line .app-tabs__item.is-active {
  color: var(--brand-500);
}

.app-tabs--line .app-tabs__item.is-active::after {
  position: absolute;
  right: 0;
  bottom: -1px;
  left: 0;
  height: 2px;
  background: var(--brand-500);
  content: '';
}

.app-tabs--pill .app-tabs__item {
  height: var(--sp-6);
  padding-inline: var(--sp-3);
  border-radius: var(--r-full);
  font-size: var(--fs-12);
}

.app-tabs--pill .app-tabs__item.is-active {
  color: var(--text-1);
  background: var(--surface);
  box-shadow: var(--shadow-1);
  font-weight: 500;
}

.app-tabs__count {
  color: var(--text-3);
  font-size: var(--fs-12);
}

.app-tabs__item.is-active .app-tabs__count {
  color: currentColor;
}
</style>
