<script setup lang="ts">
/**
 * 预警列表：Agent 只负责「发现 + 说清证据」，处置动作由人确认。
 *
 * 三个动作语义不同：
 * - 确认（ACK）：我看到了，正在处理 —— 从「待处理」里挪走，但保留在列表；
 * - 关闭（CLOSED）：问题已解决；
 * - 忽略（IGNORED）：这条判断不成立，同类问题当天不再提示（服务端按
 *   `finding_key` 去重，不会重复打扰）。
 */
import { ref } from 'vue'

import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import type { AgentFinding } from '@/services/agentApi'

defineProps<{ items: AgentFinding[]; loading?: boolean }>()
const emit = defineEmits<{
  handle: [finding: AgentFinding, status: 'ACK' | 'CLOSED' | 'IGNORED']
  focus: [finding: AgentFinding]
}>()

const busyId = ref<number | null>(null)

const LEVEL_LABEL: Record<string, string> = { HIGH: '高', MEDIUM: '中', LOW: '低' }
const CATEGORY_LABEL: Record<string, string> = {
  OVERDUE: '逾期',
  SHORTAGE: '缺料',
  DEFECT: '不良',
  CAPACITY: '产能',
  ANDON: '异常',
  QUALITY: '质量',
  OTHER: '其他',
}

function levelClass(level: string): string {
  if (level === 'HIGH') return 'ag-chip ag-chip--danger'
  if (level === 'MEDIUM') return 'ag-chip ag-chip--warn'
  return 'ag-chip'
}

function metricText(metrics: Record<string, unknown> | null): string {
  if (!metrics) return ''
  const parts: string[] = []
  for (const [key, value] of Object.entries(metrics)) {
    if (value === null || value === undefined || value === '') continue
    parts.push(`${key}=${String(value)}`)
    if (parts.length >= 4) break
  }
  return parts.join(' · ')
}

function act(
  finding: AgentFinding,
  status: 'ACK' | 'CLOSED' | 'IGNORED',
): void {
  busyId.value = finding.id
  emit('handle', finding, status)
  window.setTimeout(() => {
    if (busyId.value === finding.id) busyId.value = null
  }, 4000)
}
</script>

<template>
  <div class="ag-list">
    <div v-if="loading" class="ag-empty">加载中…</div>
    <div v-else-if="!items.length" class="ag-empty">暂无待处理预警</div>
    <div v-for="item in items" :key="item.id" class="ag-item">
      <div class="ag-item__head">
        <span :class="levelClass(item.level)">{{ LEVEL_LABEL[item.level] || item.level }}</span>
        <span class="ag-chip">{{ CATEGORY_LABEL[item.category] || item.category }}</span>
        <span style="font-weight: 600">{{ item.title }}</span>
      </div>
      <div v-if="item.detail" class="ag-item__sub">{{ item.detail }}</div>
      <div class="ag-item__foot">
        <span v-if="item.entityNo" class="ag-mono" style="cursor: pointer" @click="emit('focus', item)">
          {{ item.entityNo }}
        </span>
        <span v-if="metricText(item.metrics)" class="ag-mono">
          {{ metricText(item.metrics) }}
        </span>
        <span class="ag-chip">{{ item.briefDate }}</span>
      </div>
      <div class="ag-row" style="margin-top: 4px">
        <CfgButton
          size="sm"
          :loading="busyId === item.id"
          icon="check"
          @click="act(item, 'ACK')"
        >
          确认
        </CfgButton>
        <CfgButton size="sm" icon="close" @click="act(item, 'IGNORED')">忽略</CfgButton>
        <CfgButton size="sm" variant="secondary" @click="act(item, 'CLOSED')">
          已解决
        </CfgButton>
      </div>
    </div>
  </div>
</template>
