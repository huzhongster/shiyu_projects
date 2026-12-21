<template>
  <div class="app-tabs" role="tablist" :aria-label="ariaLabel">
    <button
      v-for="item in items"
      :key="item.key"
      type="button"
      class="app-tab"
      :class="{ active: modelValue === item.key }"
      role="tab"
      :aria-selected="modelValue === item.key"
      @click="$emit('update:modelValue', item.key)"
    >
      {{ item.label }}<b v-if="item.count !== undefined && item.count !== null">{{ item.count }}</b>
    </button>
  </div>
</template>

<script setup>
defineProps({
  modelValue: { type: [String, Number], default: '' },
  items: { type: Array, default: () => [] },
  ariaLabel: { type: String, default: '' },
});
defineEmits(['update:modelValue']);
</script>

<style scoped>
.app-tabs {
  display: flex;
  align-items: stretch;
  min-height: 44px;
  border-bottom: 1px solid var(--c-line);
  overflow-x: auto;
}
.app-tab {
  position: relative;
  min-height: 44px;
  padding: 0 14px;
  border: 0;
  background: transparent;
  color: var(--c-text-3);
  font-family: var(--ff-body);
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  white-space: nowrap;
  cursor: pointer;
}
.app-tab b {
  margin-left: 4px;
  font-family: var(--font-num);
  font-weight: 500;
}
.app-tab:hover { color: var(--c-text-1); }
.app-tab.active { color: var(--c-text-1); }
.app-tab.active::after {
  content: '';
  position: absolute;
  left: 50%;
  bottom: -1px;
  width: 44px;
  height: 2px;
  transform: translateX(-50%);
  background: var(--c-primary);
}
</style>
