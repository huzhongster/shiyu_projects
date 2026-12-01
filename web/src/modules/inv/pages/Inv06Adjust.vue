<script setup lang="ts">
/** INV-06 调整单：盘盈 / 盘亏 / 手工调整，必须填写调整原因。 */
import InvDocPage from '@/modules/inv/components/InvDocPage.vue'
</script>

<template>
  <InvDocPage
    page-id="INV-06"
    order-type="ADJUST"
    title="调整单"
    description="调整单用于盘盈盘亏与手工纠偏，必须填写调整原因，确认后立即改变结存。"
  />
</template>
