<script setup lang="ts">
/** RS-06 员工绩效 */
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'

const fields: RsFilterField[] = [
  { key: 'range', label: '统计时间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  { key: 'keyword', label: '员工', type: 'input', placeholder: '姓名 / 工号' },
  { key: 'employeeIds', label: '指定员工', type: 'input', placeholder: '员工 ID（可逗号分隔）' },
]
</script>

<template>
  <RsStandardReport
    code="EMPLOYEE_PERF"
    title="员工绩效"
    description="以标准工时 ÷ 实际工时衡量效率，附良品数、不良率与计件工资；效率异常（>200% 或 <20%）需复核报工数据。"
    :fields="fields"
    sortable
    :kpi-columns="4"
  >
    <template #cell-efficiency="{ row }">
      <span
        :class="
          Number(row.efficiency) > 200 || Number(row.efficiency) < 20 ? 'rs-danger-text' : ''
        "
      >{{ Number(row.efficiency).toFixed(1) }}%</span>
    </template>
    <template #cell-defectRate="{ row }">
      <span :class="Number(row.defectRate) > 3 ? 'rs-warn-text' : ''">
        {{ Number(row.defectRate).toFixed(2) }}%
      </span>
    </template>
  </RsStandardReport>
</template>
