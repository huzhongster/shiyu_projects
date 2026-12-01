<script setup lang="ts">
/** RS-02 产量统计 */
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'

const fields: RsFilterField[] = [
  { key: 'range', label: '统计时间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  {
    key: 'granularity',
    label: '粒度',
    type: 'select',
    placeholder: '全部时段',
    options: [
      { label: '按日', value: 'DAY' },
      { label: '按周', value: 'WEEK' },
      { label: '按月', value: 'MONTH' },
    ],
  },
  { key: 'productKeyword', label: '产品', type: 'input', placeholder: '产品名称 / 编号' },
]
</script>

<template>
  <RsStandardReport
    code="OUTPUT_STATS"
    title="产量统计"
    description="按时间粒度汇总良品、不良与工时，图中叠加不良率折线，用于观察产出趋势与质量波动。"
    :fields="fields"
    :initial="{ granularity: 'DAY' }"
    show-chart
    :chart-height="240"
    :kpi-columns="4"
  >
    <template #cell-goodQty="{ value }">{{ Number(value).toLocaleString('zh-CN') }}</template>
  </RsStandardReport>
</template>
