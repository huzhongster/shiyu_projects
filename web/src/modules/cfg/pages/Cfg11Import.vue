<script setup lang="ts">
/**
 * CFG-11 模板导入。
 *
 * 交互全部在共享组件 `ImportCenter` 里（与基础数据的 BAS-13 数据导入中心同源），
 * 这里只负责钉住页面标识与提示口径。
 */
import ImportCenter from '@/components/business/ImportCenter.vue'
</script>

<template>
  <ImportCenter page-id="CFG-11" />
</template>
