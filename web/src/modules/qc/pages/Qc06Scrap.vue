<script setup lang="ts">
/**
 * QC-06 报废单（MF-032 / QM-020）。
 *
 * 报废单是独立可审计单据：`草稿 → 待审批 → 已批准 → 已出库`，驳回后可再提交。
 * 所有动作按钮都由后端返回的 `allowedEvents` 驱动，前端不重复实现状态机；
 * 三条后端硬规则在这里直接体现为交互约束：
 * - 只有「已批准」能出库，且出库只发生一次；
 * - 申请人不能自批（后端 40302），页面把本人申请的单据批准按钮置灰并给出原因；
 * - 「待审批」不能撤销，只能撤回。
 *
 * 已批准 / 已出库的单据计入质量成本基数（`costAmount`），KPI 直接取后端汇总。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { defectItemApi, warehouseApi } from '@/services/masterDataApi'
import type { MasterOption } from '@/services/masterDataTypes'
import { masterApi } from '@/services/masterApi'
import type { ProductRow } from '@/services/masterTypes'
import { scrapApi } from '@/services/scrapApi'
import type {
  ScrapEvent,
  ScrapMeta,
  ScrapOrderRow,
  ScrapQuery,
  ScrapResponsibility,
  ScrapStats,
} from '@/services/scrapApi'
import { formatDateTime } from '@/services/sysApi'
import { formatMoney, formatQty } from '@/services/workOrderApi'
import { currentUser } from '@/stores/session'
import type { StatusTone, TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'

const store = useAppStore()

const STATUS_TONES: Record<string, StatusTone> = {
  DRAFT: 'idle',
  PENDING: 'warning',
  APPROVED: 'running',
  REJECTED: 'delay',
  EXECUTED: 'done',
  CANCELLED: 'neutral',
}

const EVENT_LABELS: Record<ScrapEvent, string> = {
  SUBMIT: '提交审批',
  WITHDRAW: '撤回',
  APPROVE: '批准',
  REJECT: '驳回',
  EXECUTE: '执行出库',
  CANCEL: '撤销',
  DELETE: '删除',
}

const EMPTY_STATS: ScrapStats = {
  byStatus: {},
  statusLabels: {},
  totalCount: 0,
  totalQty: 0,
  costAmount: 0,
}

const page = ref(1)
const pageSize = ref(20)
const acting = ref(0)

const filters = reactive({
  keyword: '',
  status: '',
  responsibility: '',
  dateFrom: '',
  dateTo: '',
})

function query(): ScrapQuery {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: (filters.status || undefined) as ScrapQuery['status'],
    responsibility: (filters.responsibility || undefined) as ScrapQuery['responsibility'],
    dateFrom: filters.dateFrom || undefined,
    dateTo: filters.dateTo || undefined,
  }
}

const meta = useAsyncData<ScrapMeta>(
  () => scrapApi.meta(),
  { status: {}, responsibility: {}, scrapNoRule: '' },
)

const list = useAsyncData(
  () => scrapApi.list(query()),
  { list: [] as ScrapOrderRow[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const stats = useAsyncData<ScrapStats>(
  () => scrapApi.stats({ dateFrom: filters.dateFrom || undefined, dateTo: filters.dateTo || undefined }),
  EMPTY_STATS,
)

const rows = computed(() => list.data.value.list)

const columns: TableColumn[] = [
  { key: 'scrapNo', title: '报废单号 / 产品', minWidth: 220 },
  { key: 'qty', title: '数量 / 金额', width: 150 },
  { key: 'responsibility', title: '责任归属', width: 108 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'applyName', title: '申请人', width: 100 },
  { key: 'createdAt', title: '申请时间', width: 160 },
  { key: 'ops', title: '操作', width: 268, fixed: 'right' },
]

const bucket = (status: string): { count: number; qty: number; amount: number } =>
  stats.data.value.byStatus?.[status] ?? { count: 0, qty: 0, amount: 0 }

const pendingCount = computed(() => bucket('PENDING').count)
const approvedCount = computed(() => bucket('APPROVED').count)
const executedCount = computed(() => bucket('EXECUTED').count)

async function reloadAll(): Promise<void> {
  await Promise.all([list.reload(), stats.reload()])
}

async function search(): Promise<void> {
  page.value = 1
  await list.reload()
}

async function resetFilters(): Promise<void> {
  filters.keyword = ''
  filters.status = ''
  filters.responsibility = ''
  filters.dateFrom = ''
  filters.dateTo = ''
  await search()
}

function changePage(next: number): void {
  page.value = next
  void list.reload()
}

function changePageSize(next: number): void {
  pageSize.value = next
  page.value = 1
  void list.reload()
}

function statusText(row: ScrapOrderRow): string {
  return row.statusLabel ?? meta.data.value.status?.[row.status] ?? row.status
}

function can(row: ScrapOrderRow, event: ScrapEvent): boolean {
  return (row.allowedEvents ?? []).includes(event)
}

/** 当前登录用户 id，用于判断「本人申请」 */
const myUserId = computed(() => Number(currentUser.value?.id ?? 0))

/** 申请人不能自批（后端 40302），这里提前拦下来，按钮可以置灰而不是凭空消失 */
function isSelfApplied(row: { applyUserId?: number | null; createdBy?: number | null }): boolean {
  const applicant = Number(row.applyUserId ?? row.createdBy ?? 0)
  return applicant > 0 && applicant === myUserId.value
}

/* ------------------------------------------------------------------ 新建 */
const createOpen = ref(false)
const createSaving = ref(false)
const productKeyword = ref('')
const productOptions = ref<ProductRow[]>([])
const productSearching = ref(false)
const warehouseOptions = ref<MasterOption[]>([])
const defectOptions = ref<MasterOption[]>([])
const currentProduct = computed(
  () => productOptions.value.find((item) => item.id === createForm.productId) ?? null,
)

const createForm = reactive({
  productId: 0,
  qty: '',
  unitCost: '',
  warehouseId: 0,
  defectItemId: 0,
  batchNo: '',
  responsibility: 'SELF' as ScrapResponsibility,
  reason: '',
})

const responsibilityOptions = computed(() =>
  Object.entries(meta.data.value.responsibility ?? {}).map(([value, label]) => ({ value, label })),
)

async function searchProducts(): Promise<void> {
  productSearching.value = true
  try {
    const result = await masterApi.products({ keyword: productKeyword.value || undefined, pageSize: 20 })
    productOptions.value = result.list
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    productSearching.value = false
  }
}

async function openCreate(): Promise<void> {
  createForm.productId = 0
  createForm.qty = ''
  createForm.unitCost = ''
  createForm.warehouseId = 0
  createForm.defectItemId = 0
  createForm.batchNo = ''
  createForm.responsibility = 'SELF'
  createForm.reason = ''
  productKeyword.value = ''
  productOptions.value = []
  createOpen.value = true
  void searchProducts()
  if (!warehouseOptions.value.length) {
    try {
      warehouseOptions.value = await warehouseApi.options()
    } catch (err) {
      store.notify(errorMessage(err), 'error')
    }
  }
  if (!defectOptions.value.length) {
    try {
      defectOptions.value = await defectItemApi.options()
    } catch (err) {
      store.notify(errorMessage(err), 'error')
    }
  }
}

async function submitCreate(): Promise<void> {
  if (!createForm.productId) {
    store.notify('请选择报废产品', 'warning')
    return
  }
  if (!(Number(createForm.qty) > 0)) {
    store.notify('报废数量必须大于 0', 'warning')
    return
  }
  createSaving.value = true
  try {
    const created = await scrapApi.create({
      productId: createForm.productId,
      qty: Number(createForm.qty),
      unitCost: createForm.unitCost ? Number(createForm.unitCost) : undefined,
      warehouseId: createForm.warehouseId || undefined,
      defectItemId: createForm.defectItemId || undefined,
      batchNo: createForm.batchNo.trim() || undefined,
      responsibility: createForm.responsibility,
      reason: createForm.reason.trim() || undefined,
    })
    createOpen.value = false
    store.notify(`报废单 ${created.scrapNo} 已创建（草稿）`, 'success')
    await reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    createSaving.value = false
  }
}

/* ------------------------------------------------------------------ 状态流转 */
const reasonOpen = ref(false)
const reasonMode = ref<'REJECT' | 'CANCEL'>('REJECT')
const reasonText = ref('')
const reasonTarget = ref<ScrapOrderRow | null>(null)

function openReason(row: ScrapOrderRow, mode: 'REJECT' | 'CANCEL'): void {
  reasonTarget.value = row
  reasonMode.value = mode
  reasonText.value = ''
  reasonOpen.value = true
}

async function submitReason(): Promise<void> {
  const row = reasonTarget.value
  if (!row) return
  if (!reasonText.value.trim()) {
    store.notify(reasonMode.value === 'REJECT' ? '驳回原因必填' : '请填写撤销原因', 'warning')
    return
  }
  acting.value = row.id
  try {
    if (reasonMode.value === 'REJECT') {
      await scrapApi.reject(row.id, reasonText.value.trim())
      store.notify('已驳回，申请人可修改后重新提交', 'success')
    } else {
      await scrapApi.cancel(row.id, reasonText.value.trim())
      store.notify('报废单已撤销', 'success')
    }
    reasonOpen.value = false
    await reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

async function runEvent(row: ScrapOrderRow, event: ScrapEvent): Promise<void> {
  if (event === 'REJECT' || event === 'CANCEL') {
    openReason(row, event)
    return
  }
  if (event === 'DELETE') {
    deleteTarget.value = row
    deleteOpen.value = true
    return
  }
  const calls: Record<string, () => Promise<unknown>> = {
    SUBMIT: () => scrapApi.submit(row.id),
    WITHDRAW: () => scrapApi.withdraw(row.id),
    APPROVE: () => scrapApi.approve(row.id),
    EXECUTE: () => scrapApi.execute(row.id),
  }
  const run = calls[event]
  if (!run) return
  acting.value = row.id
  try {
    await run()
    store.notify(`${row.scrapNo} ${EVENT_LABELS[event]}成功`, 'success')
    if (detailOpen.value) detailOpen.value = false
    await reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

const deleteOpen = ref(false)
const deleteTarget = ref<ScrapOrderRow | null>(null)

async function submitDelete(): Promise<void> {
  const row = deleteTarget.value
  if (!row) return
  acting.value = row.id
  try {
    await scrapApi.remove(row.id)
    deleteOpen.value = false
    if (detailOpen.value) detailOpen.value = false
    store.notify(`${row.scrapNo} 已删除`, 'success')
    await reloadAll()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detailLoading = ref(false)
const detail = ref<ScrapOrderRow | null>(null)

async function openDetail(row: Record<string, unknown>): Promise<void> {
  const id = Number(row.id)
  if (!Number.isFinite(id) || id <= 0) return
  detail.value = null
  detailOpen.value = true
  detailLoading.value = true
  try {
    detail.value = await scrapApi.detail(id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    detailOpen.value = false
  } finally {
    detailLoading.value = false
  }
}

onMounted(async () => {
  await Promise.all([meta.reload(), reloadAll()])
})
</script>

<template>
  <CfgLayout
    page-id="QC-06"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="待审批" :value="pendingCount" tone="warn" />
      <QcKpi label="已批准" :value="approvedCount" tone="brand" />
      <QcKpi label="已出库" :value="executedCount" />
      <QcKpi label="报废损失" :value="formatMoney(stats.data.value.costAmount)" tone="danger" />
      <QcKpi label="单据总数" :value="stats.data.value.totalCount" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建报废单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="单号 / 产品 / 批次号">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="回车查询"
                @keyup.enter="search"
              />
            </CfgField>
            <CfgField label="单据状态">
              <select v-model="filters.status" class="cfg-select" @change="search">
                <option value="">全部状态</option>
                <option v-for="(label, code) in meta.data.value.status" :key="code" :value="code">
                  {{ label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="责任归属">
              <select v-model="filters.responsibility" class="cfg-select" @change="search">
                <option value="">不限</option>
                <option v-for="item in responsibilityOptions" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="申请日期">
              <div class="cfg-stack">
                <input v-model="filters.dateFrom" class="cfg-input" type="date" @change="search" />
                <input v-model="filters.dateTo" class="cfg-input" type="date" @change="search" />
              </div>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="soft" icon="filter" @click="search">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">审批规则</div>
        <div class="cfg-panel__body">
          <ul class="qc-tips">
            <li>草稿提交后进入待审批，待审批只能撤回，不能撤销。</li>
            <li>申请人不能审批自己的单据（后端返回 40302）。</li>
            <li>已批准才能执行报废出库，出库只发生一次。</li>
            <li>已批准 / 已出库的报废金额计入质量成本基数。</li>
          </ul>
        </div>
      </div>
    </template>

    <div class="qc-toolbar">
      <div class="qc-toolbar__info">
        共 <b>{{ list.data.value.total }}</b> 张报废单
        <span class="cfg-muted">· 单号规则 {{ meta.data.value.scrapNoRule }}</span>
      </div>
    </div>

    <AppTable
      :rows="rows"
      :columns="columns"
      row-key="id"
      :loading="list.loading.value"
      :empty="{ type: 'default', title: '还没有报废单', description: '发现不良品时可在这里登记报废并走审批' }"
      @row-click="openDetail"
    >
      <template #cell-scrapNo="{ row }">
        <div class="qc-cell-main">{{ row.scrapNo }}</div>
        <div class="qc-cell-sub">
          {{ row.productName ?? '—' }}
          <span v-if="row.batchNo" class="qc-mini">批次 {{ row.batchNo }}</span>
        </div>
      </template>

      <template #cell-qty="{ row }">
        <div class="qc-cell-main">{{ formatQty(row.qty) }} {{ row.unitName ?? '' }}</div>
        <div class="qc-cell-sub">{{ row.amount ?? '—' }}</div>
      </template>

      <template #cell-responsibility="{ row }">
        <span :class="row.responsibilityLabel ? '' : 'cfg-muted'">
          {{ row.responsibilityLabel ?? '—' }}
        </span>
      </template>

      <template #cell-status="{ row }">
        <AppTag :tone="STATUS_TONES[row.status] ?? 'neutral'">{{ statusText(row) }}</AppTag>
      </template>

      <template #cell-applyName="{ row }">
        {{ row.applyName ?? '—' }}
      </template>

      <template #cell-createdAt="{ row }">
        <span class="cfg-muted">{{ row.createdAt ? formatDateTime(row.createdAt) : '—' }}</span>
      </template>

      <template #cell-ops="{ row }">
        <div class="cfg-ops">
          <CfgButton
            v-if="can(row, 'SUBMIT')"
            size="sm"
            variant="primary"
            icon="check"
            :loading="acting === row.id"
            @click.stop="runEvent(row, 'SUBMIT')"
          >
            提交
          </CfgButton>
          <CfgButton
            v-if="can(row, 'WITHDRAW')"
            size="sm"
            variant="soft"
            icon="reset"
            @click.stop="runEvent(row, 'WITHDRAW')"
          >
            撤回
          </CfgButton>
          <CfgButton
            v-if="can(row, 'APPROVE')"
            size="sm"
            variant="primary"
            icon="check"
            :loading="acting === row.id"
            :disabled="isSelfApplied(row)"
            :title="isSelfApplied(row) ? '申请人不能审批自己的报废单，请让其他审批人处理' : ''"
            @click.stop="runEvent(row, 'APPROVE')"
          >
            批准
          </CfgButton>
          <CfgButton
            v-if="can(row, 'REJECT')"
            size="sm"
            variant="soft"
            icon="close"
            @click.stop="runEvent(row, 'REJECT')"
          >
            驳回
          </CfgButton>
          <CfgButton
            v-if="can(row, 'EXECUTE')"
            size="sm"
            variant="danger"
            icon="box"
            :loading="acting === row.id"
            @click.stop="runEvent(row, 'EXECUTE')"
          >
            出库
          </CfgButton>
          <CfgButton
            v-if="can(row, 'CANCEL')"
            size="sm"
            variant="ghost"
            icon="power"
            @click.stop="runEvent(row, 'CANCEL')"
          >
            撤销
          </CfgButton>
          <CfgButton
            v-if="can(row, 'DELETE')"
            size="sm"
            variant="ghost"
            icon="trash"
            @click.stop="runEvent(row, 'DELETE')"
          >
            删除
          </CfgButton>
          <CfgButton size="sm" variant="ghost" icon="file" @click.stop="openDetail(row)">
            详情
          </CfgButton>
        </div>
      </template>
    </AppTable>

    <div class="qc-pager">
      <AppPagination
        :page="page"
        :page-size="pageSize"
        :total="list.data.value.total"
        @update:page="changePage"
        @update:page-size="changePageSize"
      />
    </div>

    <!-- 新建报废单 -->
    <AppModal
      :open="createOpen"
      title="新建报废单"
      :width="720"
      :loading="createSaving"
      confirm-text="保存草稿"
      @close="createOpen = false"
      @confirm="submitCreate"
    >
      <div class="qc-grid qc-grid--3">
        <div class="qc-grid__full">
          <CfgField label="报废产品" required>
            <div class="cfg-inline">
              <input
                v-model="productKeyword"
                class="cfg-input"
                type="search"
                placeholder="输入产品编码/名称后回车"
                @keyup.enter="searchProducts"
              />
              <CfgButton variant="soft" icon="filter" :loading="productSearching" @click="searchProducts">
                搜索
              </CfgButton>
            </div>
          </CfgField>
          <div v-if="productOptions.length" class="qc-product-list">
            <button
              v-for="item in productOptions"
              :key="item.id"
              type="button"
              class="qc-product"
              :class="{ 'is-active': createForm.productId === item.id }"
              @click="createForm.productId = item.id"
            >
              <span class="qc-product__code">{{ item.code }}</span>
              <span class="qc-product__name">{{ item.name }}</span>
            </button>
          </div>
          <div v-if="currentProduct" class="qc-picked">
            已选：<b>{{ currentProduct.code }}</b> {{ currentProduct.name }}
          </div>
        </div>

        <CfgField label="报废数量" required>
          <input v-model="createForm.qty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="单位成本" hint="留空取产品标准成本">
          <input v-model="createForm.unitCost" class="cfg-input" type="number" min="0" step="0.01" />
        </CfgField>
        <CfgField label="责任归属">
          <select v-model="createForm.responsibility" class="cfg-select">
            <option v-for="item in responsibilityOptions" :key="item.value" :value="item.value">
              {{ item.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="报废仓库" hint="留空取默认仓">
          <select v-model.number="createForm.warehouseId" class="cfg-select">
            <option :value="0">默认仓</option>
            <option v-for="item in warehouseOptions" :key="item.id" :value="item.id">
              {{ item.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="不良项">
          <select v-model.number="createForm.defectItemId" class="cfg-select">
            <option :value="0">不指定</option>
            <option v-for="item in defectOptions" :key="item.id" :value="item.id">
              {{ item.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="批次号">
          <input v-model="createForm.batchNo" class="cfg-input" placeholder="可留空" />
        </CfgField>
        <div class="qc-grid__full">
          <CfgField label="报废原因">
            <textarea v-model="createForm.reason" class="cfg-input" rows="3" placeholder="描述不良现象、发现环节等" />
          </CfgField>
        </div>
      </div>
    </AppModal>

    <!-- 驳回 / 撤销原因 -->
    <AppModal
      :open="reasonOpen"
      :title="reasonMode === 'REJECT' ? '驳回报废单' : '撤销报废单'"
      :width="480"
      :loading="!!acting"
      :confirm-variant="reasonMode === 'REJECT' ? 'primary' : 'danger'"
      :confirm-text="reasonMode === 'REJECT' ? '确认驳回' : '确认撤销'"
      @close="reasonOpen = false"
      @confirm="submitReason"
    >
      <div class="cfg-stack">
        <div class="qc-brief">
          {{ reasonTarget?.scrapNo }} · {{ reasonTarget?.productName ?? '—' }} ·
          {{ formatQty(reasonTarget?.qty) }} {{ reasonTarget?.unitName ?? '' }}
        </div>
        <CfgField :label="reasonMode === 'REJECT' ? '驳回原因' : '撤销原因'" required>
          <textarea
            v-model="reasonText"
            class="cfg-input"
            rows="3"
            :placeholder="reasonMode === 'REJECT' ? '驳回后申请人可修改并重新提交' : '撤销后单据不再流转'"
          />
        </CfgField>
      </div>
    </AppModal>

    <!-- 删除确认 -->
    <AppModal
      :open="deleteOpen"
      title="删除报废单"
      :width="480"
      :loading="!!acting"
      confirm-variant="danger"
      confirm-text="确认删除"
      @close="deleteOpen = false"
      @confirm="submitDelete"
    >
      <div class="cfg-stack">
        <div class="qc-brief">
          {{ deleteTarget?.scrapNo }} · {{ deleteTarget?.productName ?? '—' }} ·
          {{ formatQty(deleteTarget?.qty) }} {{ deleteTarget?.unitName ?? '' }}
        </div>
        <p class="cfg-muted">只有草稿状态的报废单可以删除，删除后不可恢复。</p>
      </div>
    </AppModal>

    <!-- 详情 -->
    <AppDrawer :open="detailOpen" title="报废单详情" :width="640" @close="detailOpen = false">
      <div v-if="detailLoading" class="cfg-muted">加载中…</div>
      <div v-else-if="detail" class="cfg-stack">
        <div class="qc-detail-head">
          <div>
            <div class="qc-detail-no">{{ detail.scrapNo }}</div>
            <div class="qc-cell-sub">{{ detail.productName ?? '—' }}</div>
          </div>
          <AppTag :tone="STATUS_TONES[detail.status] ?? 'neutral'">{{ statusText(detail) }}</AppTag>
        </div>

        <div class="qc-kv-list">
          <div><span>报废数量</span><b>{{ formatQty(detail.qty) }} {{ detail.unitName ?? '' }}</b></div>
          <div><span>单位成本</span><b>{{ formatMoney(detail.unitCost) }}</b></div>
          <div><span>报废金额</span><b>{{ formatMoney(detail.amount) }}</b></div>
          <div><span>责任归属</span><b>{{ detail.responsibilityLabel ?? '—' }}</b></div>
          <div><span>不良项</span><b>{{ detail.defectItemName ?? '—' }}</b></div>
          <div><span>批次号</span><b>{{ detail.batchNo ?? '—' }}</b></div>
          <div><span>报废仓库</span><b>{{ detail.warehouseName ?? '—' }}</b></div>
          <div><span>关联工单</span><b>{{ detail.woNo ?? '—' }}</b></div>
          <div><span>申请人</span><b>{{ detail.applyName ?? '—' }}</b></div>
          <div><span>审批人</span><b>{{ detail.approvedName ?? '—' }}</b></div>
          <div><span>审批时间</span><b>{{ detail.approvedAt ? formatDateTime(detail.approvedAt) : '—' }}</b></div>
          <div><span>出库时间</span><b>{{ detail.executedAt ? formatDateTime(detail.executedAt) : '—' }}</b></div>
          <div><span>出库单号</span><b>{{ detail.stockOrderNo ?? '—' }}</b></div>
        </div>

        <CfgField v-if="detail.reason" label="报废原因">
          <div class="qc-text-block">{{ detail.reason }}</div>
        </CfgField>
        <CfgField v-if="detail.rejectReason" label="驳回原因">
          <div class="qc-text-block qc-text-block--warn">{{ detail.rejectReason }}</div>
        </CfgField>
        <CfgField v-if="detail.cancelReason" label="撤销原因">
          <div class="qc-text-block">{{ detail.cancelReason }}</div>
        </CfgField>

        <div v-if="detail.allowedEvents?.length" class="qc-detail-ops">
          <CfgButton
            v-for="event in detail.allowedEvents"
            :key="event"
            size="sm"
            :variant="event === 'EXECUTE' || event === 'DELETE' ? 'danger' : event === 'APPROVE' || event === 'SUBMIT' ? 'primary' : 'soft'"
            :loading="acting === detail.id"
            :disabled="event === 'APPROVE' && isSelfApplied(detail)"
            :title="event === 'APPROVE' && isSelfApplied(detail) ? '申请人不能审批自己的报废单，请让其他审批人处理' : ''"
            @click="runEvent(detail, event)"
          >
            {{ EVENT_LABELS[event] }}
          </CfgButton>
        </div>
      </div>
    </AppDrawer>
  </CfgLayout>
</template>

<style scoped>
.qc-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--sp-2) var(--sp-3);
  margin-bottom: var(--sp-2);
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  font-size: var(--fs-13);
  color: var(--text-2);
}
.qc-pager { display: flex; justify-content: flex-end; padding: var(--sp-3) 0; }
.qc-cell-main { font-weight: 600; }
.qc-cell-sub { font-size: var(--fs-12); color: var(--text-3); }
.qc-mini {
  margin-left: var(--sp-2);
  padding: 0 4px;
  font-size: var(--fs-10);
  background: var(--fill-2);
  border-radius: var(--r-xs);
}
.qc-tips {
  margin: 0;
  padding-left: 1.1em;
  font-size: var(--fs-12);
  line-height: 1.7;
  color: var(--text-3);
}
.qc-product-list {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  margin: var(--sp-2) 0;
  max-height: 160px;
  overflow-y: auto;
}
.qc-product {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  background: var(--surface);
  font-size: var(--fs-12);
  color: var(--text-2);
  cursor: pointer;
}
.qc-product.is-active {
  border-color: var(--brand-500);
  background: var(--brand-50);
  color: var(--brand-ink);
}
.qc-product__code { font-family: ui-monospace, monospace; color: var(--text-3); }
.qc-picked { font-size: var(--fs-12); color: var(--brand-ink); }
.qc-brief {
  padding: var(--sp-2) var(--sp-3);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-13);
}
.qc-detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding-bottom: var(--sp-2);
  border-bottom: 1px solid var(--line);
}
.qc-detail-no { font-size: var(--fs-16); font-weight: 700; }
.qc-kv-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-2) var(--sp-3);
  font-size: var(--fs-13);
}
.qc-kv-list > div { display: flex; flex-direction: column; gap: 2px; }
.qc-kv-list span { color: var(--text-3); font-size: var(--fs-12); }
.qc-text-block {
  padding: var(--sp-2);
  background: var(--fill-2);
  border-radius: var(--r-sm);
  font-size: var(--fs-13);
  line-height: 1.6;
  white-space: pre-wrap;
}
.qc-text-block--warn { color: var(--danger); }
.qc-detail-ops { display: flex; flex-wrap: wrap; gap: var(--sp-2); }
</style>
