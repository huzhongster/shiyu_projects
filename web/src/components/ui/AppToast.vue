<script setup lang="ts">
import { storeToRefs } from 'pinia'
import AppToastItem from './AppToastItem.vue'
import { useAppStore } from '@/app/store'

const store = useAppStore()
const { toasts } = storeToRefs(store)
</script>

<template>
  <Teleport to="body">
    <div class="app-toast-region" aria-label="全局提示">
      <AppToastItem v-for="message in toasts" :key="message.id" :message="message" @close="store.dismissToast" />
    </div>
  </Teleport>
</template>

<style scoped>
.app-toast-region {
  position: fixed;
  z-index: var(--z-toast);
  top: var(--sp-6);
  left: 50%;
  display: flex;
  align-items: center;
  flex-direction: column;
  gap: var(--sp-2);
  width: min(480px, calc(100vw - 40px));
  transform: translateX(-50%);
  pointer-events: none;
}
</style>
