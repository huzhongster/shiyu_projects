<template>
  <svg
    class="menu-icon-svg"
    viewBox="0 0 16 16"
    :width="size"
    :height="size"
    :style="{ width: `${size}px`, height: `${size}px`, flex: `0 0 ${size}px` }"
    fill="none"
    stroke="currentColor"
    stroke-width="1.4"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <template v-if="name === 'overview'">
      <rect x="2.2" y="2.2" width="4.6" height="4.6" rx="0.8" />
      <rect x="9.2" y="2.2" width="4.6" height="4.6" rx="0.8" />
      <rect x="2.2" y="9.2" width="4.6" height="4.6" rx="0.8" />
      <rect x="9.2" y="9.2" width="4.6" height="4.6" rx="0.8" />
    </template>
    <template v-else-if="name === 'datahub'">
      <ellipse cx="8" cy="3.6" rx="4.8" ry="1.9" />
      <path d="M3.2 3.6v4.2c0 1.1 2.1 1.9 4.8 1.9s4.8-.8 4.8-1.9V3.6" />
      <path d="M3.2 7.8v4.2c0 1.1 2.1 1.9 4.8 1.9s4.8-.8 4.8-1.9V7.8" />
    </template>
    <template v-else-if="name === 'tightening'">
      <path d="M10.6 2.3a3 3 0 0 0-3.8 3.8L2.6 10.3a1.4 1.4 0 0 0 2 2l4.2-4.2a3 3 0 0 0 3.8-3.8L11.2 5.7 10 4.5l1.3-1.3z" />
      <path d="M4.1 11.3l.1.1" />
    </template>
    <template v-else-if="name === 'rootcause'">
      <circle cx="8" cy="8" r="5.3" />
      <circle cx="8" cy="8" r="2" />
      <path d="M8 1v2.2M8 12.8V15M1 8h2.2M12.8 8H15" />
    </template>
    <template v-else-if="name === 'trace'">
      <path d="M2.5 4.8h7.8a2.1 2.1 0 0 1 2.1 2.1" />
      <path d="M10.5 3 12.5 4.8 10.5 6.6" />
      <path d="M13.5 11.2H5.7a2.1 2.1 0 0 1-2.1-2.1" />
      <path d="M5.5 10.6 3.5 11.2l2 1.8" />
    </template>
    <template v-else-if="name === 'blockchain'">
      <path d="M6.8 9.2a2.6 2.6 0 0 0 3.7 0l2-2a2.6 2.6 0 0 0-3.7-3.7l-1 1" />
      <path d="M9.2 6.8a2.6 2.6 0 0 0-3.7 0l-2 2a2.6 2.6 0 0 0 3.7 3.7l1-1" />
    </template>
    <template v-else-if="name === 'supplier'">
      <path d="M2.5 13.5V4.3L8 2.2l5.5 2.1v9.2" />
      <path d="M5.2 13.5V9.8h5.6v3.7" />
      <path d="M5.2 6.7h.1M8 6.7h.1M10.7 6.7h.1" />
    </template>
    <template v-else-if="name === 'maintenance'">
      <path d="M1.8 8h2.6l1.4-3.8L8.2 11l1.3-3h2.7" />
    </template>
    <template v-else-if="name === 'rectify'">
      <path d="M3 13l.7-3 7-7a1.4 1.4 0 0 1 2 2l-7 7L3 13z" />
      <path d="M9.6 4.1l2 2" />
    </template>
    <template v-else-if="name === 'inspect'">
      <rect x="3" y="2.5" width="10" height="11" rx="1.5" />
      <path d="M6 2.5v-.7h4v.7" />
      <path d="M5.6 8.1 7.1 9.6l3.2-3.2" />
    </template>
    <template v-else-if="name === 'knowledge'">
      <path d="M2.5 6.1a2 2 0 0 1 2-2H8v8H4.5a2 2 0 0 0-2 2V6.1z" />
      <path d="M13.5 6.1a2 2 0 0 0-2-2H8v8h3.5a2 2 0 0 1 2 2V6.1z" />
    </template>
    <template v-else-if="name === 'vision'">
      <path d="M1.5 8s2.5-4.3 6.5-4.3S14.5 8 14.5 8s-2.5 4.3-6.5 4.3S1.5 8 1.5 8z" />
      <circle cx="8" cy="8" r="1.8" />
    </template>
    <template v-else-if="name === 'qa'">
      <path d="M2.5 3.4h11v7.1H7.8L5 13v-2.5H2.5z" />
      <path d="M8 5.1v3.5M6.2 6.9h3.6" />
    </template>
    <template v-else>
      <circle cx="8" cy="8" r="5.2" />
    </template>
  </svg>
</template>

<script setup>
defineProps({
  name: { type: String, default: '' },
  size: { type: [Number, String], default: 16 },
});
</script>

<style scoped>
.menu-icon-svg {
  display: block;
}
</style>
