<script setup lang="ts">
/** 运行历史：一条 = 一次点击/巡检，点开看当时说了什么。 */
import type { AgentRun } from '@/services/agentApi'

defineProps<{ runs: AgentRun[]; activeId?: number | null }>()
const emit = defineEmits<{ select: [run: AgentRun] }>()

const STATUS_LABEL: Record<string, string> = {
  RUNNING: '进行中',
  SUCCESS: '成功',
  FAILED: '失败',
  CANCELLED: '已取消',
  WAITING: '待确认',
  DEGRADED: '降级',
}

function statusClass(status: string): string {
  if (status === 'SUCCESS') return 'ag-chip ag-chip--brand'
  if (status === 'FAILED' || status === 'CANCELLED') return 'ag-chip ag-chip--danger'
  if (status === 'WAITING' || status === 'DEGRADED') return 'ag-chip ag-chip--warn'
  return 'ag-chip'
}

function triggerLabel(trigger: string): string {
  if (trigger === 'PATROL') return '定时巡检'
  if (trigger === 'API') return '接口'
  if (trigger === 'SCHEDULE') return '排程'
  return '手动'
}

function summaryOf(run: AgentRun): string {
  const text = run.summary || run.errorMessage || '（无摘要）'
  return text.length > 80 ? `${text.slice(0, 80)}…` : text
}
</script>

<template>
  <div class="ag-list">
    <div v-if="!runs.length" class="ag-empty">暂无运行记录</div>
    <div
      v-for="run in runs"
      :key="run.id"
      class="ag-item ag-item--click"
      :style="run.id === activeId ? { background: 'var(--brand-50)' } : undefined"
      @click="emit('select', run)"
    >
      <div class="ag-item__head">
        <span :class="statusClass(run.status)">{{ STATUS_LABEL[run.status] || run.status }}</span>
        <span class="ag-mono">{{ run.createdAt }}</span>
      </div>
      <div class="ag-item__sub">{{ summaryOf(run) }}</div>
      <div class="ag-item__foot">
        <span>{{ triggerLabel(run.trigger) }}</span>
        <span>{{ run.steps }} 步</span>
        <span>{{ run.tokenIn + run.tokenOut }} tok</span>
        <span>{{ Math.round(run.elapsedMs / 100) / 10 }}s</span>
        <span v-if="run.operatorName">{{ run.operatorName }}</span>
      </div>
    </div>
  </div>
</template>
