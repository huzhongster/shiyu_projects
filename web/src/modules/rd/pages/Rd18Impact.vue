<script setup lang="ts">
/**
 * RD-18 影响分析（RD-018）
 *
 * 左侧选变更单 → 右侧四类影响对象（在制工单 / 在途采购 / 库存旧料 / 待发订单）。
 *
 * 交互要点：
 * - 「重新分析」会重算并落库快照，已标记「已处理」的条目按 (对象类型, 对象ID)
 *   原样保留处理标记与备注，不会因为重算丢失跟进状态；
 * - 每条影响可单独标记已处理（通知采购改单、通知车间停线等），
 *   处理进度即 `summary.handled / summary.total`。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { formatDateTime, formatQty } from '@/services/qualityApi'
import type { Tone } from '@/services/qualityTypes'
import { rdApi, toNumber } from '@/services/rdApi'
import type { EcnDoc, EcnImpact, EcnMeta, ImpactResult } from '@/services/rdApi'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../rd.css'

const store = useAppStore()

const STATUS_DICT: Record<string, string> = {
  DRAFT: '草稿',
  PENDING: '审批中',
  APPROVED: '已批准',
  REJECTED: '已驳回',
  EXECUTED: '已执行',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
}
const IMPACT_TYPE_DICT: Record<string, string> = {
  WORK_ORDER: '在制工单',
  PURCHASE: '在途采购',
  STOCK: '库存旧料',
  SHIPMENT: '待发订单',
}
const IMPACT_TYPE_TONES: Record<string, Tone> = {
  WORK_ORDER: 'running',
  PURCHASE: 'warning',
  STOCK: 'delay',
  SHIPMENT: 'idle',
}
const STAGE_DICT: Record<string, string> = {
  NOT_ISSUED: '未领料',
  ISSUED: '已领料/已下单',
  REMAINING: '库存剩余',
}
/** 影响对象自身的单据状态（工单 / 采购 / 库存 / 发货混用，这里合并成一张表）。 */
const OBJECT_STATUS_DICT: Record<string, string> = {
  DRAFT: '草稿',
  PLANNED: '已计划',
  DISPATCHED: '已派工',
  RUNNING: '生产中',
  PAUSED: '已暂停',
  FINISHED: '已完工',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
  ON_HAND: '在库',
  ORDERED: '已下单',
  PARTIAL: '部分到货',
  RECEIVED: '已入库',
  PENDING: '待处理',
  SHIPPED: '已发货',
  APPROVED: '已审核',
}

/* ------------------------------------------------------------------ 变更单选择 */
const docsLoading = ref(false)
const docsError = ref('')
const docList = ref<EcnDoc[]>([])
const pickedId = ref<number | null>(null)
const picker = reactive({ keyword: '' })

const picked = computed<EcnDoc | null>(() => docList.value.find((item) => item.id === pickedId.value) ?? null)

async function loadDocs(): Promise<void> {
  docsLoading.value = true
  docsError.value = ''
  try {
    const data = await rdApi.list({ page: 1, pageSize: 200, keyword: picker.keyword || undefined })
    docList.value = data.list.filter((item) => item.status !== 'CANCELLED')
    if (!pickedId.value && docList.value.length) pickedId.value = docList.value[0]?.id ?? null
    if (pickedId.value && !docList.value.some((item) => item.id === pickedId.value)) {
      pickedId.value = docList.value[0]?.id ?? null
    }
  } catch (error) {
    docsError.value = errorMessage(error)
  } finally {
    docsLoading.value = false
  }
}

function pick(doc: EcnDoc): void {
  pickedId.value = doc.id
  void loadImpacts()
}

/* ------------------------------------------------------------------ 影响分析 */
const impactLoading = ref(false)
const impactError = ref('')
const impact = ref<ImpactResult | null>(null)

const EMPTY_SUMMARY = { total: 0, byType: [], amount: 0, qty: 0, handled: 0, pending: 0, hasHighRisk: false }

const summary = computed(() => impact.value?.summary ?? EMPTY_SUMMARY)
const impactRows = computed<EcnImpact[]>(() => impact.value?.items ?? [])

async function loadImpacts(): Promise<void> {
  if (!pickedId.value) {
    impact.value = null
    return
  }
  impactLoading.value = true
  impactError.value = ''
  try {
    impact.value = await rdApi.impacts(pickedId.value)
  } catch (error) {
    impactError.value = errorMessage(error)
    impact.value = null
  } finally {
    impactLoading.value = false
  }
}

async function runAnalyze(): Promise<void> {
  if (!pickedId.value) return
  impactLoading.value = true
  impactError.value = ''
  try {
    impact.value = await rdApi.analyze(pickedId.value)
    store.notify(`影响分析完成，共识别 ${impact.value.count} 个受影响对象`, 'success')
  } catch (error) {
    impactError.value = errorMessage(error)
    store.notify(impactError.value, 'error')
  } finally {
    impactLoading.value = false
  }
}

function typeCount(code: string): number {
  return summary.value.byType.find((item) => item.code === code)?.count ?? 0
}

/* ------------------------------------------------------------------ 处理标记 */
const handleOpen = ref(false)
const handleBusy = ref(false)
const handleError = ref('')
const handleTarget = ref<EcnImpact | null>(null)
const handleNote = ref('')

function openHandle(row: EcnImpact): void {
  handleTarget.value = row
  handleNote.value = row.note ?? ''
  handleError.value = ''
  handleOpen.value = true
}

async function confirmHandle(): Promise<void> {
  const row = handleTarget.value
  if (!row) return
  handleBusy.value = true
  handleError.value = ''
  try {
    await rdApi.handleImpact(row.id, { note: handleNote.value.trim() || undefined })
    store.notify('已标记为已处理', 'success')
    handleOpen.value = false
    await loadImpacts()
  } catch (error) {
    handleError.value = errorMessage(error)
  } finally {
    handleBusy.value = false
  }
}

/* ------------------------------------------------------------------ 明细表 */
const columns: TableColumn[] = [
  { key: 'objectType', title: '影响类型', width: 116 },
  { key: 'objectNo', title: '单据 / 对象', minWidth: 150 },
  { key: 'productName', title: '产品 / 物料', minWidth: 140 },
  { key: 'qty', title: '影响数量', width: 104, align: 'right', type: 'number' },
  { key: 'amount', title: '影响金额', width: 112, align: 'right', type: 'number' },
  { key: 'stage', title: '阶段', width: 116 },
  { key: 'status', title: '单据状态', width: 104 },
  { key: 'handled', title: '跟进', width: 96 },
  { key: 'note', title: '处理备注', minWidth: 140 },
  { key: 'ops', title: '操作', width: 116, fixed: 'right' },
]

function exportCsv(): void {
  downloadCsv(
    `变更影响-${picked.value?.ecnNo ?? 'all'}`,
    ['影响类型', '对象', '产品', '影响数量', '影响金额', '阶段', '单据状态', '已处理', '处理备注'],
    ['objectTypeLabel', 'objectNo', 'productName', 'qty', 'amount', 'stageLabel', 'status', 'handledFlag', 'note'],
    impactRows.value as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 字典 */
const meta = ref<EcnMeta | null>(null)

function impactTypeDict(): Record<string, string> {
  return meta.value?.impactType ?? IMPACT_TYPE_DICT
}

function stageDict(): Record<string, string> {
  return meta.value?.impactStage ?? STAGE_DICT
}

function statusDict(): Record<string, string> {
  return meta.value?.status ?? STATUS_DICT
}

onMounted(async () => {
  await loadDocs()
  await loadImpacts()
  try {
    meta.value = await rdApi.meta()
  } catch {
    meta.value = null
  }
})
</script>

<template>
  <CfgLayout
    page-id="RD-18"
    :loading="impactLoading && !impact && !docsLoading"
    :error="docsError || impactError"
    @retry="loadDocs(); loadImpacts()"
  >
    <template #head>
      <div class="rd-kpis">
        <QcKpi label="影响对象" :value="summary.total" />
        <QcKpi label="影响金额" :value="toNumber(summary.amount).toFixed(2)" unit="元" tone="brand" />
        <QcKpi label="影响数量" :value="formatQty(summary.qty)" />
        <QcKpi label="已处理" :value="summary.handled" tone="brand" />
        <QcKpi label="待处理" :value="summary.pending" tone="warn" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="loadDocs(); loadImpacts()">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" :disabled="!impactRows.length" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="layers" :disabled="!pickedId" @click="runAnalyze">重新分析</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">选择变更单</div>
        <div class="cfg-panel__body">
          <CfgField label="关键字" hint="单号 / 标题 / 产品">
            <input
              v-model="picker.keyword"
              class="cfg-input"
              type="search"
              placeholder="输入后回车"
              @keyup.enter="loadDocs"
            />
          </CfgField>
          <div v-if="docsLoading" class="cfg-muted">加载中…</div>
          <div v-else-if="!docList.length" class="cfg-muted">没有可分析的变更单</div>
          <div v-else class="rd-pick">
            <button
              v-for="doc in docList"
              :key="doc.id"
              type="button"
              class="rd-pick__item"
              :class="{ 'is-active': doc.id === pickedId }"
              @click="pick(doc)"
            >
              <span class="rd-pick__no">{{ doc.ecnNo }}</span>
              <span class="rd-pick__title">{{ doc.title }}</span>
              <span class="rd-pick__meta">
                {{ doc.changeTypeLabel }} · {{ statusDict()[doc.status] ?? doc.status }}
                · {{ doc.productName ?? '未指定产品' }}
              </span>
            </button>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        影响对象
        <span class="cfg-muted">
          {{ picked ? `${picked.ecnNo} · ${picked.title}` : '请选择左侧变更单' }}
        </span>
      </div>
      <div class="cfg-panel__body">
        <div class="rd-tags">
          <span
            v-for="item in summary.byType"
            :key="item.code"
            class="rd-tag"
            :class="item.count ? 'is-on' : ''"
          >
            {{ item.label }}<strong>{{ item.count }}</strong>
          </span>
        </div>
        <div v-if="summary.hasHighRisk" class="rd-hint" style="margin-top: 8px">
          存在在途采购或库存旧料，执行前请先处理这两类影响，避免旧料积压。
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        影响明细
        <span class="cfg-muted">共 {{ impactRows.length }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="impactRows"
          :columns="columns"
          row-key="id"
          :loading="impactLoading"
          empty="还没有影响分析结果，点右上角「重新分析」"
          testid="rd-ecn-impacts"
        >
          <template #cell-objectType="{ row }">
            <QcStatusTag :code="String(row.objectType)" :dict="impactTypeDict()" :tones="IMPACT_TYPE_TONES" />
          </template>
          <template #cell-objectNo="{ row }">
            <span class="cfg-mono">{{ row.objectNo ?? `#${row.objectId ?? '—'}` }}</span>
          </template>
          <template #cell-productName="{ row }">
            <span :class="row.productName ? '' : 'cfg-muted'">{{ row.productName ?? '—' }}</span>
          </template>
          <template #cell-qty="{ row }"><span class="cfg-mono">{{ formatQty(row.qty) }}</span></template>
          <template #cell-amount="{ row }">
            <span class="cfg-mono" :class="toNumber(row.amount) > 0 ? 'cfg-danger' : 'cfg-muted'">
              {{ toNumber(row.amount).toFixed(2) }}
            </span>
          </template>
          <template #cell-stage="{ row }">
            <span class="cfg-muted">{{ row.stageLabel ?? stageDict()[row.stage ?? ''] ?? row.stage ?? '—' }}</span>
          </template>
          <template #cell-status="{ row }">
            <span class="cfg-muted">{{ OBJECT_STATUS_DICT[String(row.status ?? '')] ?? row.status ?? '—' }}</span>
          </template>
          <template #cell-handled="{ row }">
            <QcStatusTag
              :code="row.handledFlag ? 'DONE' : 'PENDING'"
              :dict="{ DONE: '已处理', PENDING: '待处理' }"
              :tones="{ DONE: 'done', PENDING: 'warning' }"
              dot
            />
          </template>
          <template #cell-note="{ row }">
            <span :class="row.note ? '' : 'cfg-muted'">{{ row.note ?? '—' }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction
                v-if="!row.handledFlag"
                tone="brand"
                icon="check"
                @click.stop="openHandle(row)"
              >
                标记已处理
              </CfgAction>
              <span v-else class="cfg-muted">
                {{ row.handledAt ? formatDateTime(row.handledAt) : '已处理' }}
              </span>
            </div>
          </template>
        </AppTable>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">四类影响对象</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>在制工单</span><span class="cfg-mono">{{ typeCount('WORK_ORDER') }}</span></div>
          <div class="cfg-row"><span>在途采购</span><span class="cfg-mono">{{ typeCount('PURCHASE') }}</span></div>
          <div class="cfg-row"><span>库存旧料</span><span class="cfg-mono">{{ typeCount('STOCK') }}</span></div>
          <div class="cfg-row"><span>待发订单</span><span class="cfg-mono">{{ typeCount('SHIPMENT') }}</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">判定口径</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">
            在制工单：同产品且未完工的工单，按是否已领料区分阶段；<br />
            在途采购：旧料未收完的采购行；<br />
            库存旧料：旧料现有库存 × 移动平均成本；<br />
            待发订单：同产品的待发销售订单行。
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">重算规则</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">
            重新分析会覆盖快照，但按「对象类型 + 对象ID」保留已处理标记与备注；
            已取消 / 已关闭的变更单不可再分析。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="handleOpen"
    :title="`标记已处理 · ${handleTarget?.objectNo ?? ''}`"
    :width="480"
    :loading="handleBusy"
    confirm-text="确认已处理"
    @close="handleOpen = false"
    @confirm="confirmHandle"
  >
    <div class="cfg-stack">
      <div v-if="handleError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ handleError }}</span>
      </div>
      <CfgField label="影响对象">
        <span class="cfg-mono">{{ handleTarget?.objectTypeLabel ?? handleTarget?.objectType }} · {{ handleTarget?.objectNo ?? '—' }}</span>
      </CfgField>
      <CfgField label="处理说明" hint="如：已通知采购改单 / 车间已切换批次">
        <textarea v-model="handleNote" class="cfg-input" rows="3" placeholder="记录跟进动作，便于执行后核对" />
      </CfgField>
    </div>
  </AppModal>
</template>
