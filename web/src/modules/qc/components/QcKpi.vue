<script setup lang="ts">
/** 质量与设备页面顶部的小统计卡。 */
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
  <div class="qc-kpi" :class="tone === 'default' ? '' : `qc-kpi--${tone}`">
    <div class="qc-kpi__label">{{ label }}</div>
    <div class="qc-kpi__value">
      {{ value }}<small v-if="unit">{{ unit }}</small>
    </div>
  </div>
</template>
