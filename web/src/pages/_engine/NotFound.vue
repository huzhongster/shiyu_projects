<script setup lang="ts">
import AppButton from '@/components/ui/AppButton.vue'
import AppEmpty from '@/components/ui/AppEmpty.vue'
import { firstAvailablePath } from '@/app/permissions'
</script>

<template>
  <main class="not-found">
    <AppEmpty title="页面不存在或已被移除" description="请从左侧菜单进入已注册页面">
      <AppButton @click="$router.push(firstAvailablePath())">返回可访问页面</AppButton>
    </AppEmpty>
  </main>
</template>

<style scoped>
.not-found {
  display: grid;
  min-height: 100%;
  place-items: center;
  background: var(--canvas);
}
</style>
