<template>
  <div v-if="loading" class="panel page-state" role="status" aria-live="polite">
    <div class="page-state__skeleton" aria-hidden="true">
      <span v-for="n in rows" :key="n"></span>
    </div>
    <p class="page-state__text">{{ loadingText || t('common.loading') }}</p>
  </div>

  <div v-else-if="error" class="panel page-state" role="alert">
    <h3 class="page-state__title">{{ title || t('common.loadFailed') }}</h3>
    <p class="page-state__text">{{ error }}</p>
    <button class="btn btn-sm" type="button" @click="$emit('retry')">{{ retryText || t('common.retry') }}</button>
  </div>

  <div v-else-if="empty" class="panel page-state">
    <p class="page-state__text">{{ description || t('common.empty') }}</p>
    <slot name="empty-action" />
  </div>

  <slot v-else />
</template>

<script setup>
import { useLocale } from '@/i18n';

defineProps({
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  empty: { type: Boolean, default: false },
  title: { type: String, default: '' },
  description: { type: String, default: '' },
  loadingText: { type: String, default: '' },
  retryText: { type: String, default: '' },
  rows: { type: Number, default: 4 },
});
defineEmits(['retry']);
const { t } = useLocale();
</script>

<style scoped>
.page-state { min-height: 160px; display: flex; flex-direction: column; align-items: flex-start; justify-content: center; gap: 12px; }
.page-state__title { font-size: var(--fs-subtitle); line-height: var(--lh-subtitle); font-weight: 500; }
.page-state__text { color: var(--c-text-2); font-size: var(--fs-body); line-height: var(--lh-body); }
.page-state__skeleton { width: 100%; display: grid; gap: 8px; }
.page-state__skeleton span {
  display: block; height: 32px; border-radius: var(--r-small);
  background: linear-gradient(90deg, var(--c-line) 25%, var(--c-primary-05) 37%, var(--c-line) 63%);
  background-size: 400% 100%; animation: page-state-shimmer 1.4s ease infinite;
}
@keyframes page-state-shimmer {
  0% { background-position: 100% 0; }
  100% { background-position: 0 0; }
}
</style>
