<script setup lang="ts">
/**
 * 建议列表：Agent 生成的「待人工确认」决策。
 *
 * 采纳（decide）只是把建议标记为已采纳，不动业务数据；
 * 「采纳并下发」（apply）才会真的写工单任务，需要 `agent:dispatch` 权限，
 * 且服务端按建议 id 做了幂等 —— 重复点击不会重复派工。
 */
import { ref } from 'vue'

import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import type { AgentSuggestion } from '@/services/agentApi'

withDefaults(
  defineProps<{
    items: AgentSuggestion[]
    loading?: boolean
    canApply?: boolean
  }>(),
  { loading: false, canApply: true },
)

const emit = defineEmits<{
  decide: [item: AgentSuggestion, accept: boolean]
  apply: [item: AgentSuggestion]
}>()

const busyId = ref<number | null>(null)

const KIND_LABEL: Record<string, string> = {
  DISPATCH: '派工方案',
  RCA: '根因假设',
  EXCEPTION: '异常处置',
  BRIEF: '晨会重点',
}

function kindClass(kind: string): string {
  return kind === 'DISPATCH' ? 'ag-chip ag-chip--brand' : 'ag-chip'
}

function confidenceText(value: number | null): string {
  if (value === null || value === undefined) return ''
  return `置信度 ${(value * 100).toFixed(0)}%`
}

function itemCount(item: AgentSuggestion): number {
  const items = (item.payload as { items?: unknown } | null)?.items
  return Array.isArray(items) ? items.length : 0
}

function act(item: AgentSuggestion, accept: boolean): void {
  busyId.value = item.id
  emit('decide', item, accept)
  window.setTimeout(() => {
    if (busyId.value === item.id) busyId.value = null
  }, 4000)
}

function apply(item: AgentSuggestion): void {
  busyId.value = item.id
  emit('apply', item)
  window.setTimeout(() => {
    if (busyId.value === item.id) busyId.value = null
  }, 6000)
}
</script>

<template>
  <div class="ag-list">
    <div v-if="loading" class="ag-empty">加载中…</div>
    <div v-else-if="!items.length" class="ag-empty">没有待决策的建议</div>
    <div v-for="item in items" :key="item.id" class="ag-item">
      <div class="ag-item__head">
        <span :class="kindClass(item.kind)">{{ KIND_LABEL[item.kind] || item.kind }}</span>
        <span style="font-weight: 600">{{ item.title }}</span>
      </div>
      <div v-if="item.summary" class="ag-item__sub">{{ item.summary }}</div>
      <div class="ag-item__foot">
        <span v-if="item.refNo" class="ag-mono">{{ item.refNo }}</span>
        <span v-if="itemCount(item)">{{ itemCount(item) }} 条明细</span>
        <span v-if="confidenceText(item.confidence)">{{ confidenceText(item.confidence) }}</span>
        <span class="ag-chip">{{ item.createdAt }}</span>
      </div>
      <div class="ag-row" style="margin-top: 4px">
        <CfgButton
          v-if="item.kind === 'DISPATCH' && canApply"
          size="sm"
          icon="check"
          :loading="busyId === item.id"
          @click="apply(item)"
        >
          采纳并下发
        </CfgButton>
        <CfgButton size="sm" :loading="busyId === item.id" @click="act(item, true)">
          采纳
        </CfgButton>
        <CfgButton size="sm" icon="close" @click="act(item, false)">驳回</CfgButton>
      </div>
    </div>
  </div>
</template>
