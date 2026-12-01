<script setup lang="ts">
/**
 * 库存流水表格（INV-03 / INV-07 / 结存详情共用）。
 *
 * 只负责展示：方向着色、入库/出库符号、结存数量；筛选与分页由页面负责。
 */
import { computed } from 'vue'

import AppTable from '@/components/ui/AppTable.vue'
import { formatDateTime, formatQty } from '@/services/inventoryApi'
import type { InvTxnRow } from '@/services/inventoryTypes'
import type { TableColumn } from '@/types/ui'

const props = withDefaults(
  defineProps<{
    rows: InvTxnRow[]
    loading?: boolean
    showProduct?: boolean
    showWarehouse?: boolean
    empty?: string
    testid?: string
  }>(),
  {
    loading: false,
    showProduct: true,
    showWarehouse: true,
    empty: '没有符合条件的库存流水',
    testid: 'inv-transactions',
  },
)

const columns = computed<TableColumn[]>(() => {
  const list: TableColumn[] = [{ key: 'occurredAt', title: '发生时间', width: 148 }]
  if (props.showProduct) list.push({ key: 'product', title: '物料', minWidth: 190 })
  if (props.showWarehouse) list.push({ key: 'warehouseName', title: '仓库', width: 108 })
  list.push(
    { key: 'direction', title: '方向', width: 72 },
    { key: 'bizType', title: '业务类型', width: 110 },
    { key: 'qty', title: '数量', width: 104, align: 'right', type: 'number' },
    { key: 'balanceAfter', title: '结存', width: 104, align: 'right', type: 'number' },
    { key: 'bizNo', title: '来源单号', width: 156 },
    { key: 'batchNo', title: '批次', width: 132 },
  )
  return list
})

function signedQty(row: InvTxnRow): string {
  const sign = Number(row.direction) > 0 ? '+' : '−'
  return `${sign}${formatQty(row.qty)}`
}
</script>

<template>
  <AppTable
    :rows="rows"
    :columns="columns"
    row-key="id"
    :loading="loading"
    :empty="empty"
    :testid="testid"
  >
    <template #cell-occurredAt="{ row }">{{ formatDateTime(row.occurredAt) }}</template>
    <template #cell-product="{ row }">
      <div>{{ row.productName ?? '—' }}</div>
      <div class="cfg-muted">{{ row.productCode ?? '—' }}</div>
    </template>
    <template #cell-warehouseName="{ row }">{{ row.warehouseName ?? '—' }}</template>
    <template #cell-direction="{ row }">
      <span :class="Number(row.direction) > 0 ? 'inv-diff-up' : 'inv-diff-down'">
        {{ Number(row.direction) > 0 ? '入库' : '出库' }}
      </span>
    </template>
    <template #cell-bizType="{ row }">{{ row.bizTypeLabel || row.bizType }}</template>
    <template #cell-qty="{ row }">
      <span :class="Number(row.direction) > 0 ? 'inv-diff-up' : 'inv-diff-down'">
        {{ signedQty(row) }}
      </span>
    </template>
    <template #cell-balanceAfter="{ row }">{{ formatQty(row.balanceAfter) }}</template>
    <template #cell-bizNo="{ row }">{{ row.bizNo ?? '—' }}</template>
    <template #cell-batchNo="{ row }">
      <span v-if="row.batchNo" class="inv-batch-chip">{{ row.batchNo }}</span>
      <span v-else class="cfg-muted">—</span>
    </template>
  </AppTable>
</template>
