<script setup lang="ts">
/**
 * RD-17 变更单工作台（RD-017~019）
 *
 * 数据源：`GET /ecn`、`/ecn/stats`、`/ecn/meta`、`/ecn/{id}`。
 *
 * 交互要点：
 * - 「可执行动作」不写死状态判断，一律读后端下发的 `allowedEvents`，
 *   前端与 `ECN` 状态机永远同步（同 QC-08 的做法）；
 * - 明细只在草稿 / 驳回态可编辑，提交后自动锁定（后端也会 40013 兜底）；
 * - 审批链按节点串行展示，当前待办节点高亮，驳回节点标红。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { formatDateTime, formatQty } from '@/services/qualityApi'
import type { Tone } from '@/services/qualityTypes'
import { emptyPage, rdApi, toNumber } from '@/services/rdApi'
import type { ApiOption, EcnDoc, EcnLine, EcnLinePayload, EcnMeta, EcnPayload, EcnStats } from '@/services/rdApi'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import type { CfgIconName } from '@/modules/cfg/components/icons'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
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
const STATUS_TONES: Record<string, Tone> = {
  DRAFT: 'idle',
  PENDING: 'warning',
  APPROVED: 'running',
  REJECTED: 'delay',
  EXECUTED: 'done',
  CLOSED: 'neutral',
  CANCELLED: 'neutral',
}
const CHANGE_TYPE_DICT: Record<string, string> = {
  BOM: 'BOM 变更',
  ROUTE: '工艺变更',
  DRAWING: '图纸变更',
  MATERIAL: '换料变更',
}
const RISK_DICT: Record<string, string> = { LOW: '低', MID: '中', HIGH: '高' }
const RISK_TONES: Record<string, Tone> = { LOW: 'idle', MID: 'warning', HIGH: 'delay' }
const EFFECT_DICT: Record<string, string> = {
  IMMEDIATE: '立即生效',
  DATE: '指定日期',
  USE_UP: '旧料用尽',
}
const SOURCE_DICT: Record<string, string> = {
  CUSTOMER: '客户需求',
  INTERNAL: '内部改善',
  QUALITY: '质量问题',
  COST: '降本',
}
const NODE_DICT: Record<string, string> = { PROCESS: '工艺', PRODUCTION: '生产', BOSS: '总经理' }
const VERIFY_DICT: Record<string, string> = { PENDING: '待核对', DONE: '已核对', OVERDUE: '逾期未核对' }

const STATUS_OPTIONS = Object.entries(STATUS_DICT).map(([value, label]) => ({ value, label }))
const CHANGE_TYPE_OPTIONS = Object.entries(CHANGE_TYPE_DICT).map(([value, label]) => ({ value, label }))
const RISK_OPTIONS = Object.entries(RISK_DICT).map(([value, label]) => ({ value, label }))
const EFFECT_OPTIONS = Object.entries(EFFECT_DICT).map(([value, label]) => ({ value, label }))
const SOURCE_OPTIONS = Object.entries(SOURCE_DICT).map(([value, label]) => ({ value, label }))
const ACTION_OPTIONS = [
  { value: 'UPDATE', label: '修改用量' },
  { value: 'ADD', label: '新增用料' },
  { value: 'DELETE', label: '停用用料' },
]

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '', changeType: '', riskLevel: '' })
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    changeType: filters.changeType || undefined,
    riskLevel: filters.riskLevel || undefined,
  }
}

const docs = useAsyncData(() => rdApi.list(query()), emptyPage<EcnDoc>())
const stats = useAsyncData<EcnStats>(() => rdApi.stats(), {
  total: 0,
  buckets: [],
  pending: 0,
  approved: 0,
  executed: 0,
  rejected: 0,
  highRisk: 0,
  verifyOverdue: 0,
  impactedAmount: 0,
  verifyDays: 7,
})

const columns: TableColumn[] = [
  { key: 'ecnNo', title: '变更单号', minWidth: 160 },
  { key: 'title', title: '变更标题', minWidth: 180 },
  { key: 'changeType', title: '变更类型', width: 110 },
  { key: 'productName', title: '产品', minWidth: 130 },
  { key: 'riskLevel', title: '风险', width: 82 },
  { key: 'effectMode', title: '生效方式', width: 104 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'node', title: '当前节点', width: 106 },
  { key: 'applicantName', title: '申请人', width: 96 },
  { key: 'createdAt', title: '创建时间', width: 150 },
  { key: 'ops', title: '操作', width: 250, fixed: 'right' },
]

function rows(): EcnDoc[] {
  return docs.data.value.list
}

function reloadAll(): void {
  docs.reload()
  stats.reload()
}

function applyFilters(): void {
  page.value = 1
  docs.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.changeType = ''
  filters.riskLevel = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `工程变更-${new Date().toISOString().slice(0, 10)}`,
    ['变更单号', '变更标题', '变更类型', '产品', '风险', '生效方式', '状态', '申请人', '创建时间'],
    ['ecnNo', 'title', 'changeTypeLabel', 'productName', 'riskLabel', 'effectLabel', 'statusLabel', 'applicantName', 'createdAt'],
    rows() as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 动作 */
interface EventMeta {
  label: string
  tone: 'neutral' | 'brand' | 'warn' | 'danger'
  icon: CfgIconName
  needComment: boolean
}

function eventMeta(event: string): EventMeta {
  switch (event) {
    case 'SUBMIT':
      return { label: '提交审批', tone: 'brand', icon: 'check', needComment: false }
    case 'NODE':
      return { label: '通过本节点', tone: 'brand', icon: 'check', needComment: false }
    case 'APPROVE':
      return { label: '一键通过', tone: 'brand', icon: 'check', needComment: false }
    case 'REJECT':
      return { label: '驳回', tone: 'danger', icon: 'close', needComment: true }
    case 'WITHDRAW':
      return { label: '撤回', tone: 'warn', icon: 'reset', needComment: false }
    case 'EXECUTE':
      return { label: '执行生效', tone: 'brand', icon: 'power', needComment: false }
    case 'CLOSE':
      return { label: '关闭', tone: 'neutral', icon: 'inbox', needComment: false }
    case 'CANCEL':
      return { label: '取消', tone: 'danger', icon: 'close', needComment: false }
    case 'DELETE':
      return { label: '删除', tone: 'danger', icon: 'trash', needComment: false }
    default:
      return { label: event, tone: 'neutral', icon: 'check', needComment: false }
  }
}

/** 列表最多两个主动作，删除/取消收进单独的安全入口。 */
function primaryEvents(row: EcnDoc): string[] {
  return (row.allowedEvents ?? [])
    .filter((event) => event !== 'DELETE' && event !== 'CANCEL')
    .slice(0, 2)
}

function dangerEvent(row: EcnDoc): string | null {
  const events = row.allowedEvents ?? []
  if (events.includes('DELETE')) return 'DELETE'
  if (events.includes('CANCEL')) return 'CANCEL'
  return null
}

function doneLabel(row: EcnDoc, event: string): string {
  const tail = `变更单 ${row.ecnNo}`
  switch (event) {
    case 'SUBMIT':
      return `${tail} 已提交审批`
    case 'NODE':
      return `${tail} 当前节点已通过`
    case 'APPROVE':
      return `${tail} 已全部通过`
    case 'REJECT':
      return `${tail} 已驳回`
    case 'WITHDRAW':
      return `${tail} 已撤回草稿`
    case 'EXECUTE':
      return `${tail} 已执行生效`
    case 'CLOSE':
      return `${tail} 已关闭`
    case 'CANCEL':
      return `${tail} 已取消`
    default:
      return `${tail} 已处理`
  }
}

const actionOpen = ref(false)
const actionBusy = ref(false)
const actionError = ref('')
const actionEvent = ref('')
const actionTarget = ref<EcnDoc | null>(null)
const actionComment = ref('')

const actionMeta = computed<EventMeta>(() => eventMeta(actionEvent.value))

function openAction(row: EcnDoc, event: string): void {
  if (event === 'DELETE') {
    void removeDoc(row)
    return
  }
  actionTarget.value = row
  actionEvent.value = event
  actionComment.value = ''
  actionError.value = ''
  actionOpen.value = true
}

async function confirmAction(): Promise<void> {
  const row = actionTarget.value
  if (!row) return
  if (actionMeta.value.needComment && !actionComment.value.trim()) {
    actionError.value = '请填写驳回原因'
    return
  }
  actionBusy.value = true
  actionError.value = ''
  const comment = actionComment.value.trim()
  try {
    let updated: EcnDoc | null = null
    switch (actionEvent.value) {
      case 'SUBMIT':
        updated = await rdApi.submit(row.id)
        break
      case 'NODE':
        updated = await rdApi.nodeApprove(row.id, { comment })
        break
      case 'APPROVE':
        updated = await rdApi.approveAll(row.id, { comment })
        break
      case 'REJECT':
        updated = await rdApi.reject(row.id, comment)
        break
      case 'WITHDRAW':
        updated = await rdApi.withdraw(row.id)
        break
      case 'EXECUTE':
        updated = await rdApi.execute(row.id)
        break
      case 'CLOSE':
        updated = await rdApi.close(row.id)
        break
      case 'CANCEL':
        updated = await rdApi.cancel(row.id, comment)
        break
      default:
        break
    }
    store.notify(doneLabel(row, actionEvent.value), 'success')
    actionOpen.value = false
    reloadAll()
    if (updated && detailTarget.value?.id === row.id) detailTarget.value = updated
  } catch (error) {
    actionError.value = errorMessage(error)
  } finally {
    actionBusy.value = false
  }
}

async function removeDoc(row: EcnDoc): Promise<void> {
  if (!window.confirm(`确认删除变更单 ${row.ecnNo}？删除后不可恢复。`)) return
  try {
    await rdApi.remove(row.id)
    store.notify(`变更单 ${row.ecnNo} 已删除`, 'success')
    if (detailTarget.value?.id === row.id) detailOpen.value = false
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detailLoading = ref(false)
const detailTarget = ref<EcnDoc | null>(null)

const EDITABLE = ['DRAFT', 'REJECTED']

function editable(doc: EcnDoc | null): boolean {
  return Boolean(doc && EDITABLE.includes(doc.status))
}

async function openDetail(row: EcnDoc): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  try {
    detailTarget.value = await rdApi.detail(row.id)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detailTarget.value = row
  } finally {
    detailLoading.value = false
  }
}

async function refreshDetail(): Promise<void> {
  const target = detailTarget.value
  if (!target) return
  try {
    detailTarget.value = await rdApi.detail(target.id)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

const lineColumns: TableColumn[] = [
  { key: 'action', title: '变更动作', width: 96 },
  { key: 'materialName', title: '原用料', minWidth: 140 },
  { key: 'oldQty', title: '原用量', width: 92, align: 'right', type: 'number' },
  { key: 'newQty', title: '新用量', width: 92, align: 'right', type: 'number' },
  { key: 'newMaterialName', title: '新用料', minWidth: 120 },
  { key: 'remark', title: '说明', minWidth: 120 },
  { key: 'ops', title: '操作', width: 120, fixed: 'right' },
]

function detailLines(): EcnLine[] {
  return detailTarget.value?.lines ?? []
}

/* ------------------------------------------------------------------ 明细编辑 */
const lineOpen = ref(false)
const lineBusy = ref(false)
const lineError = ref('')
const lineEditId = ref<number | null>(null)
const lineForm = reactive({
  action: 'UPDATE',
  materialId: '' as number | string,
  oldQty: '' as number | string,
  newQty: '' as number | string,
  newMaterialId: '' as number | string,
  remark: '',
})

function openLineEditor(line?: EcnLine): void {
  lineEditId.value = line?.id ?? null
  lineForm.action = line?.action ?? 'UPDATE'
  lineForm.materialId = line?.materialId ?? ''
  lineForm.oldQty = line?.oldQty ?? ''
  lineForm.newQty = line?.newQty ?? ''
  lineForm.newMaterialId = line?.newMaterialId ?? ''
  lineForm.remark = line?.remark ?? ''
  lineError.value = ''
  lineOpen.value = true
}

async function saveLine(): Promise<void> {
  const doc = detailTarget.value
  if (!doc) return
  if (!lineForm.materialId) {
    lineError.value = '请选择原用料'
    return
  }
  if (lineForm.action === 'UPDATE' && !(toNumber(lineForm.newQty) > 0)) {
    lineError.value = '修改用量时新用量必须大于 0'
    return
  }
  if (lineForm.action === 'ADD' && !(toNumber(lineForm.newQty) > 0)) {
    lineError.value = '新增用料必须填写用量'
    return
  }
  const payload: EcnLinePayload = {
    action: lineForm.action,
    materialId: Number(lineForm.materialId),
    materialName: productLabel(lineForm.materialId),
    oldQty: lineForm.oldQty === '' ? null : toNumber(lineForm.oldQty),
    newQty: lineForm.newQty === '' ? null : toNumber(lineForm.newQty),
    newMaterialId: lineForm.newMaterialId ? Number(lineForm.newMaterialId) : null,
    newMaterialName: lineForm.newMaterialId ? productLabel(lineForm.newMaterialId) : null,
    remark: lineForm.remark || null,
  }
  lineBusy.value = true
  lineError.value = ''
  try {
    if (lineEditId.value) await rdApi.updateLine(lineEditId.value, payload)
    else await rdApi.addLine(doc.id, payload)
    store.notify('变更明细已保存', 'success')
    lineOpen.value = false
    await refreshDetail()
    reloadAll()
  } catch (error) {
    lineError.value = errorMessage(error)
  } finally {
    lineBusy.value = false
  }
}

async function removeLine(line: EcnLine): Promise<void> {
  if (!window.confirm(`确认删除第 ${line.seq} 条变更明细？`)) return
  try {
    await rdApi.removeLine(line.id)
    store.notify('变更明细已删除', 'success')
    await refreshDetail()
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 新建 */
const createOpen = ref(false)
const createBusy = ref(false)
const createError = ref('')

const createForm = reactive({
  title: '',
  changeType: 'BOM',
  source: 'INTERNAL',
  riskLevel: 'MID',
  effectMode: 'IMMEDIATE',
  effectDate: '',
  productId: '' as number | string,
  bomId: '' as number | string,
  reason: '',
  description: '',
  urgent: false,
})

function openCreate(): void {
  createForm.title = ''
  createForm.changeType = 'BOM'
  createForm.source = 'INTERNAL'
  createForm.riskLevel = 'MID'
  createForm.effectMode = 'IMMEDIATE'
  createForm.effectDate = ''
  createForm.productId = ''
  createForm.bomId = ''
  createForm.reason = ''
  createForm.description = ''
  createForm.urgent = false
  createError.value = ''
  createOpen.value = true
}

async function saveCreate(): Promise<void> {
  if (!createForm.title.trim()) {
    createError.value = '请填写变更标题'
    return
  }
  const payload: EcnPayload = {
    title: createForm.title.trim(),
    changeType: createForm.changeType,
    source: createForm.source,
    riskLevel: createForm.riskLevel,
    effectMode: createForm.effectMode,
    effectDate: createForm.effectMode === 'DATE' && createForm.effectDate ? createForm.effectDate : null,
    productId: createForm.productId ? Number(createForm.productId) : null,
    productName: createForm.productId ? productLabel(createForm.productId) : null,
    bomId: createForm.bomId ? Number(createForm.bomId) : null,
    reason: createForm.reason || null,
    description: createForm.description || null,
    urgent: createForm.urgent,
  }
  createBusy.value = true
  createError.value = ''
  try {
    const created = await rdApi.create(payload)
    store.notify(`变更单 ${created.ecnNo} 已创建，录入明细后可提交审批`, 'success')
    createOpen.value = false
    reloadAll()
  } catch (error) {
    createError.value = errorMessage(error)
  } finally {
    createBusy.value = false
  }
}

/* ------------------------------------------------------------------ 字典 */
const meta = ref<EcnMeta | null>(null)
const products = ref<ApiOption[]>([])

function statusDict(): Record<string, string> {
  return meta.value?.status ?? STATUS_DICT
}

function changeTypeDict(): Record<string, string> {
  return meta.value?.changeType ?? CHANGE_TYPE_DICT
}

function riskDict(): Record<string, string> {
  return meta.value?.riskLevel ?? RISK_DICT
}

function effectDict(): Record<string, string> {
  return meta.value?.effectMode ?? EFFECT_DICT
}

function nodeDict(): Record<string, string> {
  return meta.value?.approvalNode ?? NODE_DICT
}

function productLabel(value: number | string): string {
  const id = Number(value)
  return products.value.find((item) => item.id === id)?.label ?? ''
}

const chainText = computed(() => meta.value?.approvalChainText ?? '工艺 → 生产 → 总经理')

function nodeClass(status: string): string {
  if (status === 'APPROVED') return 'is-done'
  if (status === 'REJECTED') return 'is-reject'
  return 'is-current'
}

onMounted(async () => {
  reloadAll()
  try {
    meta.value = await rdApi.meta()
  } catch {
    meta.value = null
  }
  try {
    products.value = await rdApi.options('product')
  } catch {
    products.value = []
  }
})
</script>

<template>
  <CfgLayout
    page-id="RD-17"
    :loading="docs.loading.value && !docs.data.value.list.length"
    :error="docs.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <div class="rd-kpis">
        <QcKpi label="变更单总数" :value="stats.data.value.total" />
        <QcKpi label="审批中" :value="stats.data.value.pending" tone="warn" />
        <QcKpi label="已批准待执行" :value="stats.data.value.approved" tone="brand" />
        <QcKpi label="已执行" :value="stats.data.value.executed" tone="brand" />
        <QcKpi label="高风险" :value="stats.data.value.highRisk" tone="danger" />
        <QcKpi label="逾期未核对" :value="stats.data.value.verifyOverdue" tone="danger" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建变更单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="单号 / 标题 / 产品 / 变更原因">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="变更类型">
              <select v-model="filters.changeType" class="cfg-select" @change="applyFilters">
                <option value="">全部类型</option>
                <option v-for="item in CHANGE_TYPE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="风险等级">
              <select v-model="filters.riskLevel" class="cfg-select" @change="applyFilters">
                <option value="">全部等级</option>
                <option v-for="item in RISK_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">状态分布</div>
        <div class="cfg-panel__body">
          <div v-for="item in stats.data.value.buckets" :key="item.code" class="cfg-row">
            <span>{{ item.label }}</span>
            <span class="cfg-mono">{{ item.count }}</span>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        工程变更单
        <span class="cfg-muted">共 {{ docs.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="docs.loading.value"
          empty="还没有变更单，点右上角新建"
          testid="rd-ecn"
        >
          <template #cell-ecnNo="{ row }">
            <button class="cfg-link cfg-mono" type="button" @click="openDetail(row)">{{ row.ecnNo }}</button>
          </template>
          <template #cell-title="{ row }">
            <span :class="row.title ? '' : 'cfg-muted'">{{ row.title }}</span>
            <span v-if="row.urgentFlag" class="cfg-chip" style="margin-left: 6px">加急</span>
          </template>
          <template #cell-changeType="{ row }">
            {{ row.changeTypeLabel ?? changeTypeDict()[row.changeType] ?? row.changeType }}
          </template>
          <template #cell-productName="{ row }">
            <span :class="row.productName ? '' : 'cfg-muted'">{{ row.productName ?? '—' }}</span>
          </template>
          <template #cell-riskLevel="{ row }">
            <QcStatusTag :code="String(row.riskLevel)" :dict="riskDict()" :tones="RISK_TONES" dot />
          </template>
          <template #cell-effectMode="{ row }">
            <span class="cfg-muted">{{ row.effectLabel ?? effectDict()[row.effectMode] ?? row.effectMode }}</span>
          </template>
          <template #cell-status="{ row }">
            <QcStatusTag :code="String(row.status)" :dict="statusDict()" :tones="STATUS_TONES" dot />
          </template>
          <template #cell-node="{ row }">
            <span v-if="row.currentNode" class="cfg-chip">
              {{ row.currentNode.nodeLabel ?? nodeDict()[row.currentNode.node] ?? row.currentNode.node }}
            </span>
            <span v-else class="cfg-muted">—</span>
          </template>
          <template #cell-applicantName="{ row }">
            <span :class="row.applicantName ? '' : 'cfg-muted'">{{ row.applicantName ?? '—' }}</span>
          </template>
          <template #cell-createdAt="{ row }">
            <span class="cfg-muted">{{ formatDateTime(row.createdAt) }}</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" icon="file" @click.stop="openDetail(row)">详情</CfgAction>
              <CfgAction
                v-for="event in primaryEvents(row)"
                :key="event"
                :tone="eventMeta(event).tone"
                :icon="eventMeta(event).icon"
                @click.stop="openAction(row, event)"
              >
                {{ eventMeta(event).label }}
              </CfgAction>
              <CfgAction
                v-if="dangerEvent(row)"
                tone="danger"
                :icon="dangerEvent(row) === 'DELETE' ? 'trash' : 'close'"
                @click.stop="openAction(row, dangerEvent(row) as string)"
              >
                {{ eventMeta(dangerEvent(row) as string).label }}
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="docs.data.value.total"
          @change="docs.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">审批链</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">当前配置：{{ chainText }}</div>
          <div class="rd-hint">高风险变更自动追加「总经理」节点；核对截止 {{ stats.data.value.verifyDays }} 天。</div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">流程说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>① 草稿</span><span class="cfg-muted">录明细（可改可删）</span></div>
          <div class="cfg-row"><span>② 审批中</span><span class="cfg-muted">逐节点串行</span></div>
          <div class="cfg-row"><span>③ 已批准</span><span class="cfg-muted">待执行</span></div>
          <div class="cfg-row"><span>④ 已执行</span><span class="cfg-muted">发布新 BOM/工艺</span></div>
          <div class="cfg-row"><span>⑤ 已关闭</span><span class="cfg-muted">核对完成后归档</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">变更影响</div>
        <div class="cfg-panel__body">
          <div class="cfg-kv">
            <span class="cfg-kv__label">已识别影响金额</span>
            <span class="cfg-kv__value">{{ toNumber(stats.data.value.impactedAmount).toFixed(2) }} 元</span>
          </div>
          <div class="cfg-hint rd-hint">进入「影响分析」可逐个处理在制工单 / 在途采购 / 库存旧料 / 待发订单。</div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="`变更单 · ${detailTarget?.ecnNo ?? ''}`"
    :width="880"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detailTarget" class="cfg-stack">
      <div v-if="detailTarget.rejectedReason" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">驳回原因：{{ detailTarget.rejectedReason }}</span>
      </div>

      <div class="rd-grid rd-grid--3">
        <div class="cfg-kv">
          <span class="cfg-kv__label">状态</span>
          <span class="cfg-kv__value">
            <QcStatusTag :code="detailTarget.status" :dict="statusDict()" :tones="STATUS_TONES" dot />
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">变更类型</span>
          <span class="cfg-kv__value">{{ detailTarget.changeTypeLabel ?? detailTarget.changeType }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">风险等级</span>
          <span class="cfg-kv__value">
            <QcStatusTag :code="detailTarget.riskLevel" :dict="riskDict()" :tones="RISK_TONES" dot />
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">来源</span>
          <span class="cfg-kv__value">
            {{ detailTarget.sourceLabel ?? SOURCE_DICT[detailTarget.source ?? ''] ?? detailTarget.source ?? '—' }}
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">生效方式</span>
          <span class="cfg-kv__value">
            {{ detailTarget.effectLabel ?? detailTarget.effectMode }}
            <span v-if="detailTarget.effectDate" class="cfg-muted">（{{ detailTarget.effectDate }}）</span>
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">产品</span>
          <span class="cfg-kv__value">{{ detailTarget.productName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">申请人</span>
          <span class="cfg-kv__value">{{ detailTarget.applicantName ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">创建时间</span>
          <span class="cfg-kv__value cfg-muted">{{ formatDateTime(detailTarget.createdAt) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">当前节点</span>
          <span class="cfg-kv__value">
            {{ detailTarget.currentNode?.nodeLabel ?? nodeDict()[detailTarget.currentNode?.node ?? ''] ?? '—' }}
          </span>
        </div>
      </div>

      <div class="qc-section-title">变更原因与说明</div>
      <div class="cfg-muted">{{ detailTarget.reason ?? '—' }}</div>
      <div class="cfg-muted">{{ detailTarget.description ?? '' }}</div>

      <div class="qc-section-title">变更明细</div>
      <div class="cfg-inline" style="justify-content: space-between">
        <span class="rd-hint">提交后明细锁定；修改动作需填写新用量，换料需选择新用料。</span>
        <CfgButton v-if="editable(detailTarget)" variant="secondary" size="sm" icon="plus" @click="openLineEditor()">
          新增明细
        </CfgButton>
      </div>
      <AppTable
        :rows="detailLines()"
        :columns="lineColumns"
        row-key="id"
        empty="还没有变更明细，提交前至少需要一条（图纸变更除外）"
        testid="rd-ecn-lines"
      >
        <template #cell-action="{ row }">
          <span class="cfg-chip">{{ row.actionLabel ?? row.action }}</span>
        </template>
        <template #cell-materialName="{ row }">
          <span :class="row.materialName ? '' : 'cfg-muted'">{{ row.materialName ?? row.materialCode ?? '—' }}</span>
        </template>
        <template #cell-oldQty="{ row }">
          <span class="cfg-mono">{{ row.oldQty === null || row.oldQty === undefined ? '—' : formatQty(row.oldQty) }}</span>
        </template>
        <template #cell-newQty="{ row }">
          <span class="cfg-mono" :class="row.oldQty !== null && row.oldQty !== undefined && toNumber(row.newQty) !== toNumber(row.oldQty) ? 'cfg-danger' : ''">
            {{ row.newQty === null || row.newQty === undefined ? '—' : formatQty(row.newQty) }}
          </span>
        </template>
        <template #cell-newMaterialName="{ row }">
          <span :class="row.newMaterialName ? '' : 'cfg-muted'">{{ row.newMaterialName ?? '—' }}</span>
        </template>
        <template #cell-remark="{ row }">
          <span class="cfg-muted">{{ row.remark ?? '—' }}</span>
        </template>
        <template #cell-ops="{ row }">
          <div class="cfg-ops">
            <template v-if="editable(detailTarget)">
              <CfgAction tone="neutral" icon="edit" @click.stop="openLineEditor(row)">编辑</CfgAction>
              <CfgAction tone="danger" icon="trash" @click.stop="removeLine(row)">删除</CfgAction>
            </template>
            <span v-else class="cfg-muted">已锁定</span>
          </div>
        </template>
      </AppTable>

      <div class="qc-section-title">审批链</div>
      <div v-if="(detailTarget.approvals ?? []).length" class="rd-chain">
        <div
          v-for="node in detailTarget.approvals ?? []"
          :key="node.id"
          class="rd-node"
          :class="nodeClass(node.status)"
        >
          <span class="rd-node__seq">{{ node.seq }}</span>
          <div class="rd-node__main">
            <span class="rd-node__title">
              {{ node.nodeLabel ?? nodeDict()[node.node] ?? node.node }}
              <span class="cfg-muted">· {{ node.statusLabel ?? node.status }}</span>
            </span>
            <span class="rd-node__meta">
              {{ node.approverName ?? '待指派' }}
              <template v-if="node.comment">｜{{ node.comment }}</template>
              <template v-if="node.actedAt">｜{{ formatDateTime(node.actedAt) }}</template>
            </span>
          </div>
          <QcStatusTag :code="node.status" :dict="{ PENDING: '待审批', APPROVED: '已通过', REJECTED: '已驳回' }" :tones="{ PENDING: 'warning', APPROVED: 'done', REJECTED: 'delay' }" dot />
        </div>
      </div>
      <div v-else class="cfg-muted">提交审批后按「{{ chainText }}」逐节点生成。</div>

      <template v-if="detailTarget.status === 'EXECUTED' || detailTarget.status === 'CLOSED'">
        <div class="qc-section-title">执行结果</div>
        <div class="rd-grid">
          <div class="cfg-kv">
            <span class="cfg-kv__label">执行时间</span>
            <span class="cfg-kv__value">{{ formatDateTime(detailTarget.executedAt) }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">新 BOM 版本</span>
            <span class="cfg-kv__value cfg-mono">{{ detailTarget.newBomVersion ?? '—' }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">核对截止</span>
            <span class="cfg-kv__value">{{ formatDateTime(detailTarget.verifyDueAt) }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">核对状态</span>
            <span class="cfg-kv__value">
              <QcStatusTag
                :code="detailTarget.verifyResult ?? ''"
                :dict="VERIFY_DICT"
                :tones="{ PENDING: 'warning', DONE: 'done', OVERDUE: 'delay' }"
                dot
              />
            </span>
          </div>
          <div v-if="detailTarget.switchWhenQty !== null && detailTarget.switchWhenQty !== undefined" class="cfg-kv">
            <span class="cfg-kv__label">旧料可用量（切换阈值）</span>
            <span class="cfg-kv__value cfg-mono">{{ formatQty(detailTarget.switchWhenQty) }}</span>
          </div>
          <div class="cfg-full cfg-kv">
            <span class="cfg-kv__label">执行备注</span>
            <span class="cfg-kv__value">{{ detailTarget.executeNote ?? '—' }}</span>
          </div>
        </div>
      </template>

      <div class="qc-section-title">可执行动作</div>
      <div class="cfg-inline" style="flex-wrap: wrap; gap: 6px">
        <CfgButton
          v-for="event in detailTarget.allowedEvents ?? []"
          :key="event"
          :variant="eventMeta(event).tone === 'danger' ? 'danger' : 'secondary'"
          size="sm"
          @click="openAction(detailTarget, event)"
        >
          {{ eventMeta(event).label }}
        </CfgButton>
        <span v-if="!(detailTarget.allowedEvents ?? []).length" class="cfg-muted">当前状态无可用动作</span>
      </div>
    </div>
  </AppDrawer>

  <!-- 流转确认 -->
  <AppModal
    :open="actionOpen"
    :title="`${actionMeta.label} · ${actionTarget?.ecnNo ?? ''}`"
    :width="480"
    :loading="actionBusy"
    :confirm-text="actionMeta.label || '确定'"
    :confirm-variant="actionMeta.tone === 'danger' ? 'danger' : 'primary'"
    @close="actionOpen = false"
    @confirm="confirmAction"
  >
    <div class="cfg-stack">
      <div v-if="actionError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ actionError }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">当前状态</span>
        <span class="cfg-kv__value">{{ statusDict()[actionTarget?.status ?? ''] ?? '—' }}</span>
      </div>
      <CfgField
        v-if="actionMeta.needComment"
        label="驳回原因"
        required
      >
        <textarea v-model="actionComment" class="cfg-input" rows="3" placeholder="写清不通过的原因，便于申请人整改" />
      </CfgField>
      <CfgField v-else label="审批意见" hint="选填">
        <textarea v-model="actionComment" class="cfg-input" rows="2" placeholder="补充说明（选填）" />
      </CfgField>
      <div v-if="actionEvent === 'EXECUTE'" class="rd-hint">
        执行会克隆一份新的 BOM / 工艺版本并切换为默认，历史工单继续按原版本生产。
      </div>
    </div>
  </AppModal>

  <!-- 明细编辑 -->
  <AppDrawer
    :open="lineOpen"
    :title="lineEditId ? '编辑变更明细' : '新增变更明细'"
    :width="640"
    :loading="lineBusy"
    confirm-text="保存"
    show-footer
    @close="lineOpen = false"
    @confirm="saveLine"
  >
    <div class="cfg-stack">
      <div v-if="lineError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ lineError }}</span>
      </div>
      <CfgField label="变更动作">
        <select v-model="lineForm.action" class="cfg-select">
          <option v-for="item in ACTION_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </CfgField>
      <CfgField label="原用料" required hint="停用/修改的对象">
        <select v-model="lineForm.materialId" class="cfg-select">
          <option value="">请选择</option>
          <option v-for="item in products" :key="item.id" :value="item.id">{{ item.code }} · {{ item.label }}</option>
        </select>
      </CfgField>
      <div class="rd-grid">
        <CfgField label="原用量">
          <input v-model="lineForm.oldQty" class="cfg-input" type="number" min="0" step="0.0001" />
        </CfgField>
        <CfgField label="新用量" :required="lineForm.action !== 'DELETE'">
          <input v-model="lineForm.newQty" class="cfg-input" type="number" min="0" step="0.0001" />
        </CfgField>
      </div>
      <CfgField label="新用料" hint="换料变更时填写，留空表示沿用原用料">
        <select v-model="lineForm.newMaterialId" class="cfg-select">
          <option value="">沿用原用料</option>
          <option v-for="item in products" :key="item.id" :value="item.id">{{ item.code }} · {{ item.label }}</option>
        </select>
      </CfgField>
      <CfgField label="说明">
        <input v-model="lineForm.remark" class="cfg-input" placeholder="如：改用 1.5mm 板材" />
      </CfgField>
    </div>
  </AppDrawer>

  <!-- 新建 -->
  <AppDrawer
    :open="createOpen"
    title="新建工程变更单"
    :width="640"
    :loading="createBusy"
    confirm-text="创建草稿"
    show-footer
    @close="createOpen = false"
    @confirm="saveCreate"
  >
    <div class="cfg-stack">
      <div v-if="createError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ createError }}</span>
      </div>
      <CfgField label="变更标题" required>
        <input v-model="createForm.title" class="cfg-input" placeholder="如：金属外壳改用 1.5mm 板材" />
      </CfgField>
      <div class="rd-grid">
        <CfgField label="变更类型">
          <select v-model="createForm.changeType" class="cfg-select">
            <option v-for="item in CHANGE_TYPE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="来源">
          <select v-model="createForm.source" class="cfg-select">
            <option v-for="item in SOURCE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="风险等级" hint="高风险自动追加总经理审批">
          <select v-model="createForm.riskLevel" class="cfg-select">
            <option v-for="item in RISK_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="生效方式">
          <select v-model="createForm.effectMode" class="cfg-select">
            <option v-for="item in EFFECT_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="产品">
          <select v-model="createForm.productId" class="cfg-select">
            <option value="">不指定</option>
            <option v-for="item in products" :key="item.id" :value="item.id">{{ item.code }} · {{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="当前 BOM ID" hint="执行时以此版本为基线克隆；留空取产品默认 BOM">
          <input v-model="createForm.bomId" class="cfg-input" type="number" min="1" step="1" />
        </CfgField>
        <CfgField v-if="createForm.effectMode === 'DATE'" label="生效日期">
          <input v-model="createForm.effectDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="加急">
          <label class="cfg-inline">
            <input v-model="createForm.urgent" type="checkbox" />
            <span class="cfg-muted">加急变更，审批列表置顶提醒</span>
          </label>
        </CfgField>
      </div>
      <CfgField label="变更原因">
        <textarea v-model="createForm.reason" class="cfg-input" rows="2" placeholder="为什么必须变（质量 / 成本 / 客户要求）" />
      </CfgField>
      <CfgField label="变更说明">
        <textarea v-model="createForm.description" class="cfg-input" rows="3" placeholder="变更内容与技术要点（选填）" />
      </CfgField>
    </div>
  </AppDrawer>
</template>
