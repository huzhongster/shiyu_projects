<script setup lang="ts">
import { computed } from 'vue'
import type { StatusTone } from '@/types/ui'

const props = withDefaults(defineProps<{
  tone?: StatusTone
  processColor?: 1 | 2 | 3 | 4 | 5 | 6 | 7
  dot?: boolean
  size?: 'sm' | 'md'
  solid?: boolean
}>(), {
  tone: 'neutral',
  processColor: undefined,
  dot: false,
  size: 'md',
  solid: false,
})

const style = computed(() => props.processColor ? {
  '--tag-color': `var(--tag-${props.processColor})`,
} : undefined)
</script>

<template>
  <span
    class="app-tag"
    :class="[`app-tag--${tone}`, `app-tag--${size}`, { 'app-tag--process': processColor, 'app-tag--solid': solid }]"
    :style="style"
  >
    <span v-if="dot" class="app-tag__dot" aria-hidden="true" />
    <slot />
  </span>
</template>

<style scoped>
.app-tag {
  --tag-color: var(--text-2);
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  max-width: 100%;
  height: var(--sp-5);
  padding: 0 var(--sp-2);
  border-radius: var(--r-xs);
  color: var(--tag-color);
  background: var(--fill-2);
  font-size: var(--fs-12);
  line-height: var(--fs-16);
  white-space: nowrap;
}

.app-tag--sm {
  height: 18px;
}

.app-tag--running {
  --tag-color: var(--status-running);
}

.app-tag--idle,
.app-tag--neutral {
  --tag-color: var(--text-2);
}

.app-tag--done {
  --tag-color: var(--status-done);
}

.app-tag--delay {
  --tag-color: var(--status-delay);
  background: var(--danger-soft);
}

.app-tag--warning {
  --tag-color: var(--warn);
  background: var(--warn-soft);
}

.app-tag--process {
  color: var(--tag-color);
  background: var(--brand-50);
}

.app-tag--solid {
  color: var(--text-on-brand);
  background: var(--tag-5);
}

.app-tag__dot {
  width: var(--sp-1);
  height: var(--sp-1);
  border-radius: var(--r-full);
  background: currentColor;
}
</style>
