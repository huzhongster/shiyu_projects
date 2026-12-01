<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const device = computed(() => route.meta.device === 'pda' ? 'pda' : 'mobile')
</script>

<template>
  <div class="mobile-layout" :data-device="device">
    <header class="mobile-layout__nav">
      <button type="button" aria-label="返回" @click="$router.back()">←</button>
      <strong>{{ route.meta.title }}</strong>
      <span />
    </header>
    <main class="mobile-layout__content"><RouterView /></main>
  </div>
</template>

<style scoped>
.mobile-layout {
  min-height: 100%;
  color: var(--text-1);
  background: var(--canvas);
  font-size: var(--mob-t-body);
}

.mobile-layout__nav {
  position: sticky;
  z-index: var(--z-sticky);
  top: 0;
  display: grid;
  grid-template-columns: var(--touch-min) 1fr var(--touch-min);
  align-items: center;
  height: var(--mob-nav-h);
  border-bottom: 1px solid var(--line);
  background: var(--surface);
}

.mobile-layout__nav button {
  width: var(--touch-min);
  height: var(--touch-min);
  padding: 0;
  border: 0;
  background: transparent;
  font-size: var(--mob-t-xl);
}

.mobile-layout__nav strong {
  overflow: hidden;
  font-size: var(--mob-t-title);
  font-weight: 600;
  text-align: center;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mobile-layout__content {
  min-height: calc(100vh - var(--mob-nav-h));
  padding: var(--mob-pad);
  padding-bottom: calc(var(--mob-btn-h) + var(--mob-safe-bottom) + var(--mob-gap));
}
</style>
