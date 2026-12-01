<script setup lang="ts">
/** RS-07 工资报表与月结 */
import { computed } from 'vue'
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'

const fields: RsFilterField[] = [
  { key: 'range', label: '核算区间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  { key: 'keyword', label: '员工', type: 'input', placeholder: '姓名 / 工号' },
]

const today = new Date()
const monthEnd = computed(() => {
  const pad = (value: number) => String(value).padStart(2, '0')
  return {
    dateFrom: `${today.getFullYear()}-${pad(today.getMonth() + 1)}-01`,
    dateTo: `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`,
  }
})
</script>

<template>
  <RsStandardReport
    code="WAGE_SHEET"
    title="工资报表与月结"
    description="按员工汇总计件 / 计时工资与调整、扣款，核算月份取所选区间的结束月；历史月份锁定后不可再改。"
    :fields="fields"
    :initial="monthEnd"
    :kpi-columns="4"
  >
    <template #cell-payableAmount="{ value }">
      <strong>{{ Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2 }) }}</strong>
    </template>
    <template #cell-deductAmount="{ row }">
      <span :class="Number(row.deductAmount) > 0 ? 'rs-danger-text' : 'rs-muted'">
        {{ Number(row.deductAmount) > 0 ? `-${Number(row.deductAmount).toFixed(2)}` : '—' }}
      </span>
    </template>
  </RsStandardReport>
</template>
