<script setup lang="ts">
/**
 * QC-03 检验记录
 *
 * 数据源：`GET /quality/inspections`、`GET /quality/inspections/templates`。
 * 记录以草稿（DRAFT）形式录入检验项，提交后归档（ARCHIVED）不可再改，
 * 作废必须填写原因。「合格数 = 抽样数 − 不良数」由前端联动并校验。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { fetchOptions, formatDateTime, formatQty, qualityApi } from '@/services/qualityApi'
import type { ApiOption } from '@/services/qualityApi'
import { qcAqlApi, toNumber } from '@/services/qcAqlApi'
import type { SamplingPreview } from '@/services/qcAqlApi'
import {
  INSPECTION_DISPOSAL,
  INSPECTION_RESULT,
  INSPECTION_RESULT_TONE,
  INSPECTION_STATUS,
  INSPECTION_STATUS_TONE,
  INSPECTION_TYPE,
  toOptions,
} from '@/services/qualityTypes'
import type { Inspection, InspectionItem, InspectionTemplate } from '@/services/qualityTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'

const store = useAppStore()
const router = useRouter()

const TYPE_OPTIONS = toOptions(INSPECTION_TYPE)
const RESULT_OPTIONS = toOptions(INSPECTION_RESULT)
const DISPOSAL_OPTIONS = toOptions(INSPECTION_DISPOSAL)
const STATUS_OPTIONS = toOptions(INSPECTION_STATUS)

/** AQL 抽样（QM-003）：与 `sampling.LEVELS` 保持一致的子集，够日常使用。 */
const SAMPLING_LEVELS = [
  { value: 'II', label: '水平 II（默认）' },
  { value: 'I', label: '水平 I（放宽）' },
  { value: 'III', label: '水平 III（加严）' },
  { value: 'FULL', label: '全检' },
]
/** 让步接收来源只认 IQC/FQC/OQC/REWORK/CUSTOMER，过程检验按完工检验归档。 */
const CONCESSION_SOURCE: Record<string, string> = { IQC: 'IQC', FQC: 'FQC', OQC: 'OQC', IPQC: 'FQC' }
const JUDGE_SOURCE_LABEL: Record<string, string> = {
  AUTO: '方案自动',
  MANUAL: '手工判定',
}

const filters = reactive({
  keyword: '',
  type: '',
  result: '',
  status: '',
})
const page = ref(1)
const pageSize = ref(20)

const products = ref<ApiOption[]>([])
const processes = ref<ApiOption[]>([])
const employees = ref<ApiOption[]>([])

const inspections = useAsyncData(
  () =>
    qualityApi.inspections({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      type: filters.type || undefined,
      result: filters.result || undefined,
      status: filters.status || undefined,
    }),
  { list: [] as Inspection[], total: 0, page: 1, pageSize: 20, totalPages: 1 },
)

const counts = useAsyncData(
  async () => {
    const [draft, archived, pass, fail] = await Promise.all([
      qualityApi.inspections({ page: 1, pageSize: 1, status: 'DRAFT' }),
      qualityApi.inspections({ page: 1, pageSize: 1, status: 'ARCHIVED' }),
      qualityApi.inspections({ page: 1, pageSize: 1, result: 'PASS' }),
      qualityApi.inspections({ page: 1, pageSize: 1, result: 'FAIL' }),
    ])
    return { draft: draft.total, archived: archived.total, pass: pass.total, fail: fail.total }
  },
  { draft: 0, archived: 0, pass: 0, fail: 0 },
)

const templates = useAsyncData<InspectionTemplate[]>(() => qualityApi.inspectionTemplates(), [])

const passRate = computed(() => {
  const total = counts.data.value.pass + counts.data.value.fail
  if (!total) return '—'
  return `${((counts.data.value.pass / total) * 100).toFixed(1)}%`
})

function reloadAll(): void {
  inspections.reload()
  counts.reload()
}

const columns: TableColumn[] = [
  { key: 'insNo', title: '检验单号', minWidth: 150, type: 'text' },
  { key: 'type', title: '类型', width: 96 },
  { key: 'source', title: '来源单据', minWidth: 140 },
  { key: 'productName', title: '产品', minWidth: 120 },
  { key: 'batchNo', title: '批次号', width: 120 },
  { key: 'lotSize', title: '批量', width: 88, align: 'right', type: 'number' },
  { key: 'sampleQty', title: '抽样', width: 72, align: 'right', type: 'number' },
  { key: 'defectQty', title: '不良', width: 72, align: 'right', type: 'number' },
  { key: 'qualifiedQty', title: '合格', width: 72, align: 'right', type: 'number' },
  { key: 'ac', title: 'Ac/Re', width: 88, align: 'right' },
  { key: 'result', title: '结论', width: 96 },
  { key: 'disposal', title: '处置', width: 92 },
  { key: 'inspectorName', title: '检验员', width: 90 },
  { key: 'judgementSource', title: '判定依据', width: 100 },
  { key: 'inspectedAt', title: '检验时间', width: 140 },
  { key: 'status', title: '状态', width: 92 },
  { key: 'ops', title: '操作', width: 240, fixed: 'right' },
]

function rows(): Record<string, unknown>[] {
  return inspections.data.value.list as unknown as Record<string, unknown>[]
}

/** 表格插槽的 row 为通用 Record，这里收敛成检验单类型。 */
function asInspection(row: unknown): Inspection {
  return row as Inspection
}

/* ------------------------------------------------------------------ 录入 */
const drawerOpen = ref(false)
const saving = ref(false)
const editing = ref<Inspection | null>(null)
const formError = ref('')

const form = reactive({
  type: 'IPQC',
  woNo: '',
  receiptNo: '',
  productId: '' as string | number,
  processId: '' as string | number,
  batchNo: '',
  sampleQty: 0 as number | string,
  defectQty: 0 as number | string,
  qualified: 0 as number | string,
  result: 'PASS',
  disposal: 'ACCEPT',
  dispositionNote: '',
  inspectorId: '' as string | number,
  inspectedAt: new Date().toISOString().slice(0, 16),
  templateId: '' as string | number,
  note: '',
  items: [] as InspectionItem[],
  /* ---- AQL 抽样（QM-003）---- */
  useSampling: false,
  lotSize: '' as number | string,
  samplingLevel: 'II',
  aql: 1.0 as number | string,
})

const qualifiedQty = computed(() => Math.max(0, Number(form.sampleQty || 0) - Number(form.defectQty || 0)))

/** 抽样试算结果：优先用后端算出的样本量与 Ac/Re，避免前端重复实现标准表。 */
const samplePreview = ref<SamplingPreview | null>(null)
const samplingBusy = ref(false)
const samplingError = ref('')

/** 按批量 + 水平 + AQL 试算，并回填抽样数量。 */
async function runSampling(): Promise<void> {
  samplingError.value = ''
  if (!form.useSampling) return
  const lot = toNumber(form.lotSize)
  if (lot <= 0) {
    samplingError.value = '请先填写送检批量'
    samplePreview.value = null
    return
  }
  samplingBusy.value = true
  try {
    const preview = await qcAqlApi.preview({
      lotSize: lot,
      level: form.samplingLevel,
      aql: toNumber(form.aql),
      scope: form.type === 'IQC' ? 'IQC' : form.type === 'OQC' ? 'OQC' : form.type === 'FQC' ? 'FQC' : 'IPQC',
    })
    samplePreview.value = preview
    form.sampleQty = preview.sampleSize
    if (Number(form.defectQty) > preview.sampleSize) form.defectQty = 0
  } catch (error) {
    samplePreview.value = null
    samplingError.value = errorMessage(error)
  } finally {
    samplingBusy.value = false
  }
}

/** 打开抽样开关时自动按当前批量试算一次，省一次点击。 */
function toggleSampling(): void {
  if (form.useSampling) {
    if (!form.lotSize) form.lotSize = Number(form.sampleQty) || ''
    void runSampling()
  } else {
    samplePreview.value = null
  }
}

function resetForm(): void {
  form.type = 'IPQC'
  form.woNo = ''
  form.receiptNo = ''
  form.productId = ''
  form.processId = ''
  form.batchNo = ''
  form.sampleQty = 0
  form.defectQty = 0
  form.result = 'PASS'
  form.disposal = 'ACCEPT'
  form.dispositionNote = ''
  form.inspectorId = ''
  form.inspectedAt = new Date().toISOString().slice(0, 16)
  form.templateId = ''
  form.note = ''
  form.items = []
  form.useSampling = false
  form.lotSize = ''
  form.samplingLevel = 'II'
  form.aql = 1.0
  samplePreview.value = null
  formError.value = ''
}

function openCreate(): void {
  editing.value = null
  resetForm()
  drawerOpen.value = true
}

async function openEdit(row: Inspection): Promise<void> {
  editing.value = row
  resetForm()
  const detail = await qualityApi.inspectionDetail(row.id)
  if (!detail) {
    store.notify('未获取到检验单详情', 'error')
    return
  }
  form.type = detail.type ?? 'IPQC'
  form.woNo = detail.woNo ?? ''
  form.receiptNo = detail.receiptNo ?? ''
  form.productId = detail.productId ?? ''
  form.processId = detail.processId ?? ''
  form.batchNo = detail.batchNo ?? ''
  form.sampleQty = detail.sampleQty
  form.defectQty = detail.defectQty
  form.result = detail.result ?? 'PASS'
  form.disposal = detail.disposal ?? 'ACCEPT'
  form.dispositionNote = detail.dispositionNote ?? ''
  form.inspectorId = detail.inspectorId ?? ''
  form.inspectedAt = detail.inspectedAt ? String(detail.inspectedAt).slice(0, 16).replace(' ', 'T') : ''
  form.templateId = detail.templateId ?? ''
  form.note = detail.note ?? ''
  form.items = (detail.items ?? []).map((item) => ({ ...item }))
  const sampling = detail.sampling ?? null
  form.useSampling = Boolean(sampling && sampling.samplingLevel)
  form.lotSize = sampling?.lotSize ? Number(sampling.lotSize) : ''
  form.samplingLevel = sampling?.samplingLevel ?? 'II'
  form.aql = sampling?.aql ? Number(sampling.aql) : 1.0
  samplePreview.value = sampling?.ac !== null && sampling?.ac !== undefined
    ? ({
        level: sampling.samplingLevel ?? 'II',
        aql: Number(sampling.aql ?? 0),
        codeLetter: null,
        sampleSize: sampling.sampleSize ?? detail.sampleQty,
        ac: sampling.ac,
        re: sampling.re ?? sampling.ac + 1,
        mode: '',
        fullInspection: sampling.samplingLevel === 'FULL',
        capped: false,
        lotSize: Number(sampling.lotSize ?? 0),
        source: 'PLAN',
      } as SamplingPreview)
    : null
  drawerOpen.value = true
}

/** 套用检验模板：把模板检验项复制到明细。 */
function applyTemplate(): void {
  if (!form.templateId) return
  const template = templates.data.value.find((item) => item.id === Number(form.templateId))
  if (!template) return
  form.type = template.type || form.type
  form.items = (template.items ?? []).map((item) => ({
    seq: item.seq,
    name: item.itemName,
    standard: item.standard ?? null,
    method: item.method ?? null,
    value: '',
    result: 'PASS',
  }))
  store.notify(`已套用模板「${template.name}」，共 ${form.items.length} 个检验项`, 'success')
}

function addItem(): void {
  form.items.push({ seq: form.items.length + 1, name: '', standard: null, method: null, value: '', result: 'PASS' })
}

function removeItem(index: number): void {
  form.items.splice(index, 1)
  form.items.forEach((item, idx) => {
    item.seq = idx + 1
  })
}

function syncResultByItems(): void {
  const hasFail = form.items.some((item) => item.result === 'FAIL')
  if (hasFail) form.result = 'FAIL'
  else if (Number(form.defectQty) === 0) form.result = 'PASS'
}

async function save(): Promise<void> {
  formError.value = ''
  if (Number(form.sampleQty) <= 0) {
    formError.value = '抽样数量必须大于 0'
    return
  }
  if (Number(form.defectQty) > Number(form.sampleQty)) {
    formError.value = '不良数量不能大于抽样数量'
    return
  }
  if (form.type === 'IQC' && !form.receiptNo.trim()) {
    formError.value = '来料检验（IQC）必须填写采购到货单号'
    return
  }
  if (form.useSampling && toNumber(form.lotSize) <= 0) {
    formError.value = '启用 AQL 抽样时必须填写送检批量'
    return
  }
  saving.value = true
  try {
    const payload = {
      type: form.type,
      receiptNo: form.receiptNo || null,
      productId: form.productId ? Number(form.productId) : null,
      processId: form.processId ? Number(form.processId) : null,
      batchNo: form.batchNo || null,
      sampleQty: Number(form.sampleQty || 0),
      defectQty: Number(form.defectQty || 0),
      qualifiedQty: qualifiedQty.value,
      result: form.result,
      disposal: form.disposal || null,
      dispositionNote: form.dispositionNote || null,
      inspectorId: form.inspectorId ? Number(form.inspectorId) : null,
      inspectedAt: form.inspectedAt ? `${form.inspectedAt.replace('T', ' ')}:00` : null,
      templateId: form.templateId ? Number(form.templateId) : null,
      note: form.note || null,
      items: form.items.filter((item) => item.name.trim()),
      /* ---- AQL 抽样（QM-003）：Ac/Re 交给后端按方案反解 ---- */
      useSampling: form.useSampling,
      lotSize: toNumber(form.lotSize) || null,
      samplingLevel: form.useSampling ? form.samplingLevel : null,
      aql: form.useSampling ? toNumber(form.aql) : null,
    }
    if (editing.value) {
      await qualityApi.updateInspection(editing.value.id, payload)
      store.notify('检验记录已保存', 'success')
    } else {
      await qualityApi.createInspection(payload)
      store.notify('检验记录已录入（草稿），确认无误后提交归档', 'success')
    }
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 提交 / 作废 */
const submitTarget = ref<Inspection | null>(null)
const submitOpen = ref(false)
const submitSaving = ref(false)
const submitError = ref('')

function openSubmit(row: Inspection): void {
  submitTarget.value = row
  submitError.value = ''
  submitOpen.value = true
}

async function confirmSubmit(): Promise<void> {
  if (!submitTarget.value) return
  submitSaving.value = true
  try {
    await qualityApi.submitInspection(submitTarget.value.id)
    store.notify('检验记录已提交归档', 'success')
    submitOpen.value = false
    reloadAll()
  } catch (error) {
    submitError.value = errorMessage(error)
  } finally {
    submitSaving.value = false
  }
}

const voidOpen = ref(false)
const voidSaving = ref(false)
const voidTarget = ref<Inspection | null>(null)
const voidReason = ref('')
const voidError = ref('')

function openVoid(row: Inspection): void {
  voidTarget.value = row
  voidReason.value = ''
  voidError.value = ''
  voidOpen.value = true
}

async function submitVoid(): Promise<void> {
  if (!voidTarget.value) return
  if (!voidReason.value.trim()) {
    voidError.value = '作废必须填写原因'
    return
  }
  voidSaving.value = true
  try {
    await qualityApi.voidInspection(voidTarget.value.id, voidReason.value.trim())
    store.notify('检验记录已作废', 'success')
    voidOpen.value = false
    reloadAll()
  } catch (error) {
    voidError.value = errorMessage(error)
  } finally {
    voidSaving.value = false
  }
}

/* ------------------------------------------------------------------ 让步接收 */
const concessionBusy = ref<number | null>(null)

/**
 * 按不合格检验单发起让步接收（QM-021）。
 *
 * 只生成草稿并跳转到让步接收页，审批动作（技术评审 / 客户确认）留给专门页面，
 * 避免在检验页里塞进两级审批的人机交互。
 */
async function createConcession(row: Inspection): Promise<void> {
  if (!window.confirm(`按检验单 ${row.insNo} 发起让步接收？将生成草稿，需在「让步接收」页提交审批。`)) return
  concessionBusy.value = row.id
  try {
    const created = await qcAqlApi.createConcession({
      source: CONCESSION_SOURCE[row.type] ?? 'FQC',
      inspectionId: row.id,
      productId: row.productId ?? null,
      productName: row.productName ?? null,
      batchNo: row.batchNo ?? null,
      qty: toNumber(row.lotSize) || Number(row.sampleQty) || 0,
      defectDesc: row.dispositionNote ?? `检验单 ${row.insNo} 判定不合格，申请让步放行`,
      severity: 'MAJOR',
      discountAmount: 0,
    })
    store.notify(`已生成让步接收单 ${created.concessionNo}，请补充金额后提交技术评审`, 'success')
    void router.push('/qc/QC-08')
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    concessionBusy.value = null
  }
}

/* ------------------------------------------------------------------ 其他 */
function applyFilters(): void {
  page.value = 1
  inspections.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.type = ''
  filters.result = ''
  filters.status = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `检验记录-${new Date().toISOString().slice(0, 10)}`,
    ['检验单号', '类型', '工单号', '到货单号', '产品', '批次号', '抽样数', '不良数', '合格数', '结论', '处置', '检验员', '检验时间', '状态'],
    ['insNo', 'type', 'woNo', 'receiptNo', 'productName', 'batchNo', 'sampleQty', 'defectQty', 'qualifiedQty', 'result', 'disposal', 'inspectorName', 'inspectedAt', 'status'],
    rows(),
  )
}

onMounted(async () => {
  reloadAll()
  templates.reload()
  const [productList, processList, employeeList] = await Promise.all([
    fetchOptions('product'),
    fetchOptions('process'),
    fetchOptions('employee'),
  ])
  products.value = productList
  processes.value = processList
  employees.value = employeeList
})
</script>

<template>
  <CfgLayout
    page-id="QC-03"
    :loading="inspections.loading.value && !inspections.data.value.list.length"
    :error="inspections.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="草稿" :value="counts.data.value.draft" tone="warn" />
      <QcKpi label="已归档" :value="counts.data.value.archived" />
      <QcKpi label="合格率" :value="passRate" tone="brand" />
      <span class="cfg-muted">草稿可反复修改；提交归档后不可编辑，只能作废。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">录入检验</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="检验单号 / 批次号 / 产品">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="检验类型">
              <select v-model="filters.type" class="cfg-select" @change="applyFilters">
                <option value="">全部类型</option>
                <option v-for="item in TYPE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="检验结论">
              <select v-model="filters.result" class="cfg-select" @change="applyFilters">
                <option value="">全部结论</option>
                <option v-for="item in RESULT_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="单据状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" block @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          检验模板
          <span class="cfg-muted">{{ templates.data.value.length }} 个</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!templates.data.value.length" class="cfg-muted">暂无模板，录入时手工添加检验项</div>
          <div v-for="item in templates.data.value" :key="item.id" class="cfg-stack" style="gap: 2px">
            <div class="cfg-row" style="padding: 0">
              <span>{{ item.name }}</span>
              <AppTag size="sm" tone="neutral">{{ INSPECTION_TYPE[item.type] ?? item.type }}</AppTag>
            </div>
            <span class="cfg-muted">{{ item.code }} · {{ (item.items ?? []).length }} 项</span>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        检验记录
        <span class="cfg-muted">共 {{ inspections.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="inspections.loading.value"
          testid="qc-03-inspection-table"
          :empty="{ type: 'default', title: '暂无检验记录', description: '点击「录入检验」新建一条检验单' }"
        >
          <template #cell-insNo="{ value }">
            <span class="cfg-mono" style="font-weight: 600">{{ value }}</span>
          </template>
          <template #cell-type="{ value }">
            <span class="cfg-muted">{{ INSPECTION_TYPE[String(value)] ?? value }}</span>
          </template>
          <template #cell-source="{ row }">
            <span class="cfg-mono">{{ row.woNo || row.receiptNo || '—' }}</span>
          </template>
          <template #cell-productName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '—' }}</span>
          </template>
          <template #cell-batchNo="{ value }">
            <span :class="value ? 'cfg-mono' : 'cfg-muted'">{{ value ?? '—' }}</span>
          </template>
          <template #cell-lotSize="{ value }">
            <span class="cfg-mono" :class="Number(value) > 0 ? '' : 'cfg-muted'">
              {{ Number(value) > 0 ? formatQty(value) : '—' }}
            </span>
          </template>
          <template #cell-sampleQty="{ value }">
            <span class="cfg-mono">{{ formatQty(value) }}</span>
          </template>
          <template #cell-defectQty="{ value }">
            <span class="cfg-mono" :class="Number(value) > 0 ? 'cfg-danger' : 'cfg-muted'">{{ formatQty(value) }}</span>
          </template>
          <template #cell-qualifiedQty="{ value }">
            <span class="cfg-mono">{{ formatQty(value) }}</span>
          </template>
          <template #cell-ac="{ row }">
            <span v-if="row.ac !== null && row.ac !== undefined" class="cfg-mono">
              Ac {{ row.ac }} / Re {{ row.re ?? Number(row.ac) + 1 }}
            </span>
            <span v-else class="cfg-muted">—</span>
          </template>
          <template #cell-judgementSource="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ JUDGE_SOURCE_LABEL[String(value ?? '')] ?? '—' }}</span>
          </template>
          <template #cell-result="{ value }">
            <QcStatusTag :code="String(value ?? '')" :dict="INSPECTION_RESULT" :tones="INSPECTION_RESULT_TONE" dot />
          </template>
          <template #cell-disposal="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ INSPECTION_DISPOSAL[String(value)] ?? '—' }}</span>
          </template>
          <template #cell-inspectorName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '—' }}</span>
          </template>
          <template #cell-inspectedAt="{ value }">
            <span class="cfg-muted">{{ formatDateTime(value) }}</span>
          </template>
          <template #cell-status="{ value }">
            <QcStatusTag :code="String(value)" :dict="INSPECTION_STATUS" :tones="INSPECTION_STATUS_TONE" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction v-if="row.status === 'DRAFT'" tone="neutral" icon="edit" @click.stop="openEdit(asInspection(row))">
                编辑
              </CfgAction>
              <CfgAction
                v-if="row.status === 'DRAFT'"
                tone="brand"
                icon="check"
                @click.stop="openSubmit(asInspection(row))"
              >
                提交
              </CfgAction>
              <CfgAction
                v-if="row.status !== 'VOID' && row.result === 'FAIL'"
                tone="warn"
                icon="clipboard"
                :disabled="concessionBusy === row.id"
                @click.stop="createConcession(asInspection(row))"
              >
                让步
              </CfgAction>
              <CfgAction
                v-if="row.status !== 'VOID'"
                tone="danger"
                icon="close"
                @click.stop="openVoid(asInspection(row))"
              >
                作废
              </CfgAction>
              <span v-if="row.status === 'VOID'" class="cfg-muted">{{ row.voidReason ?? '已作废' }}</span>
            </div>
          </template>
        </AppTable>
        <div style="display: flex; justify-content: flex-end; padding: var(--sp-2) 0 0">
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="inspections.data.value.total"
            @change="inspections.reload()"
          />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">检验类型说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>IQC 来料检验</span><span class="cfg-muted">需填采购到货单</span></div>
          <div class="cfg-row"><span>IPQC 过程检验</span><span class="cfg-muted">工序首件/巡检</span></div>
          <div class="cfg-row"><span>FQC 成品检验</span><span class="cfg-muted">完工入库前</span></div>
          <div class="cfg-row"><span>OQC 出货检验</span><span class="cfg-muted">发货前抽检</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">判定规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>合格数</span><span class="cfg-muted">抽样数 − 不良数（自动计算）</span></div>
          <div class="cfg-row"><span>结论</span><span class="cfg-muted">不合格项存在时自动判为不合格</span></div>
          <div class="cfg-row"><span>处置</span><span class="cfg-muted">接收 / 拒收 / 全检挑拣 / 报废</span></div>
          <div class="cfg-row"><span>追溯</span><RouterLink class="cfg-link" to="/qc/QC-04">按批次查追溯链</RouterLink></div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 录入 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑检验单 · ${editing.insNo}` : '录入检验单'"
    :width="640"
    :loading="saving"
    :confirm-text="editing ? '保存草稿' : '保存草稿'"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>

      <div class="qc-section-title">检验信息</div>
      <div class="qc-grid">
        <CfgField label="检验类型" required>
          <select v-model="form.type" class="cfg-select">
            <option v-for="item in TYPE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="检验员">
          <select v-model="form.inspectorId" class="cfg-select">
            <option value="">默认为当前登录人</option>
            <option v-for="item in employees" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField v-if="form.type === 'IQC'" label="到货单号" required>
          <input v-model="form.receiptNo" class="cfg-input" placeholder="如 RC2026103001" />
        </CfgField>
        <CfgField v-else label="工单号">
          <input v-model="form.woNo" class="cfg-input" placeholder="如 WO2026103001（可留空）" />
        </CfgField>
        <CfgField label="产品">
          <select v-model="form.productId" class="cfg-select">
            <option value="">不指定</option>
            <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="工序">
          <select v-model="form.processId" class="cfg-select">
            <option value="">不指定</option>
            <option v-for="item in processes" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="批次号">
          <input v-model="form.batchNo" class="cfg-input" placeholder="如 B2405-001" />
        </CfgField>
        <CfgField label="检验时间">
          <input v-model="form.inspectedAt" class="cfg-input" type="datetime-local" />
        </CfgField>
      </div>

      <div class="qc-section-title">
        AQL 抽样（QM-003）
        <span class="qc-section-title__hint">开启后按批量自动算样本量与 Ac/Re</span>
      </div>
      <div class="qc-grid">
        <CfgField label="启用抽样" hint="关闭时按手工抽样数判定（Ac=0）">
          <label class="cfg-inline" style="gap: 6px">
            <input v-model="form.useSampling" type="checkbox" @change="toggleSampling" />
            <span class="cfg-muted">按 GB/T 2828.1 抽样</span>
          </label>
        </CfgField>
        <CfgField label="送检批量" hint="用于取样本量字码">
          <input
            v-model="form.lotSize"
            class="cfg-input"
            type="number"
            min="1"
            step="1"
            :disabled="!form.useSampling"
            @change="runSampling"
          />
        </CfgField>
        <CfgField label="检验水平">
          <select
            v-model="form.samplingLevel"
            class="cfg-select"
            :disabled="!form.useSampling"
            @change="runSampling"
          >
            <option v-for="item in SAMPLING_LEVELS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="AQL（%）" hint="常用 0.65 / 1.0 / 1.5 / 2.5">
          <div class="cfg-inline">
            <input
              v-model="form.aql"
              class="cfg-input"
              type="number"
              min="0"
              step="0.05"
              style="flex: 1"
              :disabled="!form.useSampling"
            />
            <CfgButton variant="secondary" icon="sliders" :disabled="!form.useSampling || samplingBusy" @click="runSampling">
              试算
            </CfgButton>
          </div>
        </CfgField>
      </div>
      <div v-if="samplingError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ samplingError }}</span>
      </div>
      <div v-else-if="samplePreview" class="cfg-muted">
        字码 {{ samplePreview.codeLetter ?? '—' }} · 样本量
        <strong>{{ samplePreview.sampleSize }}</strong> · Ac {{ samplePreview.ac }} / Re {{ samplePreview.re }} · 批量
        {{ samplePreview.lotSize }}（{{ samplePreview.fullInspection ? '全检' : samplePreview.source === 'PLAN' ? `命中方案 ${samplePreview.planCode ?? ''}` : '按 AQL 反解' }}）
      </div>

      <div class="qc-section-title">抽样与结论</div>
      <div class="qc-grid">
        <CfgField label="抽样数量" required hint="必须大于 0">
          <input v-model="form.sampleQty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="不良数量">
          <input v-model="form.defectQty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="合格数量" hint="抽样数 − 不良数，自动计算">
          <input :value="qualifiedQty" class="cfg-input" readonly />
        </CfgField>
        <CfgField label="检验结论">
          <select v-model="form.result" class="cfg-select">
            <option v-for="item in RESULT_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="处置方式">
          <select v-model="form.disposal" class="cfg-select">
            <option v-for="item in DISPOSAL_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="套用模板">
          <div class="cfg-inline">
            <select v-model="form.templateId" class="cfg-select" style="flex: 1">
              <option value="">不套用</option>
              <option v-for="item in templates.data.value" :key="item.id" :value="item.id">
                {{ item.name }}（{{ (item.items ?? []).length }} 项）
              </option>
            </select>
            <CfgButton variant="secondary" icon="copy" @click="applyTemplate">套用</CfgButton>
          </div>
        </CfgField>
      </div>
      <CfgField label="处置说明">
        <textarea v-model="form.dispositionNote" class="cfg-input" rows="2" placeholder="如：不合格项已隔离，等待评审" />
      </CfgField>

      <div class="qc-section-title">
        检验项明细
        <span class="qc-section-title__hint">{{ form.items.length }} 项</span>
        <span style="margin-left: auto">
          <CfgButton variant="ghost" icon="plus" size="sm" @click="addItem">添加检验项</CfgButton>
        </span>
      </div>
      <table v-if="form.items.length" class="qc-subtable">
        <thead>
          <tr>
            <th style="width: 36px">#</th>
            <th>检验项</th>
            <th style="width: 120px">标准</th>
            <th style="width: 96px">实测值</th>
            <th style="width: 88px">判定</th>
            <th style="width: 48px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, index) in form.items" :key="index">
            <td>{{ index + 1 }}</td>
            <td><input v-model="item.name" class="cfg-input" placeholder="检验项名称" /></td>
            <td><input v-model="item.standard" class="cfg-input" placeholder="标准" /></td>
            <td><input v-model="item.value" class="cfg-input" placeholder="实测" /></td>
            <td>
              <select v-model="item.result" class="cfg-select" @change="syncResultByItems">
                <option value="PASS">合格</option>
                <option value="FAIL">不合格</option>
              </select>
            </td>
            <td>
              <CfgAction tone="danger" icon="trash" @click="removeItem(index)">删除</CfgAction>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else class="cfg-muted">尚未添加检验项；可套用模板或手工添加。</div>

      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" placeholder="补充说明（选填）" />
      </CfgField>
    </div>
  </AppDrawer>

  <!-- 提交归档 -->
  <AppModal
    :open="submitOpen"
    title="提交检验单"
    :width="480"
    :loading="submitSaving"
    confirm-text="确认提交"
    @close="submitOpen = false"
    @confirm="confirmSubmit"
  >
    <div class="cfg-stack">
      <div v-if="submitError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ submitError }}</span>
      </div>
      <p class="cfg-muted" style="margin: 0">
        提交后检验单将归档，不再允许修改；如需更改只能作废后重新录入。
      </p>
      <div class="cfg-kv">
        <span class="cfg-kv__label">检验单号</span>
        <span class="cfg-kv__value cfg-mono">{{ submitTarget?.insNo }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">检验结论</span>
        <span class="cfg-kv__value">{{ INSPECTION_RESULT[String(submitTarget?.result ?? '')] ?? '待判定' }}</span>
      </div>
    </div>
  </AppModal>

  <!-- 作废 -->
  <AppModal
    :open="voidOpen"
    title="作废检验单"
    :width="480"
    :loading="voidSaving"
    confirm-text="确认作废"
    confirm-variant="danger"
    @close="voidOpen = false"
    @confirm="submitVoid"
  >
    <div class="cfg-stack">
      <div v-if="voidError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ voidError }}</span>
      </div>
      <CfgField label="作废原因" required>
        <textarea v-model="voidReason" class="cfg-input" rows="3" placeholder="如：抽样数填错，重新录入" />
      </CfgField>
    </div>
  </AppModal>
</template>
