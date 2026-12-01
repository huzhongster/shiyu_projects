<script setup lang="ts">
/** 报价单 A4 打印视图（SAL-07 详情 → 「打印报价单」）。 */
import { computed } from 'vue'

import { formatDate, formatMoney, formatQty, toNumber } from '@/services/salesApi'
import type { QuotePrintData } from '@/services/quotationTypes'
import { toChineseAmount } from '@/modules/sal/utils/money'

const props = defineProps<{ data: QuotePrintData | null }>()

const header = computed(() => props.data?.header ?? {})
const lines = computed(() => props.data?.lines ?? [])
const totals = computed(() => props.data?.totals ?? {})
const totalAmount = computed(() => toNumber(totals.value.totalAmount))
const taxRate = computed(() => {
  const rate = toNumber(header.value.taxRate)
  return `${(rate * 100).toFixed(2)}%`
})
</script>

<template>
  <div v-if="data" class="sal-print">
    <h1 class="sal-print__title">报 价 单</h1>
    <div class="sal-print__meta">
      <div>报价单号：{{ header.quoteNo ?? '—' }}</div>
      <div>版本：V{{ header.versionNo ?? 1 }}</div>
      <div>客户名称：{{ header.customerName ?? '—' }}</div>
      <div>询价单号：{{ header.inquiryNo ?? '—' }}</div>
      <div>有效期：{{ formatDate(header.validFrom) }} ~ {{ formatDate(header.validUntil) }}</div>
      <div>状态：{{ header.statusLabel ?? '—' }}</div>
      <div>业务员：{{ header.applicantName ?? '—' }}</div>
      <div>审核时间：{{ formatDate(header.auditedAt) }}</div>
    </div>

    <table>
      <thead>
        <tr>
          <th style="width: 40px">序号</th>
          <th style="width: 110px">物料编码</th>
          <th>品名</th>
          <th style="width: 130px">规格</th>
          <th class="num" style="width: 80px">数量</th>
          <th style="width: 60px">单位</th>
          <th class="num" style="width: 90px">含税单价</th>
          <th class="num" style="width: 100px">金额</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(line, index) in lines" :key="line.seq ?? index">
          <td>{{ line.seq ?? index + 1 }}</td>
          <td>{{ line.productCode ?? '—' }}</td>
          <td>{{ line.productName ?? '—' }}</td>
          <td>{{ line.spec ?? '—' }}</td>
          <td class="num">{{ formatQty(line.qty) }}</td>
          <td>{{ line.unitName ?? '—' }}</td>
          <td class="num">{{ formatMoney(line.price) }}</td>
          <td class="num">{{ formatMoney(line.amount) }}</td>
        </tr>
        <tr v-if="!lines.length">
          <td colspan="8" style="text-align: center">（无明细）</td>
        </tr>
      </tbody>
      <tfoot>
        <tr>
          <td colspan="4">合计</td>
          <td class="num">{{ formatQty(totals.totalQty) }}</td>
          <td />
          <td class="num">{{ taxRate }}</td>
          <td class="num">{{ formatMoney(totals.totalAmount) }}</td>
        </tr>
      </tfoot>
    </table>

    <p style="margin-top: 8px">
      金额大写：<span class="sal-cash">{{ toChineseAmount(totalAmount) }}</span>
    </p>
    <p style="margin-top: 4px">
      价税合计 {{ formatMoney(totals.totalAmount) }}（{{ header.currency ?? 'CNY' }}），
      不含税 {{ formatMoney(totals.amountExTax) }}，税额 {{ formatMoney(totals.taxAmount) }}。
    </p>
    <p v-if="header.note || data.footer?.note" style="margin-top: 4px">
      备注：{{ data.footer?.note || header.note }}
    </p>

    <div class="sal-print__foot">
      <div>制单人：______________</div>
      <div>审核人：______________</div>
      <div>客户确认：______________</div>
    </div>
  </div>
</template>
