<script setup lang="ts">
/** INV-03 出库单：领料 / 销售 / 其他 / 手工出库。 */
import InvDocPage from '@/modules/inv/components/InvDocPage.vue'
</script>

<template>
  <InvDocPage
    page-id="INV-03"
    order-type="OUT"
    title="出库单"
    description="出库按「可用量 = 结存 − 锁定」预检，不足会被直接拒绝（STOCK_NOT_ENOUGH）。"
  />
</template>
