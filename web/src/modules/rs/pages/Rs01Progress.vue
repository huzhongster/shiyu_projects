<script setup lang="ts">
/** RS-01 生产进度表 */
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'
import type { ReportQueryRequest, ReportRow } from '@/services/reportTypes'

const fields: RsFilterField[] = [
  { key: 'range', label: '生产时间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  { key: 'woNo', label: '工单编号', type: 'input', placeholder: '输入工单号' },
  { key: 'productKeyword', label: '产品', type: 'input', placeholder: '产品名称 / 编号' },
  { key: 'processKeyword', label: '工序', type: 'input', placeholder: '工序名称' },
  {
    key: 'statuses',
    label: '状态',
    type: 'tags',
    options: [
      { label: '待生产', value: 'DRAFT,PENDING,RELEASED' },
      { label: '生产中', value: 'RUNNING' },
      { label: '已暂停', value: 'PAUSED' },
      { label: '已完成', value: 'FINISHED,CLOSED' },
    ],
  },
  {
    key: 'sort',
    label: '排序',
    type: 'select',
    placeholder: '交期紧迫度',
    options: [
      { label: '交期紧迫度', value: '' },
      { label: '计划完工时间', value: 'planEndAt' },
      { label: '延误天数', value: '-delayDays' },
      { label: '进度', value: '-progress' },
    ],
  },
]

const kpiFilters: Record<string, ReportQueryRequest> = {
  delayed: { statuses: 'RUNNING,PAUSED,PENDING,RELEASED', delayedOnly: 1 },
  dueSoon: { dueSoonOnly: 1 },
}

function expectedInsufficient(row: ReportRow): boolean {
  return row.expectedEndAt === null || row.expectedEndAt === undefined || row.expectedInsufficient === true
}
</script>

<template>
  <RsStandardReport
    ref="reportRef"
    code="PROD_PROGRESS"
    title="生产进度表"
    description="按工单跟踪计划 / 实际进度、当前工序与责任人；延期与临期工单高亮，支持点击 KPI 快速筛选。"
    :fields="fields"
    :kpi-filters="kpiFilters"
    sortable
    :kpi-columns="4"
    :max-height="600"
  >
    <template #cell-woNo="{ row }">
      <span class="rs-link">{{ row.woNo }}</span>
    </template>

    <template #cell-expectedEndAt="{ row }">
      <span
        v-if="expectedInsufficient(row)"
        class="rs-muted"
        :title="'近 3 日无有效报工，无法外推预计完工时间'"
      >数据不足</span>
      <span v-else>{{ String(row.expectedEndAt).slice(0, 10) }}</span>
    </template>

    <template #cell-delayDays="{ row }">
      <span :class="Number(row.delayDays) > 0 ? 'rs-danger-text' : 'rs-muted'">
        {{ Number(row.delayDays) > 0 ? `延期 ${row.delayDays} 天` : '今天到期前' }}
      </span>
    </template>
  </RsStandardReport>
</template>
