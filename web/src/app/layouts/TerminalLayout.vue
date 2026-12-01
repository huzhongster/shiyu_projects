<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const device = computed(() => route.meta.device === 'screen' ? 'screen' : 'kiosk')
</script>

<template>
  <main class="terminal-layout" :data-device="device">
    <RouterView />
  </main>
</template>

<style scoped>
.terminal-layout {
  min-height: 100%;
  color: var(--text-1);
  background: var(--canvas);
}

.terminal-layout[data-device='screen'] {
  background: var(--scr-bg);
}
</style>
