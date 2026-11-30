<script setup lang="ts">
import { computed } from 'vue'
import { appStore, type AppLanguage } from '@/store'
import { applyLanguage } from '@/i18n'

const languages = computed<Array<{ label: string; value: AppLanguage }>>(() => [
  { label: '中', value: 'zh' },
  { label: 'EN', value: 'en' },
])
</script>

<template>
  <div class="language-switch">
    <button
      v-for="language in languages"
      :key="language.value"
      class="language-option"
      :class="{ active: appStore.language === language.value }"
      type="button"
      @click="applyLanguage(language.value)"
    >
      {{ language.label }}
    </button>
  </div>
</template>

<style scoped lang="scss">
.language-switch {
  padding: 2px;
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  display: inline-flex;
  align-items: center;
  background: var(--bg-muted);
}

.language-option {
  min-width: 2.5rem;
  border: 0;
  border-radius: var(--rounded-xs);
  color: var(--text-secondary);
  background: transparent;
  cursor: pointer;
  font-size: var(--text-xs);
  line-height: 1.714rem;
  transition:
    color 0.2s ease,
    background 0.2s ease,
    box-shadow 0.2s ease;

  &:hover {
    color: var(--text-color);
  }

  &.active {
    color: var(--text-white);
    background: var(--primary-color);
  }
}
</style>
