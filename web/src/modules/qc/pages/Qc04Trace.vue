<script setup lang="ts">
/**
 * QC-04 批次追溯
 *
 * 数据源：`GET /quality/trace?code=&direction=&nodeTypes=`。
 * 以批次号/单号为中心，向上追溯物料与检验，向下追溯入库与出货，
 * 结果按日期分组渲染为时间轴；支持节点类型过滤与打印（导出 PDF 走浏览器打印）。
 */
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppTabs from '@/components/ui/AppTabs.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { formatQty, qualityApi } from '@/services/qualityApi'
import { TRACE_NODE_TYPES, traceStatusLabel } from '@/services/qualityTypes'
import type { TraceNode, TraceTimeline } from '@/services/qualityTypes'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import type { TabItem } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'

const route = useRoute()
const router = useRouter()

const directionItems: TabItem[] = [
  { key: 'BACKWARD', label: '向上追溯 · 这批从哪来' },
  { key: 'FORWARD', label: '向下追溯 · 这批去了哪' },
]

const direction = ref<'BACKWARD' | 'FORWARD'>(
  String(route.query.type ?? '').toUpperCase() === 'FORWARD' ? 'FORWARD' : 'BACKWARD',
)
const code = ref(String(route.query.code ?? 'B2405-001'))
const activeTypes = ref<string[]>(TRACE_NODE_TYPES.map((item) => item.type))

const timeline = ref<TraceTimeline | null>(null)
const loading = ref(false)
const errorMsg = ref('')
const searched = ref(false)

const colorMap = computed(() => {
  const map: Record<string, string> = {}
  TRACE_NODE_TYPES.forEach((item) => {
    map[item.type] = item.color
  })
  ;(timeline.value?.catalog ?? []).forEach((item) => {
    map[item.type] = item.color
  })
  return map
})

const labelMap = computed(() => {
  const map: Record<string, string> = {}
  TRACE_NODE_TYPES.forEach((item) => {
    map[item.type] = item.label
  })
  ;(timeline.value?.catalog ?? []).forEach((item) => {
    map[item.type] = item.label
  })
  return map
})

const groups = computed(() => timeline.value?.groups ?? [])

async function search(): Promise<void> {
  const target = code.value.trim()
  if (!target) {
    errorMsg.value = '请输入批次号、工单号或单据号'
    return
  }
  loading.value = true
  errorMsg.value = ''
  try {
    timeline.value = await qualityApi.trace(target, {
      direction: direction.value,
      nodeTypes: activeTypes.value.length === TRACE_NODE_TYPES.length ? undefined : activeTypes.value,
    })
    searched.value = true
    router.replace({
      query: {
        type: direction.value.toLowerCase(),
        code: target,
      },
    })
  } catch (error) {
    errorMsg.value = errorMessage(error)
    timeline.value = null
  } finally {
    loading.value = false
  }
}

function toggleType(type: string): void {
  if (activeTypes.value.includes(type)) {
    if (activeTypes.value.length === 1) return
    activeTypes.value = activeTypes.value.filter((item) => item !== type)
  } else {
    activeTypes.value = [...activeTypes.value, type]
  }
  search()
}

function selectAllTypes(): void {
  activeTypes.value = TRACE_NODE_TYPES.map((item) => item.type)
  search()
}

function switchDirection(key: string): void {
  direction.value = key === 'FORWARD' ? 'FORWARD' : 'BACKWARD'
  search()
}

function useSample(sample: string): void {
  code.value = sample
  search()
}

function nodeColor(node: TraceNode): string {
  return colorMap.value[node.type] ?? 'var(--brand-500)'
}

function nodeLabel(node: TraceNode): string {
  return node.typeLabel ?? labelMap.value[node.type] ?? node.type
}

/** 状态标签：优先使用后端中文名，与节点标题重复时不再展示 */
function statusText(node: TraceNode): string {
  const text = node.statusLabel ?? traceStatusLabel(node.status)
  if (!text || text === node.title || text === nodeLabel(node)) return ''
  return text
}

function printPage(): void {
  window.print()
}

function formatTime(value?: string | null): string {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 16)
}

search()
</script>

<template>
  <CfgLayout page-id="QC-04" :loading="loading" :error="errorMsg || undefined" @retry="search">
    <template #head>
      <QcKpi label="追溯节点" :value="timeline?.total ?? 0" tone="brand" />
      <QcKpi label="合格数" :value="formatQty(timeline?.summary.goodQty ?? 0)" />
      <QcKpi
        label="不良数"
        :value="formatQty(timeline?.summary.defectQty ?? 0)"
        :tone="(timeline?.summary.defectQty ?? 0) > 0 ? 'danger' : 'default'"
      />
      <span class="cfg-muted">输入批次号查询完整链路：到货 → 领料 → 报工 → 检验 → 返工 → 入库 → 出货。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="file" @click="printPage">导出 PDF / 打印</CfgButton>
      <CfgButton variant="primary" icon="refresh" :loading="loading" @click="search">重新追溯</CfgButton>
    </template>

    <div class="cfg-stack">
      <!-- 查询条件 -->
      <div class="cfg-panel">
        <div class="cfg-panel__body">
          <div class="qc-trace-bar">
            <div class="qc-trace-search">
              <CfgField label="批次号 / 工单号 / 单据号">
                <input
                  v-model="code"
                  class="cfg-input"
                  type="search"
                  placeholder="如 B2405-001"
                  @keyup.enter="search"
                />
              </CfgField>
            </div>
            <CfgButton variant="primary" icon="hash" :loading="loading" @click="search">追溯</CfgButton>
            <div class="cfg-inline" style="gap: var(--sp-1)">
              <span class="cfg-muted">示例：</span>
              <CfgButton variant="ghost" size="sm" @click="useSample('B2405-001')">B2405-001</CfgButton>
            </div>
          </div>

          <AppTabs
            :model-value="direction"
            :items="directionItems"
            variant="pill"
            aria-label="追溯方向"
            @update:model-value="switchDirection"
          />

          <div class="qc-node-types">
            <button
              v-for="item in TRACE_NODE_TYPES"
              :key="item.type"
              type="button"
              class="qc-node-chip"
              :class="{ 'is-off': !activeTypes.includes(item.type) }"
              @click="toggleType(item.type)"
            >
              <span class="qc-node-chip__dot" :style="{ background: item.color }" />
              {{ item.label }}
            </button>
            <CfgButton variant="ghost" size="sm" icon="reset" @click="selectAllTypes">全选</CfgButton>
          </div>
        </div>
      </div>

      <!-- 降级提示 -->
      <div v-if="timeline?.degraded" class="cfg-alert">
        <span class="cfg-alert__text">
          部分链路信息降级展示：{{ timeline.degradedReason ?? '部分单据缺少批次关联，仅能展示可追溯节点' }}
        </span>
      </div>

      <!-- 汇总条 -->
      <div v-if="timeline" class="qc-summary">
        <div class="qc-summary__item">
          <span class="cfg-muted">批次号</span>
          <strong class="cfg-mono">{{ timeline.summary.batchNo || timeline.code }}</strong>
        </div>
        <div class="qc-summary__item">
          <span class="cfg-muted">产品</span>
          <strong>{{ timeline.summary.productName ?? '—' }}</strong>
        </div>
        <div class="qc-summary__item">
          <span class="cfg-muted">合格数</span>
          <strong class="cfg-mono">{{ formatQty(timeline.summary.goodQty) }}</strong>
        </div>
        <div class="qc-summary__item">
          <span class="cfg-muted">不良数</span>
          <strong class="cfg-mono">{{ formatQty(timeline.summary.defectQty) }}</strong>
        </div>
        <div class="qc-summary__item">
          <span class="cfg-muted">节点数</span>
          <strong class="cfg-mono">{{ timeline.summary.nodeCount }}</strong>
        </div>
        <div class="cfg-inline" style="gap: var(--sp-1)">
          <AppTag :tone="timeline.summary.hasInspection ? 'done' : 'neutral'" size="sm">
            {{ timeline.summary.hasInspection ? '已检验' : '未检验' }}
          </AppTag>
          <AppTag :tone="timeline.summary.hasRework ? 'warning' : 'neutral'" size="sm">
            {{ timeline.summary.hasRework ? '含返工' : '无返工' }}
          </AppTag>
          <AppTag :tone="timeline.summary.hasShipment ? 'running' : 'neutral'" size="sm">
            {{ timeline.summary.hasShipment ? '已出货' : '未出货' }}
          </AppTag>
        </div>
      </div>

      <!-- 时间轴 -->
      <div v-if="groups.length" class="cfg-panel">
        <div class="cfg-panel__head">
          追溯链路
          <span class="cfg-muted">{{ direction === 'BACKWARD' ? '由近及远（上游）' : '由远及近（下游）' }}</span>
        </div>
        <div class="cfg-panel__body">
          <div v-for="group in groups" :key="group.date" class="qc-timeline">
            <div class="qc-timeline__date">{{ group.date }}</div>
            <div v-for="node in group.nodes" :key="`${node.type}-${node.id}`" class="qc-tl-item">
              <div class="qc-tl-item__rail">
                <span class="qc-tl-item__dot" :style="{ background: nodeColor(node) }" />
              </div>
              <div class="qc-tl-item__card">
                <div class="qc-tl-item__head">
                  <span class="qc-tl-item__title">{{ node.title }}</span>
                  <span class="qc-tl-item__code cfg-mono">{{ node.code ?? '—' }}</span>
                  <AppTag size="sm" tone="neutral">{{ nodeLabel(node) }}</AppTag>
                  <AppTag v-if="statusText(node)" size="sm" tone="neutral">{{ statusText(node) }}</AppTag>
                  <span class="qc-tl-item__qty cfg-mono">
                    <template v-if="node.qty !== null && node.qty !== undefined">{{ formatQty(node.qty) }}</template>
                  </span>
                </div>
                <div class="qc-tl-item__meta">
                  <span>{{ formatTime(node.time) }}</span>
                  <span v-if="node.subtitle">{{ node.subtitle }}</span>
                </div>
              </div>
            </div>
          </div>
          <div class="qc-timeline__gap">以上共 {{ timeline?.total ?? 0 }} 个追溯节点</div>
        </div>
      </div>

      <!-- 空态 -->
      <div v-else-if="searched && !loading" class="cfg-panel">
        <div class="cfg-panel__body">
          <div class="qc-empty">
            <strong style="color: var(--text-1); font-size: var(--fs-14)">未找到该批次的追溯数据</strong>
            <span>
              请确认批次号是否正确；若该批次未建立批次关联，可尝试用工单号或单据号查询，或换用其他节点类型组合。
            </span>
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">追溯说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>向上追溯</span><span class="cfg-muted">查该批次的物料来源与检验记录</span></div>
          <div class="cfg-row"><span>向下追溯</span><span class="cfg-muted">查该批次流向哪些工单与客户</span></div>
          <div class="cfg-row"><span>节点过滤</span><span class="cfg-muted">点击上方标签可只看某些环节</span></div>
          <div class="cfg-row"><span>导出</span><span class="cfg-muted">浏览器打印可直接存为 PDF</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">相关页面</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>检验记录</span><RouterLink class="cfg-link" to="/qc/QC-03">QC-03</RouterLink></div>
          <div class="cfg-row"><span>返工单</span><RouterLink class="cfg-link" to="/qc/QC-02">QC-02</RouterLink></div>
          <div class="cfg-row"><span>库存批次</span><RouterLink class="cfg-link" to="/rs/RS-04">库存报表</RouterLink></div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
