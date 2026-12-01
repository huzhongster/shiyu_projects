<script setup lang="ts">
/** 枚举 → 中文标签 + 色调的统一标签，避免每个页面各写一套映射。 */
import { computed } from 'vue'

import AppTag from '@/components/ui/AppTag.vue'
import type { Dict, Tone } from '@/services/qualityTypes'

const props = withDefaults(
  defineProps<{
    code?: string | null
    dict: Dict
    tones?: Record<string, Tone>
    fallbackTone?: Tone
    dot?: boolean
    size?: 'sm' | 'md'
  }>(),
  { code: null, tones: () => ({}), fallbackTone: 'neutral', dot: false, size: 'sm' },
)

const label = computed(() => {
  if (!props.code) return '—'
  return props.dict[props.code] ?? props.code
})

const tone = computed<Tone>(() => props.tones[props.code ?? ''] ?? props.fallbackTone)
</script>

<template>
  <AppTag :tone="tone" :dot="dot" :size="size">{{ label }}</AppTag>
</template>
