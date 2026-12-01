<script setup lang="ts">
import { computed } from 'vue'
import AppTag from '@/components/ui/AppTag.vue'
import type { StatusTone } from '@/types/ui'

const props = defineProps<{
  status: string
  tone?: StatusTone
}>()

const resolvedTone = computed<StatusTone>(() => {
  if (props.tone) return props.tone
  if (['执行中', '进行中', '处理中'].includes(props.status)) return 'running'
  if (['已完成', '已结束', '成功', '已审批'].includes(props.status)) return 'done'
  if (['延期', '已取消', '已驳回', '异常'].includes(props.status)) return 'delay'
  if (['待处理', '未审批', '加急'].includes(props.status)) return 'warning'
  return 'idle'
})
</script>

<template>
  <AppTag :tone="resolvedTone" dot>{{ status }}</AppTag>
</template>
