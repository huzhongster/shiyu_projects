<script setup lang="ts">
/** 采购页面顶部的小统计卡（与销售模块同构，样式前缀 pur-）。 */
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
  <div class="pur-kpi" :class="tone === 'default' ? '' : `pur-kpi--${tone}`">
    <div class="pur-kpi__label">{{ label }}</div>
    <div class="pur-kpi__value">
      {{ value }}<small v-if="unit">{{ unit }}</small>
    </div>
  </div>
</template>
