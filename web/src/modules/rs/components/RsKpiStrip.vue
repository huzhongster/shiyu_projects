<script setup lang="ts">
/** KPI 卡片条：支持点击（下钻/改排序），danger/warn/brand 三档语义色。 */
import { computed } from 'vue'
import type { ReportKpi } from '@/services/reportTypes'

const props = withDefaults(
  defineProps<{
    kpis: ReportKpi[]
    activeKey?: string
    columns?: number
  }>(),
  { activeKey: '', columns: 4 },
)

const emit = defineEmits<{ select: [kpi: ReportKpi] }>()

const style = computed(() => ({ '--kpi-cols': String(props.columns) }))

function display(value: ReportKpi['value']): string {
  if (typeof value === 'number') {
    return Number.isInteger(value) ? value.toLocaleString('zh-CN') : value.toFixed(2).replace(/\.?0+$/, '')
  }
  return String(value ?? '—')
}

function click(kpi: ReportKpi): void {
  if (kpi.clickable) emit('select', kpi)
}
</script>

<template>
  <div class="rs-kpis" :style="style">
    <div
      v-for="kpi in kpis"
      :key="kpi.key"
      class="rs-kpi"
      :class="[`rs-kpi--${kpi.tone ?? 'default'}`, { 'rs-kpi--clickable': kpi.clickable, 'is-active': activeKey === kpi.key }]"
      :role="kpi.clickable ? 'button' : undefined"
      :tabindex="kpi.clickable ? 0 : undefined"
      @click="click(kpi)"
      @keydown.enter="click(kpi)"
    >
      <div class="rs-kpi__label">{{ kpi.label }}</div>
      <div class="rs-kpi__value">
        {{ display(kpi.value) }}
        <span v-if="kpi.unit" class="rs-kpi__unit">{{ kpi.unit }}</span>
      </div>
      <div v-if="kpi.hint" class="rs-kpi__hint">{{ kpi.hint }}</div>
    </div>
  </div>
</template>
