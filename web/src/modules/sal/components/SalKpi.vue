<script setup lang="ts">
/** 销售页面顶部的小统计卡。 */
withDefaults(
  defineProps<{
    label: string
    value: number | string
    unit?: string
    tone?: 'default' | 'brand' | 'warn' | 'danger'
  }>(),
  { unit: '', tone: 'default' },
)
</script>

<template>
  <div class="sal-kpi" :class="tone === 'default' ? '' : `sal-kpi--${tone}`">
    <div class="sal-kpi__label">{{ label }}</div>
    <div class="sal-kpi__value">
      {{ value }}<small v-if="unit">{{ unit }}</small>
    </div>
  </div>
</template>
