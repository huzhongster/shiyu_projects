<script setup lang="ts">
/**
 * INV-13 标签打印（WM-037 指令下发 / WM-038 重打追溯）。
 *
 * 与 WO-07（流转卡预览）的分工：
 * - WO-07 解决「这张标签长什么样」——浏览器直接套打；
 * - 本页解决「标签机怎么收到它」——按协议渲染成 **TSPL / CPCL / ZPL 指令文本**，
 *   落一条打印流水（`label_print_job`），并支持重打。
 *
 * 为什么指令由后端渲染：条码码宽、二维码矩阵、毫米→点阵（dpi）换算都在服务端，
 * 前端只拿最终字符串；换码制或加校验位不必重新发版。
 *
 * Web 端拿不到蓝牙/串口句柄，所以「生成指令」之后是复制 / 下载 / 交给本地打印控件，
 * 而不是直接调 `window.print()`（那会走浏览器排版，跟标签机指令是两条路）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import LabelSheet from '@/components/business/LabelSheet.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { formatDateTime, formatQty } from '@/services/inventoryApi'
import type { LabelPrintResult, LabelTemplate } from '@/services/labelApi'
import {
  LABEL_PROTOCOLS,
  labelPrintApi,
} from '@/services/labelPrintApi'
import type {
  LabelProtocol,
  PrintInput,
  PrintJobRow,
  PrintResult,
  PrintScene,
} from '@/services/labelPrintApi'
import { masterApi } from '@/services/masterApi'
import type { ProductRow } from '@/services/masterTypes'
import { workOrderApi } from '@/services/workOrderApi'
import type { WorkOrderRow } from '@/services/workOrderApi'
import { useAsyncData, errorMessage } from '@/modules/cfg/composables/useAsyncData'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import InvKpi from '../components/InvKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '../inv.css'

const route = useRoute()
const store = useAppStore()

/** 后端单批次上限（一次最多 50 张），超了直接拦在前端 */
const MAX_LABELS = 50

const scene = ref<PrintScene>('WORK_ORDER')
const templateCode = ref('')
const protocol = ref<LabelProtocol>('TSPL')
const dpi = ref(203)
const copies = ref(1)
const printerName = ref('')

/* --------------------------------------------------------------- 目标选择 */
const woKeyword = ref('')
const woOptions = ref<WorkOrderRow[]>([])
const woLoading = ref(false)
const selectedWoIds = ref<number[]>([])

const productKeyword = ref('')
const productOptions = ref<ProductRow[]>([])
const productLoading = ref(false)
const productId = ref<number | null>(null)
const batchNo = ref('')
const qty = ref<number | ''>(1)

/* ------------------------------------------------------------------- 模板 */
const templates = ref<LabelTemplate[]>([])
const templatesLoading = ref(false)

/* ------------------------------------------------------------------- 预览 */
const preview = ref<LabelPrintResult | null>(null)
const previewLoading = ref(false)
const previewError = ref('')

/* ------------------------------------------------------------------- 下发 */
const job = ref<PrintResult | null>(null)
const printing = ref(false)

/* ------------------------------------------------------------------- 历史 */
const page = ref(1)
const pageSize = ref(10)
const jobFilter = ref('')
const jobs = useAsyncData(
  () =>
    labelPrintApi.jobs({
      page: page.value,
      pageSize: pageSize.value,
      keyword: jobFilter.value.trim() || undefined,
    }),
  { list: [] as PrintJobRow[], total: 0, page: 1, pageSize: 10, totalPages: 0 },
)

const JOB_COLUMNS: TableColumn[] = [
  { key: 'jobNo', title: '流水号', minWidth: 150 },
  { key: 'templateCode', title: '模板', minWidth: 120 },
  { key: 'scene', title: '场景', width: 96 },
  { key: 'protocol', title: '协议', width: 80 },
  { key: 'copies', title: '份数', width: 72, align: 'right' },
  { key: 'printerName', title: '打印机', minWidth: 120 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'createdAt', title: '生成时间', minWidth: 150 },
  { key: 'ops', title: '操作', width: 96, align: 'right' },
]

const JOB_STATUS_LABEL: Record<string, string> = {
  PENDING: '待发送',
  SENT: '已生成',
  FAILED: '发送失败',
  REPRINTED: '已重打',
}

const JOB_STATUS_TONE: Record<string, 'idle' | 'done' | 'delay' | 'neutral'> = {
  PENDING: 'idle',
  SENT: 'done',
  FAILED: 'delay',
  REPRINTED: 'neutral',
}

const SCENE_LABEL: Record<string, string> = {
  WORK_ORDER: '工单流转卡',
  PRODUCT: '产品标签',
}

/* --------------------------------------------------------------- 计算属性 */
const command = computed(() => job.value?.content ?? '')

const canPreview = computed(() =>
  scene.value === 'WORK_ORDER'
    ? selectedWoIds.value.length > 0
    : Number(productId.value ?? 0) > 0,
)

const canPrint = computed(() => canPreview.value && !printing.value)

const selectedTemplates = computed(() =>
  templates.value.filter(
    (item) => item.scene === scene.value || item.scene === 'BATCH',
  ),
)

const reprintCount = computed(
  () => jobs.data.value.list.filter((row) => row.reprintOfId).length,
)

const sentCount = computed(
  () => jobs.data.value.list.filter((row) => row.status === 'SENT').length,
)

/* ------------------------------------------------------------------- 加载 */
async function loadTemplates(): Promise<void> {
  templatesLoading.value = true
  try {
    templates.value = await labelPrintApi.templates(scene.value)
    if (!templates.value.some((item) => item.code === templateCode.value)) {
      templateCode.value = templates.value[0]?.code ?? ''
    }
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    templatesLoading.value = false
  }
}

async function searchWorkOrders(): Promise<void> {
  woLoading.value = true
  try {
    const data = await workOrderApi.list({
      page: 1,
      pageSize: 30,
      keyword: woKeyword.value.trim() || undefined,
    })
    woOptions.value = data.list
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    woLoading.value = false
  }
}

async function searchProducts(): Promise<void> {
  productLoading.value = true
  try {
    const data = await masterApi.products({
      page: 1,
      pageSize: 30,
      keyword: productKeyword.value.trim() || undefined,
    })
    productOptions.value = data.list
    const first = data.list[0]
    if (!productId.value && first) productId.value = first.id
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    productLoading.value = false
  }
}

let previewTimer = 0

async function buildPreview(): Promise<void> {
  if (!canPreview.value) {
    preview.value = null
    return
  }
  previewLoading.value = true
  previewError.value = ''
  try {
    preview.value =
      scene.value === 'WORK_ORDER'
        ? await labelPrintApi.workOrders({
            ids: selectedWoIds.value,
            template: templateCode.value || undefined,
          })
        : await labelPrintApi.product(Number(productId.value), {
            template: templateCode.value || undefined,
            batchNo: batchNo.value.trim() || undefined,
            qty: qty.value === '' ? undefined : Number(qty.value),
          })
  } catch (err) {
    preview.value = null
    previewError.value = errorMessage(err)
  } finally {
    previewLoading.value = false
  }
}

function schedulePreview(): void {
  window.clearTimeout(previewTimer)
  previewTimer = window.setTimeout(() => {
    void buildPreview()
  }, 320)
}

/* ------------------------------------------------------------------- 操作 */
function toggleWorkOrder(id: number): void {
  const index = selectedWoIds.value.indexOf(id)
  if (index >= 0) {
    selectedWoIds.value.splice(index, 1)
  } else {
    if (selectedWoIds.value.length >= MAX_LABELS) {
      store.notify(`一次最多 ${MAX_LABELS} 张，请分批打印`, 'warning')
      return
    }
    selectedWoIds.value.push(id)
  }
  job.value = null
  schedulePreview()
}

async function print(): Promise<void> {
  if (!canPrint.value) return
  printing.value = true
  try {
    const payload: PrintInput = {
      scene: scene.value,
      templateCode: templateCode.value || undefined,
      protocol: protocol.value,
      dpi: Number(dpi.value) || 203,
      copies: Math.max(1, Number(copies.value) || 1),
      printerName: printerName.value.trim() || undefined,
    }
    if (scene.value === 'WORK_ORDER') {
      payload.woIds = selectedWoIds.value
    } else {
      payload.productId = Number(productId.value)
      payload.batchNo = batchNo.value.trim() || undefined
      if (qty.value !== '') payload.qty = Number(qty.value)
    }
    const result = await labelPrintApi.print(payload)
    job.value = result
    store.notify(`已生成指令 ${result.jobNo}（${result.labelCount} 张）`, 'success')
    await jobs.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    printing.value = false
  }
}

async function reprint(row: PrintJobRow): Promise<void> {
  try {
    const result = await labelPrintApi.reprint(row.id)
    job.value = result
    store.notify(`已重打 ${result.jobNo}`, 'success')
    await jobs.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function copyCommand(): Promise<void> {
  if (!command.value) return
  try {
    await navigator.clipboard.writeText(command.value)
    store.notify('指令已复制到剪贴板', 'success')
  } catch {
    store.notify('浏览器拒绝了剪贴板访问，请手动选中复制', 'warning')
  }
}

function downloadCommand(): void {
  if (!command.value) return
  const blob = new Blob([command.value], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${job.value?.jobNo ?? 'label'}.${protocol.value.toLowerCase()}.txt`
  link.click()
  URL.revokeObjectURL(url)
}

function applyFilters(): void {
  page.value = 1
  void jobs.reload()
}

function resetFilters(): void {
  jobFilter.value = ''
  page.value = 1
  void jobs.reload()
}

/* --------------------------------------------------------------- 生命周期 */
watch(scene, async (value) => {
  job.value = null
  preview.value = null
  selectedWoIds.value = []
  await loadTemplates()
  if (value === 'PRODUCT' && !productOptions.value.length) await searchProducts()
  if (value === 'WORK_ORDER' && !woOptions.value.length) await searchWorkOrders()
})

onMounted(async () => {
  /* 支持从 PDA（KIO-03）带参跳转：?scene=WORK_ORDER&ids=1,2 / ?scene=PRODUCT&productId=3 */
  const rawScene = String(route.query.scene ?? '').toUpperCase()
  if (rawScene === 'PRODUCT' || rawScene === 'WORK_ORDER') scene.value = rawScene
  const rawIds = String(route.query.ids ?? '')
    .split(',')
    .map((item) => Number(item.trim()))
    .filter((id) => id > 0)
  if (rawIds.length) selectedWoIds.value = rawIds.slice(0, MAX_LABELS)
  const rawProduct = Number(route.query.productId ?? 0)
  if (rawProduct > 0) {
    scene.value = 'PRODUCT'
    productId.value = rawProduct
  }

  await Promise.all([loadTemplates(), searchWorkOrders(), searchProducts(), jobs.reload()])
  if (canPreview.value) await buildPreview()
})
</script>

<template>
  <CfgLayout
    page-id="INV-13"
    :loading="templatesLoading && !templates.length"
    :error="previewError"
    @retry="buildPreview"
  >
    <template #head>
      <InvKpi label="打印任务" :value="jobs.data.value.total" unit="条" tone="brand" />
      <InvKpi label="本页已生成" :value="sentCount" unit="条" />
      <InvKpi label="本页重打" :value="reprintCount" unit="条" tone="warn" />
      <InvKpi label="指令字节" :value="job?.bytes ?? 0" unit="B" />
      <span class="cfg-muted">
        当前协议 {{ protocol }} · {{ dpi }} dpi · 一次最多 {{ MAX_LABELS }} 张
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="jobs.reload()">刷新</CfgButton>
      <CfgButton variant="ghost" icon="copy" :disabled="!command" @click="copyCommand">
        复制指令
      </CfgButton>
      <CfgButton variant="ghost" icon="file" :disabled="!command" @click="downloadCommand">
        下载
      </CfgButton>
      <CfgButton
        variant="primary"
        icon="tag"
        :loading="printing"
        :disabled="!canPrint"
        @click="print"
      >
        生成打印指令
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">打印参数</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="打印场景">
              <select v-model="scene" class="cfg-select">
                <option value="WORK_ORDER">工单流转卡</option>
                <option value="PRODUCT">产品 / 批次标签</option>
              </select>
            </CfgField>
            <CfgField
              label="标签模板"
              :hint="selectedTemplates.length ? '' : '该场景暂无模板，请先在模板配置里新建'"
            >
              <select v-model="templateCode" class="cfg-select" @change="schedulePreview">
                <option v-for="item in templates" :key="item.code" :value="item.code">
                  {{ item.name }}（{{ item.code }}）
                </option>
              </select>
            </CfgField>
            <CfgField label="指令协议">
              <select v-model="protocol" class="cfg-select">
                <option v-for="item in LABEL_PROTOCOLS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="打印精度 (dpi)">
              <select v-model.number="dpi" class="cfg-select">
                <option :value="203">203 dpi（常用）</option>
                <option :value="300">300 dpi</option>
                <option :value="600">600 dpi</option>
              </select>
            </CfgField>
            <CfgField label="打印份数">
              <input v-model.number="copies" class="cfg-input" type="number" min="1" max="20" />
            </CfgField>
            <CfgField label="打印机" hint="蓝牙名 / 网络地址，可留空">
              <input v-model="printerName" class="cfg-input" type="text" placeholder="如 TSC-TTP244" />
            </CfgField>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          {{ scene === 'WORK_ORDER' ? '选择工单' : '选择产品' }}
        </div>
        <div class="cfg-panel__body">
          <div v-if="scene === 'WORK_ORDER'" class="cfg-stack">
            <div class="inv-print__search">
              <input
                v-model="woKeyword"
                class="cfg-input"
                type="search"
                placeholder="工单号 / 产品名称"
                @keyup.enter="searchWorkOrders"
              />
              <CfgButton variant="soft" icon="filter" :loading="woLoading" @click="searchWorkOrders">
                查询
              </CfgButton>
            </div>
            <p class="cfg-muted">
              已选 {{ selectedWoIds.length }} 张
              <template v-if="selectedWoIds.length">（再次点击可取消）</template>
            </p>
            <ul class="inv-print__picks">
              <li v-for="item in woOptions" :key="item.id">
                <button
                  type="button"
                  class="inv-print__pick"
                  :class="{ 'is-active': selectedWoIds.includes(item.id) }"
                  @click="toggleWorkOrder(item.id)"
                >
                  <span class="inv-print__pick-code">{{ item.woNo }}</span>
                  <span class="inv-print__pick-name">
                    {{ item.productName ?? '—' }}
                    <template v-if="item.planQty"> · {{ formatQty(item.planQty) }}</template>
                  </span>
                </button>
              </li>
            </ul>
          </div>

          <div v-else class="cfg-stack">
            <div class="inv-print__search">
              <input
                v-model="productKeyword"
                class="cfg-input"
                type="search"
                placeholder="产品编码 / 名称"
                @keyup.enter="searchProducts"
              />
              <CfgButton variant="soft" icon="filter" :loading="productLoading" @click="searchProducts">
                查询
              </CfgButton>
            </div>
            <CfgField label="产品">
              <select v-model.number="productId" class="cfg-select" @change="schedulePreview">
                <option v-for="item in productOptions" :key="item.id" :value="item.id">
                  {{ item.code }} · {{ item.name }}
                </option>
              </select>
            </CfgField>
            <CfgField label="批次号" hint="留空则打印产品主数据标签">
              <input v-model="batchNo" class="cfg-input" type="text" @change="schedulePreview" />
            </CfgField>
            <CfgField label="标签数量">
              <input v-model.number="qty" class="cfg-input" type="number" min="1" @change="schedulePreview" />
            </CfgField>
          </div>
        </div>
      </div>
    </template>

    <div class="inv-print">
      <section class="cfg-panel">
        <div class="cfg-panel__head">
          标签预览
          <span class="cfg-muted">
            {{ preview ? `${preview.labels.length} 张 · ${preview.template.name}` : '选择目标后自动预览' }}
          </span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="previewLoading" class="inv-print__placeholder">正在渲染预览…</div>
          <div v-else-if="!preview" class="inv-print__placeholder">
            {{ canPreview ? '暂无预览' : '请先在左侧选择要打印的工单或产品' }}
          </div>
          <div v-else class="inv-print__sheets">
            <LabelSheet :result="preview" :border="true" :show-field-label="true" />
          </div>
        </div>
      </section>

      <section class="cfg-panel">
        <div class="cfg-panel__head">
          打印指令
          <span class="cfg-muted">
            <template v-if="job">
              {{ job.jobNo }} · {{ job.protocol }} · {{ job.labelCount }} 张 · {{ job.bytes }} 字节
            </template>
            <template v-else>点击「生成打印指令」后回显</template>
          </span>
        </div>
        <div class="cfg-panel__body">
          <pre v-if="command" class="inv-print__command" data-testid="label-command">{{
            command
          }}</pre>
          <div v-else class="inv-print__placeholder">
            指令由后端按模板 + 协议渲染，包含条码码宽、二维码矩阵与 dpi 换算。
          </div>
        </div>
      </section>

      <section class="cfg-panel">
        <div class="cfg-panel__head">
          打印历史
          <span class="cfg-muted">共 {{ jobs.data.value.total }} 条</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="inv-print__filter">
            <input
              v-model="jobFilter"
              class="cfg-input"
              type="search"
              placeholder="流水号 / 模板 / 打印机"
              @keyup.enter="applyFilters"
            />
            <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
            <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
          </div>
          <AppTable
            :rows="jobs.data.value.list"
            :columns="JOB_COLUMNS"
            row-key="id"
            :loading="jobs.loading.value"
            empty="还没有打印记录"
            testid="inv-print-jobs"
          >
            <template #cell-jobNo="{ row }">
              <span class="cfg-mono">{{ row.jobNo ?? '—' }}</span>
            </template>
            <template #cell-templateCode="{ row }">{{ row.templateCode ?? '—' }}</template>
            <template #cell-scene="{ row }">
              {{ SCENE_LABEL[row.scene] ?? row.scene ?? '—' }}
            </template>
            <template #cell-protocol="{ row }">{{ row.protocol ?? '—' }}</template>
            <template #cell-copies="{ row }">{{ row.copies ?? 1 }}</template>
            <template #cell-printerName="{ row }">{{ row.printerName ?? '—' }}</template>
            <template #cell-status="{ row }">
              <AppTag :tone="JOB_STATUS_TONE[row.status] ?? 'neutral'" size="sm">
                {{ JOB_STATUS_LABEL[row.status] ?? row.status ?? '—' }}
              </AppTag>
            </template>
            <template #cell-createdAt="{ row }">{{ formatDateTime(row.createdAt) }}</template>
            <template #cell-ops="{ row }">
              <CfgButton variant="ghost" size="sm" icon="refresh" @click.stop="reprint(row)">
                重打
              </CfgButton>
            </template>
          </AppTable>
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="jobs.data.value.total"
            @change="jobs.reload()"
          />
        </div>
      </section>
    </div>
  </CfgLayout>
</template>

<style scoped>
.inv-print {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.inv-print__search {
  display: flex;
  gap: 8px;
}

.inv-print__search .cfg-input {
  flex: 1;
  min-width: 0;
}

.inv-print__picks {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 260px;
  overflow-y: auto;
}

.inv-print__pick {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
  font: inherit;
}

.inv-print__pick:hover {
  background: var(--c-surface-soft, #FAF8F6);
}

.inv-print__pick.is-active {
  border-color: var(--brand-500, #F2681F);
  background: color-mix(in srgb, var(--brand-500, #F2681F) 8%, transparent);
}

.inv-print__pick-code {
  font-family: var(--c-font-mono, ui-monospace, monospace);
  font-size: 13px;
  font-weight: 600;
}

.inv-print__pick-name {
  font-size: 12px;
  color: var(--c-muted, #5B5551);
}

.inv-print__sheets {
  max-height: 520px;
  overflow: auto;
  padding: 8px;
  border-radius: 10px;
  background: var(--c-surface-soft, #FAF8F6);
}

.inv-print__command {
  margin: 0;
  padding: 14px;
  max-height: 320px;
  overflow: auto;
  border-radius: 10px;
  background: #16100A;
  color: #F3EDE8;
  font-family: var(--c-font-mono, ui-monospace, monospace);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-all;
}

.inv-print__placeholder {
  padding: 28px 12px;
  text-align: center;
  font-size: 13px;
  color: var(--c-muted, #5B5551);
}

.inv-print__filter {
  display: flex;
  gap: 8px;
  padding: 0 4px 12px;
}

.inv-print__filter .cfg-input {
  flex: 1;
  min-width: 0;
}
</style>
