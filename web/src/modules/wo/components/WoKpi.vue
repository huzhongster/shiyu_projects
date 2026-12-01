<script setup lang="ts">
/** 生产管理页面顶部小统计卡（左侧 3px 色条区分语义色）。 */
withDefaults(defineProps<{
  label: string
  value: number | string
  unit?: string
  tone?: 'default' | 'brand' | 'warn' | 'danger' | 'done'
}>(), {
  unit: '',
  tone: 'default',
})
</script>

<template>
  <div class="wo-kpi" :class="tone === 'default' ? '' : `wo-kpi--${tone}`">
    <div class="wo-kpi__label">{{ label }}</div>
    <div class="wo-kpi__value">
      {{ value }}<small v-if="unit">{{ unit }}</small>
    </div>
  </div>
</template>
