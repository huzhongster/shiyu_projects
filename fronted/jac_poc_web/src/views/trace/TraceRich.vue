<template>
  <span class="tr-rich">
    <template v-for="(p, i) in parts" :key="i">
      <span v-if="p.t != null">{{ p.t }}</span>
      <b v-else-if="p.b != null" class="tr-b">{{ p.b }}</b>
      <span v-else-if="p.m != null" class="tr-m">{{ p.m }}</span>
      <span v-else-if="p.eq != null" class="tr-eq">{{ p.eq }}</span>
      <span v-else-if="p.d != null" class="tr-d">{{ p.d }}</span>
      <b v-else-if="p.ng != null" class="tr-ng">{{ p.ng }}</b>
      <b v-else-if="p.wn != null" class="tr-wn">{{ p.wn }}</b>
    </template>
  </span>
</template>

<script setup>
defineProps({
  parts: { type: Array, default: () => [] },
});
</script>

<style scoped>
.tr-rich { word-break: break-word; }
.tr-b { color: var(--c-text-1); font-weight: 700; }
.tr-m { font-family: var(--font-num); font-size: var(--fs-body); font-weight: 700; color: var(--c-text-1); }
.tr-eq { font-family: var(--font-num); font-size: var(--fs-aux); font-weight: 700; color: var(--c-text-1); }
.tr-d { color: var(--c-text-3); }
.tr-ng { color: var(--c-danger); font-weight: 700; }
.tr-wn { color: var(--c-warning); font-weight: 700; }
</style>
