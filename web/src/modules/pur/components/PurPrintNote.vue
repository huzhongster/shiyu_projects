<script setup lang="ts">
/**
 * 采购收货单打印视图。
 *
 * 只负责版面：调用方把 `PurchaseReceipt` 详情塞进来，点「打印」时浏览器执行
 * `window.print()`，`pur.css` 里的 `@media print` 会隐藏除 `.pur-print` 之外的一切。
 */
import { computed } from 'vue'

import { PRODUCT_NAME } from '@/app/brand'
import { formatDate, formatDateTime, formatMoney, formatQty, toNumber } from '@/services/purchaseApi'
import { RECEIPT_STATUS } from '@/services/purchaseTypes'
import type { PurchaseReceipt } from '@/services/purchaseTypes'

const props = defineProps<{
  receipt: PurchaseReceipt | null
  company?: string
}>()

const lines = computed(() => props.receipt?.lines ?? [])

/** 页脚默认落公司名，未传时用产品名当抬头占位 */
const footerName = computed(() => props.company ?? `${PRODUCT_NAME} · 采购管理`)

const defectTotal = computed(() =>
  lines.value.reduce((sum, line) => sum + toNumber(line.defectQty), 0),
)

function qualifiedOf(line: { qty: number; qualifiedQty?: number }): number {
  const qualified = line.qualifiedQty
  if (qualified === undefined || qualified === null) return toNumber(line.qty)
  return toNumber(qualified)
}

function print(): void {
  window.print()
}
</script>

<template>
  <div v-if="receipt" class="pur-print">
    <h1 class="pur-print__title">采购收货单</h1>
    <div class="pur-print__meta">
      <span>收货单号：{{ receipt.receiptNo }}</span>
      <span>状态：{{ RECEIPT_STATUS[receipt.status] ?? receipt.status }}</span>
      <span>供应商：{{ receipt.supplierName ?? '—' }}</span>
      <span>采购订单：{{ receipt.poNo ?? '—' }}</span>
      <span>收货日期：{{ formatDate(receipt.receiptDate) }}</span>
      <span>打印时间：{{ formatDateTime(new Date().toISOString()) }}</span>
    </div>

    <table>
      <thead>
        <tr>
          <th style="width: 40px">#</th>
          <th>物料编码</th>
          <th>物料名称</th>
          <th class="num">应收数量</th>
          <th class="num">合格数量</th>
          <th class="num">不良数量</th>
          <th class="num">单价</th>
          <th class="num">金额</th>
          <th>批次号</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(line, index) in lines" :key="line.id ?? index">
          <td>{{ index + 1 }}</td>
          <td>{{ line.productCode ?? '—' }}</td>
          <td>{{ line.productName ?? '—' }}</td>
          <td class="num">{{ formatQty(line.qty) }}</td>
          <td class="num">{{ formatQty(qualifiedOf(line)) }}</td>
          <td class="num">{{ formatQty(line.defectQty ?? 0) }}</td>
          <td class="num">{{ formatMoney(line.price) }}</td>
          <td class="num">{{ formatMoney(line.amount ?? toNumber(line.qty) * toNumber(line.price)) }}</td>
          <td>{{ line.batchNo ?? '—' }}</td>
        </tr>
        <tr v-if="!lines.length">
          <td colspan="9">无明细</td>
        </tr>
      </tbody>
      <tfoot>
        <tr>
          <th colspan="3">合计</th>
          <th class="num">{{ formatQty(receipt.totalQty) }}</th>
          <th class="num">{{ formatQty(toNumber(receipt.totalQty) - defectTotal) }}</th>
          <th class="num">{{ formatQty(defectTotal) }}</th>
          <th class="num">—</th>
          <th class="num">{{ formatMoney(receipt.totalAmount) }}</th>
          <th>—</th>
        </tr>
      </tfoot>
    </table>

    <div class="pur-print__foot">
      <span>收货人：____________</span>
      <span>质检员：____________</span>
      <span>仓管员：____________</span>
    </div>
    <div v-if="receipt.note" class="pur-print__foot">备注：{{ receipt.note }}</div>
    <div class="pur-print__foot">{{ footerName }}</div>

    <div class="pur-print__actions">
      <button type="button" class="cfg-link" @click="print">打印 / 另存为 PDF</button>
    </div>
  </div>
</template>
