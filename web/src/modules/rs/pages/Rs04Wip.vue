<script setup lang="ts">
/** RS-04 在制品报表 */
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'

const fields: RsFilterField[] = [
  { key: 'range', label: '开工时间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  { key: 'woNo', label: '工单编号', type: 'input', placeholder: '输入工单号' },
  { key: 'productKeyword', label: '产品', type: 'input', placeholder: '产品名称 / 编号' },
  { key: 'warehouseIds', label: '仓库', type: 'input', placeholder: '仓库名称' },
]
</script>

<template>
  <RsStandardReport
    code="WIP"
    title="在制品报表"
    description="按工单 / 工序统计已报良品与在制数量、在制金额，停留超过 7 天的工序标记呆滞，便于盘点与清理。"
    :fields="fields"
    :kpi-columns="4"
  >
    <template #cell-abnormal="{ row }">
      <span :class="row.abnormal ? 'rs-danger-text' : 'rs-muted'">{{ row.abnormal || '正常' }}</span>
    </template>
    <template #cell-stayDays="{ row }">
      <span :class="Number(row.stayDays) > 7 ? 'rs-warn-text' : ''">{{ row.stayDays }} 天</span>
    </template>
  </RsStandardReport>
</template>
