<script setup lang="ts">
/**
 * 基础数据行的启用/停用标签。
 *
 * 与业务模块的 `StatusTag` 区别：业务侧传进来的是中文文案（`执行中`），
 * 主数据传进来的是枚举码（`ACTIVE`），所以这里做码 → 文案 → 语气的映射，
 * 并允许调用方用 `labels` 覆盖（例如价目表的 `DRAFT` 想显示成「草稿」）。
 */
import { computed } from 'vue'

import AppTag from '@/components/ui/AppTag.vue'
import { STATUS_LABELS } from '@/services/masterDataTypes'
import type { StatusTone } from '@/types/ui'

const props = withDefaults(
  defineProps<{
    status?: string | null
    /** 覆盖 `STATUS_LABELS` 的文案表 */
    labels?: Record<string, string>
  }>(),
  { status: '', labels: undefined },
)

const code = computed(() => (props.status ?? '').toUpperCase())

const label = computed(() => {
  if (!code.value) return '—'
  return props.labels?.[code.value] ?? STATUS_LABELS[code.value] ?? code.value
})

const tone = computed<StatusTone>(() => {
  switch (code.value) {
    case 'ACTIVE':
    case 'ENABLED':
    case 'ON':
    case 'PUBLISHED':
      return 'done'
    case 'DRAFT':
    case 'WARNING':
      return 'warning'
    case 'INACTIVE':
    case 'DISABLED':
    case 'OFF':
    case 'VOID':
    case 'ARCHIVED':
      return 'neutral'
    default:
      return code.value ? 'idle' : 'neutral'
  }
})
</script>

<template>
  <AppTag :tone="tone" size="sm" dot>{{ label }}</AppTag>
</template>
