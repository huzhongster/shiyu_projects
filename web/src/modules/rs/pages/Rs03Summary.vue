<script setup lang="ts">
/** RS-03 生产报表（单工单口径） */
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'

const fields: RsFilterField[] = [
  { key: 'range', label: '完工时间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  { key: 'woNo', label: '工单编号', type: 'input', placeholder: '输入工单号' },
  { key: 'productKeyword', label: '产品', type: 'input', placeholder: '产品名称 / 编号' },
  {
    key: 'statuses',
    label: '状态',
    type: 'tags',
    options: [
      { label: '执行中', value: 'RUNNING' },
      { label: '已完工', value: 'FINISHED,CLOSED' },
      { label: '已暂停', value: 'PAUSED' },
    ],
  },
]
</script>

<template>
  <RsStandardReport
    code="WO_SUMMARY"
    title="生产报表"
    description="按工单汇总计划数、良品数、不良数与良率、生产周期与准时情况，可导出作为月度生产台账。"
    :fields="fields"
    sortable
    :kpi-columns="4"
  >
    <template #cell-woNo="{ row }">
      <span class="rs-link">{{ row.woNo }}</span>
    </template>
    <template #cell-onTime="{ row }">
      <span :class="row.onTime === '准时' ? '' : 'rs-warn-text'">{{ row.onTime }}</span>
    </template>
  </RsStandardReport>
</template>
