<script setup lang="ts">
/**
 * QC-08 让步接收（QM-021）
 *
 * 数据源：`GET /quality/concessions`、`/concessions/stats`、`/concessions/meta`。
 *
 * 流程：草稿 → 提交 → 技术评审 → 客户确认 → 批准（自动解批次 QC 锁、回写检验单）
 * → 关闭。按钮不写死状态判断，而是读取后端下发的 `allowedEvents`，保证前端与
 * `CONCESSION` 状态机永远一致。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { fetchOptions, formatDateTime, formatQty } from '@/services/qualityApi'
import type { ApiOption } from '@/services/qualityApi'
import { emptyPage, qcAqlApi, toNumber } from '@/services/qcAqlApi'
import type { Concession, ConcessionMeta, ConcessionStats, ConcessionPayload } from '@/services/qcAqlApi'
import type { Tone } from '@/services/qualityTypes'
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

const store = useAppStore()

const STATUS_DICT: Record<string, string> = {
  DRAFT: '草稿',
  PENDING_TECH: '待技术评审',
  TECH_REJECTED: '技术驳回',
  PENDING_CUSTOMER: '待客户确认',
  CUSTOMER_REJECTED: '客户拒绝',
  APPROVED: '已批准',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
}
const STATUS_TONES: Record<string, Tone> = {
  DRAFT: 'idle',
  PENDING_TECH: 'warning',
  TECH_REJECTED: 'delay',
  PENDING_CUSTOMER: 'warning',
  CUSTOMER_REJECTED: 'delay',
  APPROVED: 'done',
  CLOSED: 'neutral',
  CANCELLED: 'neutral',
}
const SOURCE_DICT: Record<string, string> = {
  IQC: '来料检验',
  FQC: '完工检验',
  OQC: '出货检验',
  REWORK: '返工复检',
  CUSTOMER: '客户投诉',
}
const SEVERITY_DICT: Record<string, string> = { MINOR: '轻微', MAJOR: '严重', CRITICAL: '致命' }
const SEVERITY_TONES: Record<string, Tone> = { MINOR: 'idle', MAJOR: 'warning', CRITICAL: 'delay' }

const SEVERITY_OPTIONS = Object.entries(SEVERITY_DICT).map(([value, label]) => ({ value, label }))
const SOURCE_OPTIONS = Object.entries(SOURCE_DICT).map(([value, label]) => ({ value, label }))
const STATUS_OPTIONS = Object.entries(STATUS_DICT).map(([value, label]) => ({ value, label }))

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '', severity: '', source: '' })
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    severity: filters.severity || undefined,
    source: filters.source || undefined,
  }
}

const concessions = useAsyncData(() => qcAqlApi.concessions(query()), emptyPage<Concession>())
const stats = useAsyncData<ConcessionStats>(
  () => qcAqlApi.concessionStats(),
  { total: 0, buckets: [], pendingTech: 0, pendingCustomer: 0, approved: 0, releasedQty: 0, discountAmount: 0 },
)

const columns: TableColumn[] = [
  { key: 'concessionNo', title: '让步单号', minWidth: 160 },
  { key: 'source', title: '来源', width: 104 },
  { key: 'productName', title: '产品', minWidth: 130 },
  { key: 'batchNo', title: '批次号', width: 130 },
  { key: 'qty', title: '让步数量', width: 100, align: 'right', type: 'number' },
  { key: 'severity', title: '偏离程度', width: 100 },
  { key: 'discountAmount', title: '折让金额', width: 110, align: 'right', type: 'number' },
  { key: 'status', title: '状态', width: 120 },
  { key: 'techUserName', title: '技术评审', width: 100 },
  { key: 'createdAt', title: '创建时间', width: 150 },
  { key: 'ops', title: '操作', width: 280, fixed: 'right' },
]

function rows(): Concession[] {
  return concessions.data.value.list
}

function reloadAll(): void {
  concessions.reload()
  stats.reload()
}

function applyFilters(): void {
  page.value = 1
  concessions.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.severity = ''
  filters.source = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `让步接收-${new Date().toISOString().slice(0, 10)}`,
    ['让步单号', '来源', '检验单号', '产品', '批次号', '让步数量', '偏离程度', '折让金额', '状态', '技术评审', '创建时间'],
    ['concessionNo', 'sourceLabel', 'insNo', 'productName', 'batchNo', 'qty', 'severityLabel', 'discountAmount', 'statusLabel', 'techUserName', 'createdAt'],
    rows() as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 事件按钮 */
interface EventMeta {
  label: string
  tone: 'neutral' | 'brand' | 'warn' | 'danger'
  icon: CfgIconName
  needComment: boolean
  needCustomer: boolean
}

function eventMeta(row: Concession, event: string): EventMeta {
  const techStage = row.status === 'PENDING_TECH'
  switch (event) {
    case 'SUBMIT':
      return { label: '提交', tone: 'brand', icon: 'check', needComment: false, needCustomer: false }
    case 'APPROVE':
      return techStage
        ? { label: '技术通过', tone: 'brand', icon: 'check', needComment: true, needCustomer: false }
        : { label: '客户同意', tone: 'brand', icon: 'check', needComment: false, needCustomer: true }
    case 'REJECT':
      return techStage
        ? { label: '技术驳回', tone: 'danger', icon: 'close', needComment: true, needCustomer: false }
        : { label: '客户拒绝', tone: 'danger', icon: 'close', needComment: false, needCustomer: true }
    case 'SKIP':
      return { label: '免客户确认', tone: 'warn', icon: 'arrow-up', needComment: false, needCustomer: false }
    case 'CLOSE':
      return { label: '关闭', tone: 'neutral', icon: 'inbox', needComment: false, needCustomer: false }
    case 'CANCEL':
      return { label: '取消', tone: 'danger', icon: 'close', needComment: false, needCustomer: false }
    case 'DELETE':
      return { label: '删除', tone: 'danger', icon: 'trash', needComment: false, needCustomer: false }
    default:
      return { label: event, tone: 'neutral', icon: 'check', needComment: false, needCustomer: false }
  }
}

/** 详情里最多展示 3 个主动作，其余收进「更多」。 */
function primaryEvents(row: Concession): string[] {
  const events = row.allowedEvents ?? []
  return events.filter((event) => event !== 'DELETE' && event !== 'CANCEL').slice(0, 2)
}

function secondaryEvents(row: Concession): string[] {
  const events = (row.allowedEvents ?? []).filter((event) => event === 'DELETE' || event === 'CANCEL')
  // 草稿期优先给「删除」，取消留在详情里，避免列表出现两个高危入口。
  return row.status === 'DRAFT' ? events.sort((a, b) => (a === 'DELETE' ? -1 : b === 'DELETE' ? 1 : 0)) : events
}

/** 列表里只给一个「取消 / 删除」入口，避免按钮过多。 */
function leftEvent(row: Concession): string {
  return secondaryEvents(row)[0] ?? 'CANCEL'
}

/** 成功提示用完成态文案，避免出现「已提交」被拼成「已提交评审通过」。 */
function doneLabel(row: Concession, event: string): string {
  switch (event) {
    case 'SUBMIT':
      return '已提交技术评审'
    case 'APPROVE':
      return row.status === 'PENDING_TECH' ? '已技术通过' : '已客户同意'
    case 'REJECT':
      return row.status === 'PENDING_TECH' ? '已技术驳回' : '已客户拒绝'
    case 'SKIP':
      return '已免客户确认'
    case 'CLOSE':
      return '已关闭'
    case 'CANCEL':
      return '已取消'
    default:
      return '已处理'
  }
}

/* ------------------------------------------------------------------ 流转 */
const actionOpen = ref(false)
const actionBusy = ref(false)
const actionError = ref('')
const actionEvent = ref('')
const actionTarget = ref<Concession | null>(null)
const actionComment = ref('')
const actionContact = ref('')
const actionDiscount = ref<number | string>('')
const actionValidUntil = ref('')

const actionMeta = computed<EventMeta>(() =>
  actionTarget.value && actionEvent.value
    ? eventMeta(actionTarget.value, actionEvent.value)
    : { label: '', tone: 'neutral', icon: 'check', needComment: false, needCustomer: false },
)

function openAction(row: Concession, event: string): void {
  if (event === 'DELETE') {
    void removeRow(row)
    return
  }
  actionTarget.value = row
  actionEvent.value = event
  actionComment.value = ''
  actionContact.value = row.customerContact ?? ''
  actionDiscount.value = event === 'APPROVE' && row.status === 'PENDING_TECH' ? toNumber(row.discountAmount) : ''
  actionValidUntil.value = ''
  actionError.value = ''
  actionOpen.value = true
}

async function confirmAction(): Promise<void> {
  const row = actionTarget.value
  if (!row) return
  const meta = actionMeta.value
  if (meta.needComment && !actionComment.value.trim()) {
    actionError.value = meta.label.includes('驳回') || meta.label.includes('拒绝') ? '请填写驳回原因' : '请填写技术评估意见'
    return
  }
  actionBusy.value = true
  actionError.value = ''
  try {
    const comment = actionComment.value.trim()
    switch (actionEvent.value) {
      case 'SUBMIT':
        await qcAqlApi.submitConcession(row.id)
        break
      case 'APPROVE':
        if (row.status === 'PENDING_TECH') {
          await qcAqlApi.techApprove(row.id, {
            comment,
            discountAmount: actionDiscount.value === '' ? undefined : toNumber(actionDiscount.value),
            validUntil: actionValidUntil.value || null,
          })
        } else {
          await qcAqlApi.customerApprove(row.id, { comment, customerContact: actionContact.value || undefined })
        }
        break
      case 'REJECT':
        if (row.status === 'PENDING_TECH') await qcAqlApi.techReject(row.id, comment)
        else await qcAqlApi.customerReject(row.id, comment)
        break
      case 'SKIP':
        await qcAqlApi.skipCustomer(row.id, comment)
        break
      case 'CLOSE':
        await qcAqlApi.closeConcession(row.id)
        break
      case 'CANCEL':
        await qcAqlApi.cancelConcession(row.id, comment)
        break
      default:
        break
    }
    store.notify(`让步单 ${row.concessionNo} ${doneLabel(row, actionEvent.value)}`, 'success')
    actionOpen.value = false
    reloadAll()
    if (detailTarget.value?.id === row.id) void openDetail(row)
  } catch (error) {
    actionError.value = errorMessage(error)
  } finally {
    actionBusy.value = false
  }
}

async function removeRow(row: Concession): Promise<void> {
  if (!window.confirm(`确认删除让步单 ${row.concessionNo}？删除后不可恢复。`)) return
  try {
    await qcAqlApi.deleteConcession(row.id)
    store.notify('让步单已删除', 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detailLoading = ref(false)
const detailTarget = ref<Concession | null>(null)

async function openDetail(row: Concession): Promise<void> {
  detailOpen.value = true
  detailLoading.value = true
  try {
    detailTarget.value = await qcAqlApi.concessionDetail(row.id)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    detailTarget.value = row
  } finally {
    detailLoading.value = false
  }
}

/* ------------------------------------------------------------------ 新建 */
const createOpen = ref(false)
const createBusy = ref(false)
const createError = ref('')
const products = ref<ApiOption[]>([])

const createForm = reactive({
  source: 'IQC',
  inspectionId: '' as number | string,
  productId: '' as number | string,
  batchNo: '',
  qty: '' as number | string,
  severity: 'MAJOR',
  discountAmount: 0 as number | string,
  defectDesc: '',
  customerContact: '',
  validUntil: '',
  note: '',
})

function openCreate(): void {
  createForm.source = 'IQC'
  createForm.inspectionId = ''
  createForm.productId = ''
  createForm.batchNo = ''
  createForm.qty = ''
  createForm.severity = 'MAJOR'
  createForm.discountAmount = 0
  createForm.defectDesc = ''
  createForm.customerContact = ''
  createForm.validUntil = ''
  createForm.note = ''
  createError.value = ''
  createOpen.value = true
}

async function saveCreate(): Promise<void> {
  createError.value = ''
  if (!(toNumber(createForm.qty) > 0)) {
    createError.value = '让步数量必须大于 0'
    return
  }
  if (!createForm.defectDesc.trim()) {
    createError.value = '请填写缺陷描述，技术评审需要依据'
    return
  }
  const payload: ConcessionPayload = {
    source: createForm.source,
    inspectionId: createForm.inspectionId ? Number(createForm.inspectionId) : null,
    productId: createForm.productId ? Number(createForm.productId) : null,
    batchNo: createForm.batchNo || null,
    qty: toNumber(createForm.qty),
    severity: createForm.severity,
    discountAmount: toNumber(createForm.discountAmount),
    defectDesc: createForm.defectDesc.trim(),
    customerContact: createForm.customerContact || null,
    validUntil: createForm.validUntil || null,
    note: createForm.note || null,
  }
  createBusy.value = true
  try {
    const created = await qcAqlApi.createConcession(payload)
    store.notify(`让步单 ${created.concessionNo} 已创建，请提交技术评审`, 'success')
    createOpen.value = false
    reloadAll()
  } catch (error) {
    createError.value = errorMessage(error)
  } finally {
    createBusy.value = false
  }
}

/* ------------------------------------------------------------------ 字典 */
const meta = ref<ConcessionMeta | null>(null)

function statusDict(): Record<string, string> {
  return meta.value?.status ?? STATUS_DICT
}

function sourceDict(): Record<string, string> {
  return meta.value?.source ?? SOURCE_DICT
}

function severityDict(): Record<string, string> {
  return meta.value?.severity ?? SEVERITY_DICT
}

onMounted(async () => {
  reloadAll()
  try {
    meta.value = await qcAqlApi.concessionMeta()
  } catch {
    meta.value = null
  }
  try {
    products.value = await fetchOptions('product')
  } catch {
    products.value = []
  }
})
</script>

<template>
  <CfgLayout
    page-id="QC-08"
    :loading="concessions.loading.value && !concessions.data.value.list.length"
    :error="concessions.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="让步单总数" :value="stats.data.value.total" />
      <QcKpi label="待技术评审" :value="stats.data.value.pendingTech" tone="warn" />
      <QcKpi label="待客户确认" :value="stats.data.value.pendingCustomer" tone="warn" />
      <QcKpi label="已批准" :value="stats.data.value.approved" tone="brand" />
      <QcKpi label="累计折让" :value="stats.data.value.discountAmount" unit="元" />
      <span class="cfg-muted">
        批准后自动解除批次 QC 锁并回写检验单；客户确认开关见系统配置 `concession_require_customer`。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建让步单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="让步单号 / 批次号 / 产品">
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
            <CfgField label="偏离程度">
              <select v-model="filters.severity" class="cfg-select" @change="applyFilters">
                <option value="">全部程度</option>
                <option v-for="item in SEVERITY_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="来源">
              <select v-model="filters.source" class="cfg-select" @change="applyFilters">
                <option value="">全部来源</option>
                <option v-for="item in SOURCE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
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
          <div v-if="!stats.data.value.buckets.length" class="cfg-muted">暂无数据</div>
          <div v-for="item in stats.data.value.buckets" :key="item.code" class="cfg-row">
            <span>{{ item.label }}</span>
            <span class="cfg-mono">{{ item.count }}</span>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        让步接收单
        <span class="cfg-muted">共 {{ concessions.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="concessions.loading.value"
          empty="还没有让步接收单，可从检验单发起或点右上角新建"
          testid="qc-concessions"
        >
          <template #cell-concessionNo="{ row }">
            <button class="cfg-link cfg-mono" type="button" @click="openDetail(row)">{{ row.concessionNo }}</button>
          </template>
          <template #cell-source="{ row }">{{ row.sourceLabel ?? sourceDict()[row.source] ?? row.source }}</template>
          <template #cell-productName="{ row }">
            <span :class="row.productName ? '' : 'cfg-muted'">{{ row.productName ?? '—' }}</span>
          </template>
          <template #cell-batchNo="{ row }">
            <span :class="row.batchNo ? 'cfg-mono' : 'cfg-muted'">{{ row.batchNo ?? '—' }}</span>
          </template>
          <template #cell-qty="{ row }">
            <span class="cfg-mono">{{ formatQty(row.qty) }}</span>
          </template>
          <template #cell-severity="{ row }">
            <QcStatusTag
              :code="String(row.severity)"
              :dict="severityDict()"
              :tones="SEVERITY_TONES"
              dot
            />
          </template>
          <template #cell-discountAmount="{ row }">
            <span class="cfg-mono" :class="toNumber(row.discountAmount) > 0 ? 'cfg-danger' : 'cfg-muted'">
              {{ toNumber(row.discountAmount).toFixed(2) }}
            </span>
          </template>
          <template #cell-status="{ row }">
            <QcStatusTag :code="String(row.status)" :dict="statusDict()" :tones="STATUS_TONES" dot />
          </template>
          <template #cell-techUserName="{ row }">
            <span :class="row.techUserName ? '' : 'cfg-muted'">{{ row.techUserName ?? '—' }}</span>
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
                :tone="eventMeta(row, event).tone"
                :icon="eventMeta(row, event).icon"
                @click.stop="openAction(row, event)"
              >
                {{ eventMeta(row, event).label }}
              </CfgAction>
              <CfgAction
                v-if="secondaryEvents(row).length"
                tone="danger"
                icon="trash"
                @click.stop="openAction(row, leftEvent(row))"
              >
                {{ eventMeta(row, leftEvent(row)).label }}
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="concessions.data.value.total"
          @change="concessions.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">流程说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>① 草稿</span><span class="cfg-muted">填写缺陷与折让</span></div>
          <div class="cfg-row"><span>② 技术评审</span><span class="cfg-muted">必须填写意见</span></div>
          <div class="cfg-row"><span>③ 客户确认</span><span class="cfg-muted">可免确认（内部件）</span></div>
          <div class="cfg-row"><span>④ 批准放行</span><span class="cfg-muted">解批次锁 + 回写检验单</span></div>
          <div class="cfg-row"><span>⑤ 关闭</span><span class="cfg-muted">占用期结束后归档</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">折让金额</div>
        <div class="cfg-panel__body">
          <div class="cfg-kv">
            <span class="cfg-kv__label">累计折让</span>
            <span class="cfg-kv__value">{{ toNumber(stats.data.value.discountAmount).toFixed(2) }} 元</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">已放行数量</span>
            <span class="cfg-kv__value">{{ formatQty(stats.data.value.releasedQty) }}</span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="`让步接收单 · ${detailTarget?.concessionNo ?? ''}`"
    :width="640"
    :loading="detailLoading"
    @close="detailOpen = false"
  >
    <div v-if="detailTarget" class="cfg-stack">
      <div class="qc-grid">
        <div class="cfg-kv">
          <span class="cfg-kv__label">状态</span>
          <span class="cfg-kv__value">
            <QcStatusTag :code="detailTarget.status" :dict="statusDict()" :tones="STATUS_TONES" dot />
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">来源</span>
          <span class="cfg-kv__value">{{ detailTarget.sourceLabel ?? sourceDict()[detailTarget.source] ?? detailTarget.source }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">检验单号</span>
          <span class="cfg-kv__value cfg-mono">{{ detailTarget.insNo ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">来源单据</span>
          <span class="cfg-kv__value cfg-mono">
            {{ detailTarget.woNo ?? detailTarget.shipmentNo ?? '—' }}
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">产品 / 批次</span>
          <span class="cfg-kv__value">{{ detailTarget.productName ?? '—' }} / {{ detailTarget.batchNo ?? '—' }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">让步数量</span>
          <span class="cfg-kv__value">{{ formatQty(detailTarget.qty) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">偏离程度</span>
          <span class="cfg-kv__value">{{ severityDict()[detailTarget.severity] ?? detailTarget.severity }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">折让金额</span>
          <span class="cfg-kv__value">{{ toNumber(detailTarget.discountAmount).toFixed(2) }} 元</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">有效期至</span>
          <span class="cfg-kv__value">{{ formatDateTime(detailTarget.validUntil) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">已放行</span>
          <span class="cfg-kv__value">{{ formatQty(detailTarget.releasedQty) }}</span>
        </div>
      </div>

      <div class="qc-section-title">缺陷描述</div>
      <div class="cfg-muted">{{ detailTarget.defectDesc ?? '—' }}</div>

      <div class="qc-section-title">技术评审</div>
      <div class="cfg-row"><span>评审人</span><span>{{ detailTarget.techUserName ?? '—' }}</span></div>
      <div class="cfg-row"><span>评审意见</span><span>{{ detailTarget.techComment ?? '—' }}</span></div>
      <div class="cfg-row"><span>评审时间</span><span>{{ formatDateTime(detailTarget.techAt) }}</span></div>

      <div class="qc-section-title">客户确认</div>
      <div class="cfg-row"><span>客户联系人</span><span>{{ detailTarget.customerContact ?? '—' }}</span></div>
      <div class="cfg-row"><span>确认意见</span><span>{{ detailTarget.customerComment ?? '—' }}</span></div>
      <div class="cfg-row"><span>确认时间</span><span>{{ formatDateTime(detailTarget.customerAt) }}</span></div>

      <div class="qc-section-title">可执行动作</div>
      <div class="cfg-inline" style="flex-wrap: wrap; gap: 6px">
        <CfgButton
          v-for="event in detailTarget.allowedEvents ?? []"
          :key="event"
          :variant="eventMeta(detailTarget, event).tone === 'danger' ? 'danger' : 'secondary'"
          size="sm"
          @click="openAction(detailTarget, event)"
        >
          {{ eventMeta(detailTarget, event).label }}
        </CfgButton>
        <span v-if="!(detailTarget.allowedEvents ?? []).length" class="cfg-muted">当前状态无可用动作</span>
      </div>
    </div>
  </AppDrawer>

  <!-- 流转确认 -->
  <AppModal
    :open="actionOpen"
    :title="`${actionMeta.label} · ${actionTarget?.concessionNo ?? ''}`"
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
        :label="actionMeta.label.includes('驳回') || actionMeta.label.includes('拒绝') ? '驳回原因' : '技术评估意见'"
        required
      >
        <textarea v-model="actionComment" class="cfg-input" rows="3" placeholder="记录判断依据，便于追溯" />
      </CfgField>
      <CfgField v-else label="说明" hint="选填">
        <textarea v-model="actionComment" class="cfg-input" rows="2" placeholder="补充说明（选填）" />
      </CfgField>
      <template v-if="actionMeta.needCustomer">
        <CfgField label="客户联系人">
          <input v-model="actionContact" class="cfg-input" placeholder="如：张工 / 采购部" />
        </CfgField>
      </template>
      <template v-if="actionEvent === 'APPROVE' && actionTarget?.status === 'PENDING_TECH'">
        <CfgField label="折让金额（元）" hint="技术评审可在此调整总折让">
          <input v-model="actionDiscount" class="cfg-input" type="number" min="0" step="0.01" />
        </CfgField>
        <CfgField label="有效期至" hint="留空默认 30 天">
          <input v-model="actionValidUntil" class="cfg-input" type="datetime-local" />
        </CfgField>
      </template>
    </div>
  </AppModal>

  <!-- 新建 -->
  <AppDrawer
    :open="createOpen"
    title="新建让步接收单"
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
      <div class="qc-grid">
        <CfgField label="来源" hint="按检验环节归口">
          <select v-model="createForm.source" class="cfg-select">
            <option v-for="item in SOURCE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="关联检验单 ID" hint="留空表示客户投诉等无检验单场景">
          <input v-model="createForm.inspectionId" class="cfg-input" type="number" min="1" step="1" />
        </CfgField>
        <CfgField label="产品">
          <select v-model="createForm.productId" class="cfg-select">
            <option value="">不指定</option>
            <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="批次号">
          <input v-model="createForm.batchNo" class="cfg-input" placeholder="如 B2405-001" />
        </CfgField>
        <CfgField label="让步数量" required>
          <input v-model="createForm.qty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="偏离程度">
          <select v-model="createForm.severity" class="cfg-select">
            <option v-for="item in SEVERITY_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="折让金额（元）" hint="每单位或合计，按企业口径">
          <input v-model="createForm.discountAmount" class="cfg-input" type="number" min="0" step="0.01" />
        </CfgField>
        <CfgField label="有效期至">
          <input v-model="createForm.validUntil" class="cfg-input" type="datetime-local" />
        </CfgField>
      </div>
      <CfgField label="缺陷描述" required>
        <textarea v-model="createForm.defectDesc" class="cfg-input" rows="3" placeholder="描述超出标准的项目与实测值" />
      </CfgField>
      <CfgField label="客户联系人" hint="客户确认环节使用">
        <input v-model="createForm.customerContact" class="cfg-input" placeholder="如：张工 / 采购部" />
      </CfgField>
      <CfgField label="备注">
        <textarea v-model="createForm.note" class="cfg-input" rows="2" placeholder="补充说明（选填）" />
      </CfgField>
    </div>
  </AppDrawer>
</template>
