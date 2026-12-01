<script setup lang="ts">
import { useRoute } from 'vue-router'
import AppEmpty from '@/components/ui/AppEmpty.vue'

const route = useRoute()
</script>

<template>
  <section class="module-entry">
    <AppEmpty title="模块入口已预留" :description="`${String(route.meta.title)} 将由对应业务模块注册实现`" />
  </section>
</template>

<style scoped>
.module-entry {
  display: grid;
  min-height: 320px;
  place-items: center;
}
</style>
