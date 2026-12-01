<script setup lang="ts">
/** INV-04 调拨单：同物料在仓库之间转移，调出仓与调入仓不能相同。 */
import InvDocPage from '@/modules/inv/components/InvDocPage.vue'
</script>

<template>
  <InvDocPage
    page-id="INV-04"
    order-type="TRANSFER"
    title="调拨单"
    description="调拨同时生成调出（-）与调入（+）两笔流水，同一物料调出仓与调入仓不可相同。"
  />
</template>
