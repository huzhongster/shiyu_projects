<script setup lang="ts">
/** 送货单 A4 打印视图（发货单详情 → 「打印送货单」）。 */
import { computed } from 'vue'

import { formatDate, formatMoney, formatQty } from '@/services/salesApi'
import type { Shipment } from '@/services/salesTypes'
import { toChineseAmount } from '@/modules/sal/utils/money'

const props = defineProps<{ shipment: Shipment | null }>()

const lines = computed(() => props.shipment?.lines ?? [])
const totalAmount = computed(() => Number(props.shipment?.totalAmount ?? 0))
const totalQty = computed(() =>
  lines.value.reduce((sum, line) => sum + Number(line.qty ?? 0), 0),
)
</script>

<template>
  <div v-if="shipment" class="sal-print">
    <h1 class="sal-print__title">送 货 单</h1>
    <div class="sal-print__meta">
      <div>客户名称：{{ shipment.customerName ?? '—' }}</div>
      <div>发货单号：{{ shipment.shipmentNo }}</div>
      <div>关联订单：{{ shipment.soNo ?? '—' }}</div>
      <div>发货日期：{{ formatDate(shipment.shipmentDate) }}</div>
      <div>承运商：{{ shipment.carrier ?? '—' }}</div>
      <div>运单号：{{ shipment.logisticsNo ?? '—' }}</div>
      <div>收货人：{{ shipment.contactName ?? '—' }}</div>
      <div>联系电话：{{ shipment.contactPhone ?? '—' }}</div>
      <div style="grid-column: span 2">收货地址：{{ shipment.address ?? '—' }}</div>
    </div>

    <table>
      <thead>
        <tr>
          <th style="width: 40px">序号</th>
          <th style="width: 110px">物料编码</th>
          <th>品名</th>
          <th class="num" style="width: 80px">数量</th>
          <th class="num" style="width: 90px">单价</th>
          <th class="num" style="width: 100px">金额</th>
          <th style="width: 140px">批次号</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(line, index) in lines" :key="line.id ?? index">
          <td>{{ index + 1 }}</td>
          <td>{{ line.productCode ?? '—' }}</td>
          <td>{{ line.productName ?? '—' }}</td>
          <td class="num">{{ formatQty(line.qty) }}</td>
          <td class="num">{{ formatMoney(line.price) }}</td>
          <td class="num">{{ formatMoney(line.amount) }}</td>
          <td>{{ line.batchNo ?? '—' }}</td>
        </tr>
        <tr v-if="!lines.length">
          <td colspan="7" style="text-align: center">（无明细）</td>
        </tr>
      </tbody>
      <tfoot>
        <tr>
          <td colspan="3">合计</td>
          <td class="num">{{ formatQty(totalQty) }}</td>
          <td />
          <td class="num">{{ formatMoney(totalAmount) }}</td>
          <td />
        </tr>
      </tfoot>
    </table>

    <p style="margin-top: 8px">金额大写：<span class="sal-cash">{{ toChineseAmount(totalAmount) }}</span></p>
    <p v-if="shipment.note" style="margin-top: 4px">备注：{{ shipment.note }}</p>

    <div class="sal-print__foot">
      <div>制单人：______________</div>
      <div>送货人：______________</div>
      <div>客户签收：______________</div>
    </div>
  </div>
</template>
