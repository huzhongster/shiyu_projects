<script setup lang="ts">
/** 库存页面顶部的小统计卡（样式前缀 inv-）。 */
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
  <div class="inv-kpi" :class="tone === 'default' ? '' : `inv-kpi--${tone}`">
    <div class="inv-kpi__label">{{ label }}</div>
    <div class="inv-kpi__value">
      {{ value }}<small v-if="unit">{{ unit }}</small>
    </div>
  </div>
</template>
