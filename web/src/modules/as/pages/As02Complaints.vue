<script setup lang="ts">
/**
 * AS-02 客诉台账与处置：列表筛选 + 单据抽屉里的全流程动作。
 *
 * 所有可执行动作都取自后端 `allowedEvents`（按当前状态推导），页面不再自己维护
 * 状态机，避免「按钮能点但一定报 40013」。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import {
  afterSalesApi,
  optionDict,
  toNumber,
  type AiSuggest,
  type AsMeta,
  type ComplaintDetail,
  type ComplaintRow,
  type ComplaintStats,
  type CostRow,
  type ImpactRow,
  type ImprovementRow,
  type KnowledgeRow,
  type TraceResult,
} from '@/services/afterSalesApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../as.css'

const store = useAppStore()

type Row = Record<string, unknown>

const EVENT_LABELS: Record<string, string> = {
  ACCEPT: '受理',
  ANALYZE: '分析定责',
  PROCESS: '开始处理',
  RESPOND: '答复客户',
  CLOSE: '关闭',
  REOPEN: '重新打开',
  CANCEL: '取消',
}

const IMPROVE_LABELS: Record<string, string> = { PENDING: '待开始', DOING: '进行中', DONE: '已完成', VERIFIED: '已验证' }

const meta = ref<AsMeta | null>(null)
const stats = ref<ComplaintStats | null>(null)
const rows = ref<ComplaintRow[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const page = reactive({ page: 1, pageSize: 20, total: 0 })

const filters = reactive({
  keyword: '',
  status: '',
  severity: '',
  category: '',
  escalated: false,
  repeatFlag: false,
})

const statusDict = computed(() => meta.value?.statusLabels ?? {})
const severityDict = computed(() => optionDict(meta.value?.severities))
const categoryDict = computed(() => optionDict(meta.value?.categories))
const sourceDict = computed(() => optionDict(meta.value?.sources))
const responsibilityDict = computed(() => optionDict(meta.value?.responsibilities))
const statusOptions = computed(() => Object.entries(statusDict.value))

const kpis = computed(() => {
  const data = stats.value
  return [
    { label: '客诉总数', value: data?.total ?? 0, tone: 'brand' as const },
    { label: '未关闭', value: data?.open ?? 0, tone: 'warn' as const },
    { label: '已升级', value: data?.escalated ?? 0, tone: 'danger' as const },
    { label: '重复问题', value: data?.repeat ?? 0, tone: 'default' as const },
    {
      label: '平均首次响应(分)',
      value: data?.avgResponseMinutes ?? '—',
      tone: 'default' as const,
    },
    { label: '满意度均分', value: data?.satisfactionAvg ?? '—', tone: 'default' as const },
  ]
})

function statusLabel(code: unknown): string {
  return statusDict.value[String(code ?? '')] ?? String(code ?? '—')
}

function fmt(value: unknown): string {
  return String(value ?? '').replace('T', ' ').slice(0, 16) || '—'
}

/* ------------------------------------------------------------------ 列表 */
async function reload(): Promise<void> {
  loading.value = true
  try {
    const [data, statData] = await Promise.all([
      afterSalesApi.complaints({
        page: page.page,
        pageSize: page.pageSize,
        keyword: filters.keyword || undefined,
        status: filters.status || undefined,
        severity: filters.severity || undefined,
        category: filters.category || undefined,
        escalated: filters.escalated ? 1 : undefined,
        repeatFlag: filters.repeatFlag ? 1 : undefined,
      }),
      afterSalesApi.stats({}),
    ])
    rows.value = data.list ?? []
    page.total = data.total ?? 0
    stats.value = statData
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  try {
    meta.value = await afterSalesApi.meta()
  } catch (err) {
    error.value = errorMessage(err)
  }
  await reload()
})

function search(): void {
  page.page = 1
  void reload()
}

async function scanEscalate(): Promise<void> {
  busy.value = true
  try {
    const data = await afterSalesApi.escalateScan({})
    const count = data.escalated?.length ?? 0
    store.notify(count ? `已升级 ${count} 条超时客诉` : '没有需要升级的超时客诉', count ? 'success' : 'info')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const columns: TableColumn[] = [
  { key: 'complaintNo', title: '客诉号', width: 150 },
  { key: 'customerName', title: '客户', minWidth: 130, emptyValue: '—' },
  { key: 'productName', title: '产品', minWidth: 130, emptyValue: '—' },
  { key: 'batchNo', title: '批次', width: 130, emptyValue: '—' },
  { key: 'severity', title: '级别', width: 80, format: (v) => severityDict.value[String(v ?? '')] ?? '—' },
  { key: 'category', title: '类别', width: 100, format: (v) => categoryDict.value[String(v ?? '')] ?? '—' },
  { key: 'status', title: '状态', width: 108, format: (v) => statusLabel(v) },
  {
    key: 'reportedAt',
    title: '登记时间',
    width: 150,
    format: (v) => fmt(v),
  },
  {
    key: 'costTotal',
    title: '质量成本',
    width: 110,
    align: 'right',
    format: (v) => toNumber(v).toFixed(2),
  },
  {
    key: 'ops',
    title: '标记',
    width: 110,
    format: (_v, row) => [row.escalated ? '升级' : '', row.repeatFlag ? '重复' : ''].filter(Boolean).join(' / ') || '—',
  },
]

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detail = ref<ComplaintDetail | null>(null)
const trace = ref<TraceResult | null>(null)
const impact = ref<ImpactRow | null>(null)
const ai = ref<AiSuggest | null>(null)
const detailBusy = ref(false)

async function openDetail(raw: Row): Promise<void> {
  const row = raw as unknown as ComplaintRow
  detailBusy.value = true
  detailOpen.value = true
  trace.value = null
  impact.value = null
  ai.value = null
  try {
    detail.value = await afterSalesApi.complaint(row.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    detailOpen.value = false
  } finally {
    detailBusy.value = false
  }
}

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  try {
    detail.value = await afterSalesApi.complaint(detail.value.id)
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

const allowedEvents = computed(() => detail.value?.allowedEvents ?? [])
const canClose = computed(() => allowedEvents.value.includes('CLOSE'))

/* --------------------------------------------------------------- 动作弹窗 */
const actOpen = ref(false)
const actEvent = ref('ACCEPT')
const actForm = reactive({
  note: '',
  handlerName: '',
  responsibility: '',
  responsibilityNote: '',
  rootCause: '',
  solution: '',
  satisfaction: '',
})

function openAct(event: string): void {
  actEvent.value = event
  Object.assign(actForm, {
    note: '',
    handlerName: detail.value?.handlerName ?? '',
    responsibility: detail.value?.responsibility ?? '',
    responsibilityNote: '',
    rootCause: detail.value?.rootCause ?? '',
    solution: detail.value?.solution ?? '',
    satisfaction: '',
  })
  actOpen.value = true
}

async function submitAct(): Promise<void> {
  const row = detail.value
  if (!row) return
  const event = actEvent.value
  if (['CANCEL', 'RESPOND', 'CLOSE'].includes(event) && !actForm.note.trim() && event === 'CANCEL') {
    store.notify('取消客诉需填写原因', 'error')
    return
  }
  busy.value = true
  const body: Record<string, unknown> = { note: actForm.note || null }
  if (event === 'ACCEPT') {
    if (actForm.handlerName) body.handlerName = actForm.handlerName
  }
  if (event === 'ANALYZE') {
    if (actForm.responsibility) body.responsibility = actForm.responsibility
    if (actForm.responsibilityNote) body.responsibilityNote = actForm.responsibilityNote
    if (actForm.rootCause) body.rootCause = actForm.rootCause
    if (actForm.solution) body.solution = actForm.solution
  }
  if (event === 'CLOSE' && actForm.satisfaction) body.satisfaction = Number(actForm.satisfaction)
  try {
    detail.value = await afterSalesApi.act(row.id, event, body)
    store.notify(`已${EVENT_LABELS[event] ?? event}`, 'success')
    actOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ------------------------------------------------------------------ 回访 */
const visitOpen = ref(false)
const visitForm = reactive({ satisfaction: '5', visitNote: '' })

function openVisit(): void {
  Object.assign(visitForm, {
    satisfaction: detail.value?.satisfaction ? String(detail.value.satisfaction) : '5',
    visitNote: '',
  })
  visitOpen.value = true
}

async function submitVisit(): Promise<void> {
  if (!detail.value) return
  busy.value = true
  try {
    detail.value = await afterSalesApi.visit(detail.value.id, {
      satisfaction: Number(visitForm.satisfaction),
      visitNote: visitForm.visitNote || null,
    })
    store.notify('回访已记录', 'success')
    visitOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ------------------------------------------------------------------ 升级 */
async function escalate(): Promise<void> {
  if (!detail.value) return
  busy.value = true
  try {
    detail.value = await afterSalesApi.escalate(detail.value.id, {})
    store.notify('已升级并通知责任人', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ------------------------------------------------------------------ 合并 */
const mergeOpen = ref(false)
const mergeTarget = ref('')

async function submitMerge(): Promise<void> {
  if (!detail.value) return
  if (!mergeTarget.value) {
    store.notify('请输入目标客诉 ID', 'error')
    return
  }
  busy.value = true
  try {
    detail.value = await afterSalesApi.merge(detail.value.id, { targetId: Number(mergeTarget.value) })
    store.notify('已合并到目标客诉', 'success')
    mergeOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* -------------------------------------------------------------- 追溯/影响 */
async function loadTrace(): Promise<void> {
  if (!detail.value) return
  try {
    trace.value = await afterSalesApi.trace(detail.value.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function loadImpact(): Promise<void> {
  if (!detail.value) return
  try {
    impact.value = await afterSalesApi.impact(detail.value.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function loadAi(): Promise<void> {
  if (!detail.value) return
  try {
    ai.value = await afterSalesApi.aiSuggest(detail.value.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/* ---------------------------------------------------------------- 改进措施 */
const improveOpen = ref(false)
const improveForm = reactive({ content: '', ownerName: '', deptName: '', dueDate: '' })

function openImprove(): void {
  Object.assign(improveForm, { content: '', ownerName: '', deptName: '', dueDate: '' })
  improveOpen.value = true
}

async function submitImprove(): Promise<void> {
  if (!detail.value) return
  if (!improveForm.content.trim()) {
    store.notify('请填写改进措施内容', 'error')
    return
  }
  busy.value = true
  try {
    await afterSalesApi.createImprovement(detail.value.id, {
      content: improveForm.content.trim(),
      ownerName: improveForm.ownerName || null,
      deptName: improveForm.deptName || null,
      dueDate: improveForm.dueDate || null,
    })
    store.notify('改进措施已新增', 'success')
    improveOpen.value = false
    await refreshDetail()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function moveImprove(row: ImprovementRow, status: string): Promise<void> {
  busy.value = true
  try {
    await afterSalesApi.updateImprovement(row.id, { status })
    await refreshDetail()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function verifyImprove(row: ImprovementRow, passed: boolean): Promise<void> {
  busy.value = true
  try {
    await afterSalesApi.verifyImprovement(row.id, { passed })
    store.notify(passed ? '验证通过' : '验证不通过，已退回进行中', passed ? 'success' : 'info')
    await refreshDetail()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function removeImprove(row: ImprovementRow): Promise<void> {
  busy.value = true
  try {
    await afterSalesApi.deleteImprovement(row.id)
    await refreshDetail()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ------------------------------------------------------------------ 费用 */
const costOpen = ref(false)
const costForm = reactive({ costType: 'REPAIR', bearer: 'COMPANY', costTarget: 'QUALITY', amount: '', note: '' })

function openCost(): void {
  Object.assign(costForm, { costType: 'REPAIR', bearer: 'COMPANY', costTarget: 'QUALITY', amount: '', note: '' })
  costOpen.value = true
}

async function submitCost(): Promise<void> {
  if (!detail.value) return
  busy.value = true
  try {
    await afterSalesApi.createCost({
      complaintId: detail.value.id,
      costType: costForm.costType,
      bearer: costForm.bearer,
      costTarget: costForm.costTarget,
      amount: toNumber(costForm.amount),
      note: costForm.note || null,
    })
    store.notify('费用已登记', 'success')
    costOpen.value = false
    await refreshDetail()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function removeCost(row: CostRow): Promise<void> {
  busy.value = true
  try {
    await afterSalesApi.deleteCost(row.id)
    await refreshDetail()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const costSummaryRows = computed(() => {
  const summary = detail.value?.costSummary
  const types = optionDict(meta.value?.costTypes)
  const bearers = optionDict(meta.value?.costBearers)
  return {
    total: toNumber(summary?.total),
    byType: Object.entries(summary?.byType ?? {}).map(([key, value]) => ({
      key,
      label: types[key] ?? key,
      value: toNumber(value),
    })),
    byBearer: Object.entries(summary?.byBearer ?? {}).map(([key, value]) => ({
      key,
      label: bearers[key] ?? key,
      value: toNumber(value),
    })),
  }
})

const actionTrail = computed(() => detail.value?.actions ?? [])
const improvements = computed(() => detail.value?.improvements ?? [])
const detailOrders = computed(() => detail.value?.orders ?? [])
const detailCosts = computed(() => detail.value?.costs ?? [])

const knowledgeHits = computed<KnowledgeRow[]>(() => ai.value?.knowledge ?? [])
</script>

<template>
  <CfgLayout page-id="AS-02" :loading="loading" :error="error" @retry="reload">
    <template #head>
      <div class="as-toolbar">
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">关键词</span>
          <input
            v-model="filters.keyword"
            class="cfg-input"
            placeholder="客诉号 / 客户 / 产品 / 批次"
            data-testid="as-complaint-keyword"
            @keyup.enter="search"
          />
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">状态</span>
          <select v-model="filters.status" class="cfg-select" data-testid="as-complaint-status" @change="search">
            <option value="">全部</option>
            <option v-for="[value, label] in statusOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">级别</span>
          <select v-model="filters.severity" class="cfg-select" @change="search">
            <option value="">全部</option>
            <option v-for="item in meta?.severities ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">类别</span>
          <select v-model="filters.category" class="cfg-select" @change="search">
            <option value="">全部</option>
            <option v-for="item in meta?.categories ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">标记</span>
          <span class="cfg-inline">
            <input v-model="filters.escalated" type="checkbox" @change="search" /> 已升级
            <input v-model="filters.repeatFlag" type="checkbox" @change="search" /> 重复
          </span>
        </label>
      </div>
    </template>
    <template #head-actions>
      <div class="cfg-ops">
        <CfgButton variant="secondary" :loading="loading" @click="reload">刷新</CfgButton>
        <CfgButton variant="soft" :loading="busy" @click="scanEscalate">SLA 扫描</CfgButton>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="as-kpis">
        <QcKpi v-for="item in kpis" :key="item.label" :label="item.label" :value="item.value" :tone="item.tone" />
      </div>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">客诉台账</span>
          <span class="cfg-muted">共 {{ page.total }} 条</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="rows"
            :columns="columns"
            row-key="id"
            :loading="loading"
            empty="暂无客诉记录"
            testid="as-complaint-table"
            @row-click="openDetail"
          />
          <div class="cfg-ops" style="padding: 8px 10px">
            <CfgButton size="sm" variant="secondary" :disabled="page.page <= 1" @click="page.page -= 1; reload()">
              上一页
            </CfgButton>
            <span class="cfg-muted">第 {{ page.page }} 页 / 共 {{ Math.max(1, Math.ceil(page.total / page.pageSize)) }} 页</span>
            <CfgButton
              size="sm"
              variant="secondary"
              :disabled="page.page * page.pageSize >= page.total"
              @click="page.page += 1; reload()"
            >
              下一页
            </CfgButton>
          </div>
        </div>
      </section>
    </div>

    <AppDrawer
      :open="detailOpen"
      :title="detail ? `${detail.complaintNo} · ${statusLabel(detail.status)}` : '客诉详情'"
      :width="880"
      @close="detailOpen = false"
    >
      <div v-if="detail" class="cfg-stack">
        <div class="cfg-ops">
          <CfgButton
            v-for="event in allowedEvents"
            :key="event"
            size="sm"
            :variant="event === 'CLOSE' ? 'primary' : 'secondary'"
            :data-testid="`as-complaint-${event}`"
            @click="openAct(event)"
          >
            {{ EVENT_LABELS[event] ?? event }}
          </CfgButton>
          <CfgButton v-if="detail.status !== 'CLOSED' && detail.status !== 'CANCELLED' && !detail.escalated" size="sm" variant="soft" @click="escalate">
            升级
          </CfgButton>
          <CfgButton v-if="!['CLOSED', 'CANCELLED'].includes(detail.status)" size="sm" variant="soft" @click="openVisit">回访</CfgButton>
          <CfgButton v-if="!['CLOSED', 'CANCELLED'].includes(detail.status)" size="sm" variant="soft" @click="mergeOpen = true">合并</CfgButton>
          <CfgButton size="sm" variant="soft" @click="loadTrace">追溯</CfgButton>
          <CfgButton size="sm" variant="soft" @click="loadImpact">影响面</CfgButton>
          <CfgButton size="sm" variant="soft" @click="loadAi">AI 归因</CfgButton>
        </div>

        <div class="as-detail-grid">
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">客户</div>
            <div class="as-detail-grid__value">{{ detail.customerName ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">联系人</div>
            <div class="as-detail-grid__value">{{ detail.contact ?? '—' }} {{ detail.contactPhone ?? '' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">产品 / 批次</div>
            <div class="as-detail-grid__value">{{ detail.productName ?? '—' }} / {{ detail.batchNo ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">来源 / 类别</div>
            <div class="as-detail-grid__value">{{ sourceDict[detail.source] ?? detail.source }} / {{ categoryDict[detail.category ?? ''] ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">责任判定</div>
            <div class="as-detail-grid__value">{{ responsibilityDict[detail.responsibility ?? ''] ?? '待分析' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">登记时间</div>
            <div class="as-detail-grid__value">{{ fmt(detail.reportedAt) }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">响应截止</div>
            <div class="as-detail-grid__value">
              <span
                class="as-sla"
                :class="{ 'is-overdue': detail.slaState?.overdue, 'is-due': !detail.slaState?.overdue && (detail.slaState?.remainingMinutes ?? 999) < 60 }"
              >
                {{ fmt(detail.slaState?.responseDueAt ?? detail.responseDueAt) }}
                <template v-if="detail.slaState?.remainingMinutes !== null && detail.slaState?.remainingMinutes !== undefined">
                  （{{ detail.slaState.overdue ? '已超时' : `剩 ${detail.slaState.remainingMinutes} 分` }}）
                </template>
              </span>
            </div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">质量成本</div>
            <div class="as-detail-grid__value">{{ toNumber(detail.costTotal).toFixed(2) }}</div>
          </div>
        </div>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">问题描述</span></header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div>{{ detail.description ?? '—' }}</div>
              <div v-if="detail.expectation" class="cfg-muted">客户诉求：{{ detail.expectation }}</div>
              <div v-if="detail.aiTags?.length" class="as-chips">
                <span v-for="tag in detail.aiTags" :key="tag" class="as-chip is-active">{{ tag }}</span>
              </div>
            </div>
          </div>
        </section>

        <section v-if="trace" class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">一键追溯 · {{ trace.code }}</span>
          </header>
          <div class="cfg-panel__body">
            <div class="as-timeline">
              <div v-for="(node, index) in trace.nodes ?? []" :key="index" class="as-timeline__row">
                <span class="as-timeline__dot" />
                <div class="as-timeline__body">
                  <span class="as-timeline__title">{{ node.title ?? node.typeLabel ?? node.nodeType }} · {{ node.code ?? '' }}</span>
                  <span class="as-timeline__meta">{{ node.statusLabel ?? '' }} {{ fmt(node.time) }}</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section v-if="impact" class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">同批次影响面 · {{ impact.batchNo }}</span>
            <span class="cfg-muted">
              受影响 {{ impact.totalQty }} · 发货单 {{ impact.shipmentCount }} · 客户 {{ impact.customerCount }}
            </span>
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div v-for="item in impact.customers" :key="String(item.customerId ?? item.customerName ?? '')" class="cfg-row">
                <span>{{ item.customerName ?? '—' }}</span>
                <span class="cfg-muted">{{ item.qty }} / {{ item.times }} 次</span>
              </div>
              <div v-for="item in impact.shipments" :key="item.id" class="cfg-row">
                <span>{{ item.shipmentNo ?? item.id }} · {{ item.customerName ?? '—' }}</span>
                <span class="cfg-muted">{{ fmt(item.shipmentDate) }} {{ item.status ?? '' }}</span>
              </div>
            </div>
          </div>
        </section>

        <section v-if="ai" class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">AI 归因建议</span>
            <span class="cfg-muted">置信度 {{ Math.round((ai.confidence ?? 0) * 100) }}%</span>
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div v-if="ai.keywords?.length" class="as-chips">
                <span v-for="word in ai.keywords" :key="word" class="as-chip">{{ word }}</span>
              </div>
              <ul>
                <li v-for="(action, index) in ai.actions ?? []" :key="index">{{ action }}</li>
              </ul>
              <div v-for="item in knowledgeHits" :key="item.id" class="as-hint">
                <div class="cfg-strong">{{ item.title }}</div>
                <div>原因：{{ item.cause ?? '—' }}</div>
                <div>措施：{{ item.solution ?? '—' }}</div>
              </div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">改进措施</span>
            <CfgButton size="sm" variant="soft" @click="openImprove">新增</CfgButton>
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div v-if="!improvements.length" class="cfg-muted">暂无改进措施</div>
              <div v-for="item in improvements" :key="item.id" class="cfg-row">
                <div>
                  <div class="cfg-strong">{{ item.content }}</div>
                  <div class="cfg-muted">
                    {{ IMPROVE_LABELS[item.status] ?? item.status }} · {{ item.ownerName ?? '未指派' }} · 截止 {{ item.dueDate ?? '—' }}
                  </div>
                </div>
                <div class="cfg-ops">
                  <CfgButton v-if="item.status === 'PENDING'" size="sm" variant="secondary" @click="moveImprove(item, 'DOING')">开始</CfgButton>
                  <CfgButton v-if="item.status === 'DOING'" size="sm" variant="secondary" @click="moveImprove(item, 'DONE')">完成</CfgButton>
                  <CfgButton v-if="item.status === 'DONE'" size="sm" variant="primary" @click="verifyImprove(item, true)">验证通过</CfgButton>
                  <CfgButton v-if="item.status === 'DONE'" size="sm" variant="soft" @click="verifyImprove(item, false)">验证不通过</CfgButton>
                  <CfgButton size="sm" variant="soft" @click="removeImprove(item)">删除</CfgButton>
                </div>
              </div>
              <div v-if="canClose && meta?.closeRequiresImprovement" class="cfg-muted">
                关闭客诉前需至少有一条已验证的改进措施。
              </div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">质量成本</span>
            <CfgButton size="sm" variant="soft" @click="openCost">登记费用</CfgButton>
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div class="cfg-kv">
                <span class="cfg-kv__label">合计</span>
                <span class="cfg-kv__value">{{ costSummaryRows.total.toFixed(2) }}</span>
              </div>
              <div class="as-chips">
                <span v-for="item in costSummaryRows.byType" :key="item.key" class="as-chip">
                  {{ item.label }} {{ item.value.toFixed(2) }}
                </span>
              </div>
              <div v-for="item in detailCosts" :key="item.id" class="cfg-row">
                <span>{{ item.costTypeLabel ?? item.costType }} · {{ item.bearerLabel ?? item.bearer }}</span>
                <span class="cfg-inline">
                  <span class="cfg-strong">{{ toNumber(item.amount).toFixed(2) }}</span>
                  <button type="button" class="cfg-link cfg-link--danger" @click="removeCost(item)">删除</button>
                </span>
              </div>
            </div>
          </div>
        </section>

        <section v-if="detailOrders.length" class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">关联售后工单</span></header>
          <div class="cfg-panel__body">
              <div v-for="item in detailOrders" :key="item.id" class="cfg-row">
              <span>{{ item.asoNo }} · {{ item.typeLabel ?? item.type }}</span>
              <span class="cfg-muted">{{ item.statusLabel ?? item.status }}</span>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">处置轨迹</span></header>
          <div class="cfg-panel__body">
            <div class="as-timeline">
              <div v-for="item in actionTrail" :key="item.id" class="as-timeline__row">
                <span class="as-timeline__dot" />
                <div class="as-timeline__body">
                  <span class="as-timeline__title">
                    {{ item.actionLabel ?? item.action }}
                    <template v-if="item.fromStatus || item.toStatus">
                      （{{ statusLabel(item.fromStatus) }} → {{ statusLabel(item.toStatus) }}）
                    </template>
                  </span>
                  <span class="as-timeline__meta">{{ fmt(item.createdAt) }} · {{ item.operatorName ?? '—' }} · {{ item.note ?? '' }}</span>
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>
    </AppDrawer>

    <AppModal
      :open="actOpen"
      :title="`${EVENT_LABELS[actEvent] ?? actEvent} · ${detail?.complaintNo ?? ''}`"
      :width="720"
      :loading="busy"
      :show-footer="true"
      @close="actOpen = false"
      @confirm="submitAct"
    >
      <div class="cfg-stack">
        <CfgField v-if="actEvent === 'ACCEPT'" label="处理人">
          <input v-model="actForm.handlerName" class="cfg-input" placeholder="留空取当前用户" />
        </CfgField>
        <template v-if="actEvent === 'ANALYZE'">
          <CfgField label="责任判定" required>
            <select v-model="actForm.responsibility" class="cfg-select">
              <option value="">请选择</option>
              <option v-for="item in meta?.responsibilities ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="根因分析">
            <textarea v-model="actForm.rootCause" class="cfg-textarea" rows="2" />
          </CfgField>
          <CfgField label="纠正措施">
            <textarea v-model="actForm.solution" class="cfg-textarea" rows="2" />
          </CfgField>
          <CfgField label="判定说明">
            <input v-model="actForm.responsibilityNote" class="cfg-input" />
          </CfgField>
        </template>
        <CfgField v-if="actEvent === 'CLOSE'" label="客户满意度" hint="1~5 分，留空不记录">
          <input v-model="actForm.satisfaction" class="cfg-input" type="number" min="1" max="5" />
        </CfgField>
        <CfgField
          label="备注"
          :required="actEvent === 'CANCEL'"
          :hint="actEvent === 'RESPOND' ? '答复内容会写入关闭说明' : ''"
        >
          <textarea v-model="actForm.note" class="cfg-textarea" rows="3" data-testid="as-act-note" />
        </CfgField>
      </div>
    </AppModal>

    <AppModal
      :open="visitOpen"
      title="客户回访"
      :width="560"
      :loading="busy"
      :show-footer="true"
      @close="visitOpen = false"
      @confirm="submitVisit"
    >
      <div class="cfg-stack">
        <CfgField label="满意度" required>
          <select v-model="visitForm.satisfaction" class="cfg-select">
            <option v-for="n in 5" :key="n" :value="String(n)">{{ n }} 分</option>
          </select>
        </CfgField>
        <CfgField label="回访记录">
          <textarea v-model="visitForm.visitNote" class="cfg-textarea" rows="3" />
        </CfgField>
      </div>
    </AppModal>

    <AppModal
      :open="mergeOpen"
      title="合并重复客诉"
      :width="560"
      :loading="busy"
      :show-footer="true"
      @close="mergeOpen = false"
      @confirm="submitMerge"
    >
      <div class="cfg-stack">
        <div class="as-hint">
          合并后当前客诉会置为「已取消」，处置轨迹与费用保留；请填写要合并到的目标客诉 ID。
        </div>
        <CfgField label="目标客诉 ID" required>
          <input v-model="mergeTarget" class="cfg-input" type="number" min="1" />
        </CfgField>
      </div>
    </AppModal>

    <AppModal
      :open="improveOpen"
      title="新增改进措施"
      :width="720"
      :loading="busy"
      :show-footer="true"
      @close="improveOpen = false"
      @confirm="submitImprove"
    >
      <div class="cfg-stack">
        <CfgField label="措施内容" required>
          <textarea v-model="improveForm.content" class="cfg-textarea" rows="3" />
        </CfgField>
        <div class="as-form">
          <CfgField label="责任人">
            <input v-model="improveForm.ownerName" class="cfg-input" />
          </CfgField>
          <CfgField label="责任部门">
            <input v-model="improveForm.deptName" class="cfg-input" />
          </CfgField>
          <CfgField label="截止日期">
            <input v-model="improveForm.dueDate" class="cfg-input" type="date" />
          </CfgField>
        </div>
      </div>
    </AppModal>

    <AppModal
      :open="costOpen"
      title="登记质量成本"
      :width="720"
      :loading="busy"
      :show-footer="true"
      @close="costOpen = false"
      @confirm="submitCost"
    >
      <div class="cfg-stack">
        <div class="as-form">
          <CfgField label="费用类型" required>
            <select v-model="costForm.costType" class="cfg-select">
              <option v-for="item in meta?.costTypes ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="承担方" required>
            <select v-model="costForm.bearer" class="cfg-select">
              <option v-for="item in meta?.costBearers ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="归集对象">
            <select v-model="costForm.costTarget" class="cfg-select">
              <option v-for="item in meta?.costTargets ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="金额" required>
            <input v-model="costForm.amount" class="cfg-input" type="number" min="0" step="0.01" />
          </CfgField>
        </div>
        <CfgField label="备注">
          <input v-model="costForm.note" class="cfg-input" />
        </CfgField>
      </div>
    </AppModal>
  </CfgLayout>
</template>
