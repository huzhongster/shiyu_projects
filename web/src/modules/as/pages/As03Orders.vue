<script setup lang="ts">
/**
 * AS-03 售后工单：退货 / 换货 / 维修 / 补发 / 上门 / 索赔的审批与执行。
 *
 * 状态机由后端 `AFTER_SALES` 推导（DRAFT→SUBMITTED→APPROVED→PROCESSING→COMPLETED
 * →CLOSED），页面只渲染 `allowedEvents`；退货单完工时可勾选同步生成销售退货单。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { customerApi } from '@/services/masterDataApi'
import { masterApi } from '@/services/masterApi'
import {
  afterSalesApi,
  optionDict,
  toNumber,
  type AfterSalesOrderRow,
  type AsMeta,
  type ComplaintRow,
  type CostRow,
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
type OrderDetail = AfterSalesOrderRow & {
  allowedEvents?: string[]
  costs?: CostRow[]
  costSummary?: { total: number; byType: Record<string, number>; byBearer: Record<string, number>; count: number }
  complaint?: ComplaintRow | null
}

const EVENT_LABELS: Record<string, string> = {
  SUBMIT: '提交审批',
  APPROVE: '审批通过',
  REJECT: '驳回',
  WITHDRAW: '撤回',
  START: '开始处理',
  COMPLETE: '完成',
  CLOSE: '关闭',
  REOPEN: '重新打开',
  CANCEL: '取消',
}

const ORDER_STATUS_LABELS: Record<string, string> = {
  DRAFT: '草稿',
  SUBMITTED: '已提交',
  REJECTED: '已驳回',
  APPROVED: '已审批',
  PROCESSING: '处理中',
  COMPLETED: '已完成',
  CLOSED: '已关闭',
  CANCELLED: '已取消',
}

const meta = ref<AsMeta | null>(null)
const rows = ref<AfterSalesOrderRow[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const page = reactive({ page: 1, pageSize: 20, total: 0 })
const counts = reactive({ submitted: 0, processing: 0, completed: 0, closed: 0 })

const filters = reactive({ keyword: '', type: '', status: '', linkType: '' })

const typeDict = computed(() => optionDict(meta.value?.orderTypes))
const statusDict = computed(() => ({ ...ORDER_STATUS_LABELS, ...(meta.value?.orderStatusLabels ?? {}) }))
const statusOptions = computed(() => Object.entries(statusDict.value))
const linkTypeOptions = [
  { value: 'NONE', label: '无关联' },
  { value: 'SHIPMENT', label: '发货单' },
  { value: 'SALES_RETURN', label: '销售退货单' },
]

const kpis = computed(() => [
  { label: '工单总数', value: page.total, tone: 'brand' as const },
  { label: '待审批', value: counts.submitted, tone: 'warn' as const },
  { label: '处理中', value: counts.processing, tone: 'default' as const },
  { label: '已完成', value: counts.completed, tone: 'default' as const },
  { label: '已关闭', value: counts.closed, tone: 'default' as const },
])

function fmt(value: unknown): string {
  return String(value ?? '').replace('T', ' ').slice(0, 16) || '—'
}

function statusLabel(code: unknown): string {
  return statusDict.value[String(code ?? '')] ?? String(code ?? '—')
}

/* ------------------------------------------------------------------ 列表 */
async function reload(): Promise<void> {
  loading.value = true
  try {
    const base = {
      keyword: filters.keyword || undefined,
      type: filters.type || undefined,
      status: filters.status || undefined,
      linkType: filters.linkType || undefined,
    }
    const [data, submitted, processing, completed, closed] = await Promise.all([
      afterSalesApi.orders({ ...base, page: page.page, pageSize: page.pageSize }),
      afterSalesApi.orders({ ...base, status: 'SUBMITTED', page: 1, pageSize: 1 }),
      afterSalesApi.orders({ ...base, status: 'PROCESSING', page: 1, pageSize: 1 }),
      afterSalesApi.orders({ ...base, status: 'COMPLETED', page: 1, pageSize: 1 }),
      afterSalesApi.orders({ ...base, status: 'CLOSED', page: 1, pageSize: 1 }),
    ])
    rows.value = data.list ?? []
    page.total = data.total ?? 0
    counts.submitted = submitted.total ?? 0
    counts.processing = processing.total ?? 0
    counts.completed = completed.total ?? 0
    counts.closed = closed.total ?? 0
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

const customerOptions = ref<Array<{ id: number; label: string }>>([])
const productOptions = ref<Array<{ id: number; label: string }>>([])
const complaintOptions = ref<ComplaintRow[]>([])

onMounted(async () => {
  try {
    meta.value = await afterSalesApi.meta()
  } catch (err) {
    error.value = errorMessage(err)
  }
  try {
    const [customers, products, complaints] = await Promise.all([
      customerApi.options('', 200),
      masterApi.products({ page: 1, pageSize: 100 }),
      afterSalesApi.complaints({ page: 1, pageSize: 100 }),
    ])
    customerOptions.value = customers.map((item) => ({ id: item.id, label: item.label }))
    productOptions.value = (products.list ?? []).map((item) => ({
      id: item.id,
      label: `${item.code ?? ''} ${item.name ?? ''}`.trim() || `#${item.id}`,
    }))
    complaintOptions.value = complaints.list ?? []
  } catch {
    /* 主数据不可用时仍可只填原因创建工单 */
  }
  await reload()
})

function search(): void {
  page.page = 1
  void reload()
}

const columns: TableColumn[] = [
  { key: 'asoNo', title: '售后单号', width: 152 },
  { key: 'complaintNo', title: '来源客诉', width: 140, emptyValue: '—' },
  { key: 'customerName', title: '客户', minWidth: 130, emptyValue: '—' },
  { key: 'productName', title: '产品', minWidth: 120, emptyValue: '—' },
  { key: 'type', title: '类型', width: 92, format: (v) => typeDict.value[String(v ?? '')] ?? '—' },
  { key: 'qty', title: '数量', width: 80, align: 'right', format: (v) => toNumber(v).toFixed(0) },
  { key: 'status', title: '状态', width: 100, format: (v) => statusLabel(v) },
  { key: 'serviceEngineer', title: '服务工程师', width: 116, emptyValue: '—' },
  { key: 'serviceDate', title: '服务日期', width: 116, emptyValue: '—' },
  { key: 'costAmount', title: '费用', width: 100, align: 'right', format: (v) => toNumber(v).toFixed(2) },
  { key: 'expectFinishAt', title: '期望完成', width: 150, format: (v) => fmt(v) },
]

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detail = ref<OrderDetail | null>(null)

async function openDetail(raw: Row): Promise<void> {
  const row = raw as unknown as AfterSalesOrderRow
  detailOpen.value = true
  detail.value = null
  try {
    detail.value = (await afterSalesApi.order(row.id)) as OrderDetail
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    detailOpen.value = false
  }
}

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  try {
    detail.value = (await afterSalesApi.order(detail.value.id)) as OrderDetail
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

const allowedEvents = computed(() => detail.value?.allowedEvents ?? [])
const isReturnOrder = computed(() => detail.value?.type === 'RETURN')

/* --------------------------------------------------------------- 动作弹窗 */
const actOpen = ref(false)
const actEvent = ref('SUBMIT')
const actForm = reactive({ note: '', createDocument: true })

function openAct(event: string): void {
  actEvent.value = event
  Object.assign(actForm, { note: '', createDocument: true })
  actOpen.value = true
}

async function submitAct(): Promise<void> {
  const row = detail.value
  if (!row) return
  if (actEvent.value === 'REJECT' && !actForm.note.trim()) {
    store.notify('驳回需填写原因', 'error')
    return
  }
  busy.value = true
  try {
    const body: Record<string, unknown> = { note: actForm.note || null }
    if (actEvent.value === 'COMPLETE' && isReturnOrder.value) body.createDocument = actForm.createDocument
    detail.value = (await afterSalesApi.actOrder(row.id, actEvent.value, body)) as OrderDetail
    store.notify(`已${EVENT_LABELS[actEvent.value] ?? actEvent.value}`, 'success')
    actOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const detailCosts = computed(() => detail.value?.costs ?? [])
const detailCostSummary = computed(() => {
  const summary = detail.value?.costSummary
  const types = optionDict(meta.value?.costTypes)
  return {
    total: toNumber(summary?.total),
    byType: Object.entries(summary?.byType ?? {}).map(([key, value]) => ({
      key,
      label: types[key] ?? key,
      value: toNumber(value),
    })),
  }
})

/* ------------------------------------------------------------------ 费用 */
const costOpen = ref(false)
const costForm = reactive({ costType: 'REPAIR', bearer: 'COMPANY', costTarget: 'ORDER', amount: '', note: '' })

function openCost(): void {
  Object.assign(costForm, { costType: 'REPAIR', bearer: 'COMPANY', costTarget: 'ORDER', amount: '', note: '' })
  costOpen.value = true
}

async function submitCost(): Promise<void> {
  if (!detail.value) return
  busy.value = true
  try {
    await afterSalesApi.createCost({
      asoId: detail.value.id,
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

/* ------------------------------------------------------------------ 新建 */
const createOpen = ref(false)
const createForm = reactive({
  type: 'REPAIR',
  complaintId: '',
  customerId: '',
  productId: '',
  qty: '1',
  reason: '',
  serviceContent: '',
  serviceEngineer: '',
  serviceDate: '',
  costAmount: '',
  expectFinishAt: '',
  note: '',
})

function openCreate(): void {
  Object.assign(createForm, {
    type: 'REPAIR',
    complaintId: '',
    customerId: '',
    productId: '',
    qty: '1',
    reason: '',
    serviceContent: '',
    serviceEngineer: '',
    serviceDate: '',
    costAmount: '',
    expectFinishAt: '',
    note: '',
  })
  createOpen.value = true
}

async function submitCreate(): Promise<void> {
  if (!createForm.reason.trim()) {
    store.notify('请填写售后原因', 'error')
    return
  }
  if (!createForm.complaintId && !createForm.customerId) {
    store.notify('请选择来源客诉或客户', 'error')
    return
  }
  busy.value = true
  try {
    const body: Record<string, unknown> = {
      type: createForm.type,
      reason: createForm.reason.trim(),
      qty: toNumber(createForm.qty),
      serviceContent: createForm.serviceContent || null,
      serviceEngineer: createForm.serviceEngineer || null,
      serviceDate: createForm.serviceDate || null,
      costAmount: createForm.costAmount === '' ? 0 : toNumber(createForm.costAmount),
      expectFinishAt: createForm.expectFinishAt || null,
      note: createForm.note || null,
    }
    if (createForm.complaintId) body.complaintId = Number(createForm.complaintId)
    if (createForm.customerId) body.customerId = Number(createForm.customerId)
    if (createForm.productId) body.productId = Number(createForm.productId)
    const created = await afterSalesApi.createOrder(body)
    store.notify(`售后工单 ${created.asoNo} 已创建`, 'success')
    createOpen.value = false
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <CfgLayout page-id="AS-03" :loading="loading" :error="error" @retry="reload">
    <template #head>
      <div class="as-toolbar">
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">关键词</span>
          <input
            v-model="filters.keyword"
            class="cfg-input"
            placeholder="单号 / 客户 / 产品 / 原因"
            data-testid="as-order-keyword"
            @keyup.enter="search"
          />
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">类型</span>
          <select v-model="filters.type" class="cfg-select" @change="search">
            <option value="">全部</option>
            <option v-for="item in meta?.orderTypes ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">状态</span>
          <select v-model="filters.status" class="cfg-select" @change="search">
            <option value="">全部</option>
            <option v-for="[value, label] in statusOptions" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">关联单据</span>
          <select v-model="filters.linkType" class="cfg-select" @change="search">
            <option value="">全部</option>
            <option v-for="item in linkTypeOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
      </div>
    </template>
    <template #head-actions>
      <div class="cfg-ops">
        <CfgButton variant="secondary" :loading="loading" @click="reload">刷新</CfgButton>
        <CfgButton variant="primary" @click="openCreate">新建售后工单</CfgButton>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="as-kpis">
        <QcKpi v-for="item in kpis" :key="item.label" :label="item.label" :value="item.value" :tone="item.tone" />
      </div>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">售后工单</span>
          <span class="cfg-muted">共 {{ page.total }} 条</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="rows"
            :columns="columns"
            row-key="id"
            :loading="loading"
            empty="暂无售后工单"
            testid="as-order-table"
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
      :title="detail ? `${detail.asoNo} · ${statusLabel(detail.status)}` : '售后工单'"
      :width="880"
      @close="detailOpen = false"
    >
      <div v-if="detail" class="cfg-stack">
        <div class="cfg-ops">
          <CfgButton
            v-for="event in allowedEvents"
            :key="event"
            size="sm"
            :variant="['APPROVE', 'COMPLETE', 'CLOSE'].includes(event) ? 'primary' : 'secondary'"
            :data-testid="`as-order-${event}`"
            @click="openAct(event)"
          >
            {{ EVENT_LABELS[event] ?? event }}
          </CfgButton>
        </div>

        <div class="as-detail-grid">
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">客户</div>
            <div class="as-detail-grid__value">{{ detail.customerName ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">产品 / 批次</div>
            <div class="as-detail-grid__value">{{ detail.productName ?? '—' }} / {{ detail.batchNo ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">售后类型</div>
            <div class="as-detail-grid__value">{{ detail.typeLabel ?? typeDict[detail.type] ?? detail.type }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">数量</div>
            <div class="as-detail-grid__value">{{ toNumber(detail.qty).toFixed(0) }} {{ detail.unitName ?? '' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">来源客诉</div>
            <div class="as-detail-grid__value">{{ detail.complaintNo ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">申请人</div>
            <div class="as-detail-grid__value">{{ detail.applicantName ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">服务工程师</div>
            <div class="as-detail-grid__value">{{ detail.serviceEngineer ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">期望完成</div>
            <div class="as-detail-grid__value">{{ fmt(detail.expectFinishAt) }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">关联单据</div>
            <div class="as-detail-grid__value">{{ detail.linkNo ?? '—' }}</div>
          </div>
          <div class="as-detail-grid__item">
            <div class="as-detail-grid__label">费用合计</div>
            <div class="as-detail-grid__value">{{ toNumber(detail.costAmount).toFixed(2) }}</div>
          </div>
        </div>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">售后原因与处理</span></header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div>{{ detail.reason ?? '—' }}</div>
              <div v-if="detail.serviceContent" class="cfg-muted">服务内容：{{ detail.serviceContent }}</div>
              <div v-if="detail.note" class="cfg-muted">备注：{{ detail.note }}</div>
              <div v-if="detail.approvedAt" class="cfg-muted">审批时间：{{ fmt(detail.approvedAt) }}</div>
              <div v-if="detail.finishedAt" class="cfg-muted">完成时间：{{ fmt(detail.finishedAt) }}</div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">售后费用</span>
            <CfgButton size="sm" variant="soft" @click="openCost">登记费用</CfgButton>
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div class="cfg-kv">
                <span class="cfg-kv__label">合计</span>
                <span class="cfg-kv__value">{{ detailCostSummary.total.toFixed(2) }}</span>
              </div>
              <div class="as-chips">
                <span v-for="item in detailCostSummary.byType" :key="item.key" class="as-chip">
                  {{ item.label }} {{ item.value.toFixed(2) }}
                </span>
              </div>
              <div v-if="!detailCosts.length" class="cfg-muted">暂无费用记录</div>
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
      </div>
    </AppDrawer>

    <AppModal
      :open="actOpen"
      :title="`${EVENT_LABELS[actEvent] ?? actEvent} · ${detail?.asoNo ?? ''}`"
      :width="720"
      :loading="busy"
      :show-footer="true"
      @close="actOpen = false"
      @confirm="submitAct"
    >
      <div class="cfg-stack">
        <div v-if="actEvent === 'COMPLETE' && isReturnOrder" class="as-hint">
          退货类型工单完工时可同步生成销售退货单；取消勾选则仅完工不建单。
        </div>
        <CfgField v-if="actEvent === 'COMPLETE' && isReturnOrder" label="生成销售退货单">
          <label class="cfg-inline">
            <input v-model="actForm.createDocument" type="checkbox" />
            完工时创建退货单
          </label>
        </CfgField>
        <CfgField label="备注" :required="actEvent === 'REJECT'" :hint="actEvent === 'REJECT' ? '驳回原因必填' : ''">
          <textarea v-model="actForm.note" class="cfg-textarea" rows="3" data-testid="as-order-act-note" />
        </CfgField>
      </div>
    </AppModal>

    <AppModal
      :open="costOpen"
      title="登记售后费用"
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

    <AppModal
      :open="createOpen"
      title="新建售后工单"
      :width="960"
      :loading="busy"
      :show-footer="true"
      @close="createOpen = false"
      @confirm="submitCreate"
    >
      <div class="cfg-stack">
        <div class="as-form">
          <CfgField label="售后类型" required>
            <select v-model="createForm.type" class="cfg-select" data-testid="as-order-type">
              <option v-for="item in meta?.orderTypes ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="来源客诉" hint="选中客诉后客户/产品自动带出，可不再选客户">
            <select v-model="createForm.complaintId" class="cfg-select">
              <option value="">不关联客诉</option>
              <option v-for="item in complaintOptions" :key="item.id" :value="String(item.id)">
                {{ item.complaintNo }} · {{ item.customerName ?? '' }}
              </option>
            </select>
          </CfgField>
          <CfgField label="客户">
            <select v-model="createForm.customerId" class="cfg-select" :disabled="!!createForm.complaintId">
              <option value="">请选择</option>
              <option v-for="item in customerOptions" :key="item.id" :value="String(item.id)">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="产品">
            <select v-model="createForm.productId" class="cfg-select" :disabled="!!createForm.complaintId">
              <option value="">请选择</option>
              <option v-for="item in productOptions" :key="item.id" :value="String(item.id)">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="数量">
            <input v-model="createForm.qty" class="cfg-input" type="number" min="0" step="1" />
          </CfgField>
          <CfgField label="服务工程师">
            <input v-model="createForm.serviceEngineer" class="cfg-input" />
          </CfgField>
          <CfgField label="服务日期">
            <input v-model="createForm.serviceDate" class="cfg-input" type="date" />
          </CfgField>
          <CfgField label="预计费用">
            <input v-model="createForm.costAmount" class="cfg-input" type="number" min="0" step="0.01" />
          </CfgField>
          <CfgField label="期望完成时间">
            <input v-model="createForm.expectFinishAt" class="cfg-input" type="datetime-local" />
          </CfgField>
        </div>
        <CfgField label="售后原因" required>
          <textarea v-model="createForm.reason" class="cfg-textarea" rows="2" data-testid="as-order-reason" />
        </CfgField>
        <CfgField label="服务内容">
          <textarea v-model="createForm.serviceContent" class="cfg-textarea" rows="2" />
        </CfgField>
        <CfgField label="备注">
          <input v-model="createForm.note" class="cfg-input" />
        </CfgField>
      </div>
    </AppModal>
  </CfgLayout>
</template>
