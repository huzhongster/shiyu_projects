<script setup lang="ts">
/** RS-08 进销存报表 */
import RsStandardReport from '../components/RsStandardReport.vue'
import type { RsFilterField } from '../components/types'

const fields: RsFilterField[] = [
  { key: 'range', label: '统计时间', type: 'range', fromKey: 'dateFrom', toKey: 'dateTo' },
  { key: 'productKeyword', label: '产品', type: 'input', placeholder: '产品名称 / 编号' },
  { key: 'warehouseIds', label: '仓库', type: 'input', placeholder: '仓库名称' },
]
</script>

<template>
  <RsStandardReport
    code="INV_STOCK"
    title="进销存报表"
    description="期初 + 入库 − 出库 = 期末，金额与库存余额对账（容差 0.01）；周转率按平均库存口径计算。"
    :fields="fields"
    show-chart
    :chart-height="220"
    :kpi-columns="5"
  >
    <template #cell-checkLabel="{ row }">
      <span :class="row.checkLabel === '一致' ? '' : 'rs-danger-text'">
        {{ row.checkLabel }}
      </span>
    </template>
    <template #cell-closingAmount="{ value }">
      <strong>{{ Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2 }) }}</strong>
    </template>
  </RsStandardReport>
</template>
