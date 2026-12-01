<script setup lang="ts">
/** INV-02 入库单：采购入库 / 成品入库 / 退料入库 / 其他入库。 */
import InvDocPage from '@/modules/inv/components/InvDocPage.vue'
</script>

<template>
  <InvDocPage
    page-id="INV-02"
    order-type="IN"
    title="入库单"
    description="入库单确认后增加仓库结存并写入一条入库流水；批次台账同步累加。"
  />
</template>
