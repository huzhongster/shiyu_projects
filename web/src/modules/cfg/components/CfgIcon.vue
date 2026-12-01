<script setup lang="ts">
/** CFG 模块内联图标（纯 SVG，无第三方依赖，颜色跟随 currentColor）。 */
import type { CfgIconName } from './icons'

withDefaults(defineProps<{ name: CfgIconName; size?: number }>(), { size: 16 })
</script>

<template>
  <svg
    class="cfg-icon"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="1.8"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
  >
    <template v-if="name === 'plus'">
      <path d="M12 5v14M5 12h14" />
    </template>
    <template v-else-if="name === 'refresh'">
      <path d="M20 11a8 8 0 1 0-2.3 5.7" />
      <path d="M20 5v6h-6" />
    </template>
    <template v-else-if="name === 'edit'">
      <path d="M4 20h4l9.5-9.5a2.1 2.1 0 0 0-3-3L5 17v3Z" />
      <path d="M13.5 6.5l3 3" />
    </template>
    <template v-else-if="name === 'trash'">
      <path d="M4 7h16" />
      <path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" />
      <path d="M6 7l1 12a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-12" />
      <path d="M10 11v6M14 11v6" />
    </template>
    <template v-else-if="name === 'power'">
      <path d="M12 4v7" />
      <path d="M7.5 7a7 7 0 1 0 9 0" />
    </template>
    <template v-else-if="name === 'save'">
      <path d="M5 4h11l3 3v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z" />
      <path d="M8 4v5h7V4" />
      <path d="M8 14h8v7H8z" />
    </template>
    <template v-else-if="name === 'arrow-up'">
      <path d="M12 19V5" />
      <path d="M6 11l6-6 6 6" />
    </template>
    <template v-else-if="name === 'arrow-down'">
      <path d="M12 5v14" />
      <path d="M6 13l6 6 6-6" />
    </template>
    <template v-else-if="name === 'star'">
      <path d="M12 4.5l2.3 4.7 5.2.8-3.8 3.7.9 5.2-4.6-2.4-4.6 2.4.9-5.2L4.5 10l5.2-.8L12 4.5Z" />
    </template>
    <template v-else-if="name === 'check'">
      <path d="M5 12.5l4.5 4.5L19 7" />
    </template>
    <template v-else-if="name === 'close'">
      <path d="M6 6l12 12M18 6L6 18" />
    </template>
    <template v-else-if="name === 'filter'">
      <path d="M4 6h16l-6 7v6l-4 2v-8L4 6Z" />
    </template>
    <template v-else-if="name === 'sliders'">
      <path d="M5 7h14M5 12h14M5 17h14" />
      <circle cx="9" cy="7" r="2" fill="currentColor" stroke="none" />
      <circle cx="15" cy="12" r="2" fill="currentColor" stroke="none" />
      <circle cx="11" cy="17" r="2" fill="currentColor" stroke="none" />
    </template>
    <template v-else-if="name === 'copy'">
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M15 5.5A1.5 1.5 0 0 0 13.5 4H5a1 1 0 0 0-1 1v8.5A1.5 1.5 0 0 0 5.5 15" />
    </template>
    <template v-else-if="name === 'reset'">
      <path d="M4 13a8 8 0 1 1 2.3 5.7" />
      <path d="M4 19v-6h6" />
    </template>
    <template v-else-if="name === 'box'">
      <path d="M12 3.5l8 4.2v8.6l-8 4.2-8-4.2V7.7l8-4.2Z" />
      <path d="M4 7.7l8 4.2 8-4.2" />
      <path d="M12 11.9V20" />
    </template>
    <template v-else-if="name === 'layers'">
      <path d="M12 4l8 4-8 4-8-4 8-4Z" />
      <path d="M4 12l8 4 8-4" />
      <path d="M4 16l8 4 8-4" />
    </template>
    <template v-else-if="name === 'hash'">
      <path d="M9 4L7 20M17 4l-2 16" />
      <path d="M4 9h16M3 15h16" />
    </template>
    <template v-else-if="name === 'grid'">
      <rect x="4" y="4" width="7" height="7" rx="1.5" />
      <rect x="13" y="4" width="7" height="7" rx="1.5" />
      <rect x="4" y="13" width="7" height="7" rx="1.5" />
      <rect x="13" y="13" width="7" height="7" rx="1.5" />
    </template>
    <template v-else-if="name === 'user'">
      <circle cx="12" cy="8.5" r="3.5" />
      <path d="M5 20a7 7 0 0 1 14 0" />
    </template>
    <template v-else-if="name === 'truck'">
      <path d="M3 7h10v9H3z" />
      <path d="M13 10h4l3 3v3h-7" />
      <circle cx="7" cy="18" r="1.8" />
      <circle cx="17" cy="18" r="1.8" />
    </template>
    <template v-else-if="name === 'factory'">
      <path d="M4 20V10l5 3V10l5 3V8l6 4v8H4Z" />
      <path d="M7.5 20v-3M12 20v-3M16.5 20v-3" />
    </template>
    <template v-else-if="name === 'file'">
      <path d="M14 4H7a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V8l-4-4Z" />
      <path d="M14 4v4h4" />
      <path d="M9 13h6M9 17h4" />
    </template>
    <template v-else-if="name === 'tag'">
      <path d="M4 11.5V5a1 1 0 0 1 1-1h6.5L20 12.5 12.5 20 4 11.5Z" />
      <circle cx="8.5" cy="8.5" r="1.4" />
    </template>
    <template v-else-if="name === 'inbox'">
      <path d="M4 13l2.5-8h11L20 13v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-5Z" />
      <path d="M4 13h4l1.5 2.5h5L16 13h4" />
    </template>
    <template v-else-if="name === 'clipboard'">
      <rect x="5" y="5" width="14" height="15" rx="1.5" />
      <path d="M9 5V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v1" />
      <path d="M9 11h6M9 15h4" />
    </template>
  </svg>
</template>

<style scoped>
.cfg-icon {
  flex: 0 0 auto;
  display: block;
}
</style>
