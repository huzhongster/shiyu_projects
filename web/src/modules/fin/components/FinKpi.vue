<script setup lang="ts">
/** 财务模块顶部统计卡（样式前缀 fin-，与 pur/sal 的 KPI 卡同构）。 */
withDefaults(
  defineProps<{
    label: string
    value: number | string
    unit?: string
    tone?: 'default' | 'brand' | 'warn' | 'danger'
    hint?: string
  }>(),
  { unit: '', tone: 'default', hint: '' },
)
</script>

<template>
  <div class="fin-kpi" :class="tone === 'default' ? '' : `fin-kpi--${tone}`">
    <div class="fin-kpi__label">{{ label }}</div>
    <div class="fin-kpi__value">
      {{ value }}<small v-if="unit">{{ unit }}</small>
    </div>
    <div v-if="hint" class="fin-kpi__hint">{{ hint }}</div>
  </div>
</template>
