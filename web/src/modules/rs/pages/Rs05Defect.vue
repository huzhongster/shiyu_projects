<script setup lang="ts">
/** RS-05 不良品项分析 */
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'

const fields: RsFilterField[] = [
  { key: 'range', label: '统计时间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  { key: 'keyword', label: '不良项', type: 'input', placeholder: '输入不良项名称' },
  { key: 'productKeyword', label: '产品', type: 'input', placeholder: '产品名称 / 编号' },
]
</script>

<template>
  <RsStandardReport
    code="DEFECT_ANALYSIS"
    title="不良品项分析"
    description="按不良项统计数量、占比与累计占比（帕累托），标注周同比与主要责任归属；占比不可加，因此不显示合计行。"
    :fields="fields"
    show-chart
    :show-totals="false"
    :chart-height="260"
    :kpi-columns="4"
  >
    <template #cell-share="{ value }">
      <span class="rs-warn-text">{{ Number(value).toFixed(2) }}%</span>
    </template>
    <template #cell-cumulativeShare="{ value }">
      {{ Number(value).toFixed(2) }}%
    </template>
    <template #cell-wow="{ row }">
      <span :class="Number(row.wow) > 0 ? 'rs-danger-text' : ''">
        {{ Number(row.wow) > 0 ? '↑' : Number(row.wow) < 0 ? '↓' : '—' }}
        {{ Math.abs(Number(row.wow)).toFixed(1) }}%
      </span>
    </template>
  </RsStandardReport>
</template>
