<template>
  <FmeaWorkbench v-if="sub === 'engine'" />
  <TighteningSmartReport v-else-if="sub === 'suggest'" />
  <div v-else class="panel" style="color:var(--text-dim)">未找到对应的根因分析页面</div>
</template>

<script setup>
import FmeaWorkbench from '@/components/fmea/FmeaWorkbench.vue';
import TighteningSmartReport from '@/components/rootcause/TighteningSmartReport.vue';
defineProps({ sub: { type: String, default: 'engine' } });
</script>
