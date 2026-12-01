<script setup lang="ts">
import type { StatusTone } from '@/types/ui'

withDefaults(defineProps<{
  label: string
  value: string | number
  unit?: string
  tone?: StatusTone
}>(), {
  unit: '',
  tone: 'neutral',
})
</script>

<template>
  <article class="metric-card" :class="`metric-card--${tone}`">
    <div class="metric-card__label">{{ label }}</div>
    <div class="metric-card__value num">{{ value }}<span v-if="unit" class="metric-card__unit">{{ unit }}</span></div>
    <div v-if="$slots.default" class="metric-card__extra"><slot /></div>
  </article>
</template>

<style scoped>
.metric-card {
  min-width: 0;
  padding: var(--sp-4);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.metric-card__label {
  color: var(--header-text);
  font-size: var(--fs-12);
}

.metric-card__value {
  margin-top: var(--sp-2);
  color: var(--text-1);
  font-size: var(--fs-40);
  font-weight: 600;
  line-height: 48px;
}

.metric-card--running .metric-card__value { color: var(--info); }
.metric-card--done .metric-card__value { color: var(--brand-ink); }
.metric-card--delay .metric-card__value { color: var(--danger); }
.metric-card--warning .metric-card__value { color: var(--warn); }

.metric-card__unit {
  margin-left: var(--sp-1);
  color: var(--text-3);
  font-size: var(--fs-12);
  font-weight: 400;
}

.metric-card__extra {
  margin-top: var(--sp-2);
  color: var(--text-2);
  font-size: var(--fs-12);
}
</style>
