<template>
  <router-link class="ov-module-card" :class="`is-${module.tone || 'primary'}`" :to="module.to" :aria-label="t(module.titleKey)">
    <div class="ov-module-head">
      <span class="ov-module-icon" aria-hidden="true">
        <MenuIcon :name="module.icon" :size="32" />
      </span>
      <div class="ov-module-heading">
        <h2 class="ov-module-title">{{ t(module.titleKey) }}</h2>
        <p class="ov-module-desc">{{ t(module.descKey) }}</p>
      </div>
      <svg class="ov-module-arrow" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M3 8h10M9 4l4 4-4 4" />
      </svg>
    </div>
    <dl class="ov-module-metrics" :class="{ 'is-two': metrics.length === 2 }">
      <div v-for="m in metrics" :key="m.labelKey" class="ov-module-metric">
        <dt>{{ t(m.labelKey) }}</dt>
        <dd>{{ m.value }}</dd>
      </div>
    </dl>
  </router-link>
</template>

<script setup>
import MenuIcon from '@/components/layout/MenuIcon.vue';
import { useLocale } from '@/i18n';

defineProps({
  module: { type: Object, required: true },
  metrics: { type: Array, default: () => [] },
});

const { t } = useLocale();
</script>

<style scoped>
.ov-module-card {
  --m-color: var(--c-primary);
  --m-tint: var(--c-primary-10);
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 16px;
  min-height: 180px;
  padding: 20px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-card);
  background: var(--c-surface);
  color: inherit;
  text-decoration: none;
  transition: border-color 0.15s ease, background 0.15s ease;
}
.ov-module-card.is-primary { --m-color: var(--c-primary); --m-tint: var(--c-primary-10); }
.ov-module-card.is-warning { --m-color: var(--c-warning); --m-tint: var(--c-warning-bg); }
.ov-module-card.is-success { --m-color: var(--c-success); --m-tint: var(--c-success-bg); }
.ov-module-card.is-brand { --m-color: var(--c-brand); --m-tint: var(--c-danger-bg); }
.ov-module-card:hover {
  border-color: var(--m-color);
  background: var(--m-tint);
}
.ov-module-card:focus-visible {
  outline: 2px solid var(--m-color);
  outline-offset: 2px;
}
.ov-module-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: 0;
}
.ov-module-icon {
  flex: 0 0 56px;
  width: 56px;
  height: 56px;
  border-radius: var(--r-card);
  background: var(--m-color);
  color: #FFFFFF;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.ov-module-heading {
  flex: 1;
  min-width: 0;
}
.ov-module-title {
  font-size: var(--fs-title);
  line-height: var(--lh-title);
  font-weight: var(--fw-bold);
  color: var(--c-text-1);
  transition: color 0.15s ease;
}
.ov-module-card:hover .ov-module-title {
  color: var(--m-color);
}
.ov-module-desc {
  margin-top: 4px;
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  color: var(--c-text-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.ov-module-arrow {
  flex: 0 0 16px;
  color: var(--m-color);
  margin-top: 4px;
  transition: transform 0.15s ease;
}
.ov-module-card:hover .ov-module-arrow {
  transform: translateX(2px);
}
.ov-module-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--c-line);
}
.ov-module-metrics.is-two {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.ov-module-metric {
  min-width: 0;
}
.ov-module-metric dt {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  font-weight: var(--fw-medium);
  color: var(--c-text-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ov-module-metric dd {
  margin-top: 4px;
  font-family: var(--font-num);
  font-size: var(--fs-title);
  line-height: var(--lh-title);
  font-weight: var(--fw-bold);
  color: var(--c-text-1);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ov-module-metric:first-child dd {
  color: var(--m-color);
}
</style>
