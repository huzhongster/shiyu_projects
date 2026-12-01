<script setup lang="ts">
/**
 * WO-07 流转卡与标签打印（WM-036~038）。
 *
 * 三个设计取舍：
 *
 * 1. **预览即打印**：页面用的就是 `@page { size: Wmm Hmm; margin: 0 }` + 毫米绝对
 *    定位，屏幕上看到的分页、裁切线、条码宽度与实际打印完全一致；不做「打印时
 *    换一套 HTML」的常见做法，避免两套布局漂移。
 * 2. **几何由后端算**：条码/二维码不引第三方库，直接消费 `bars` 与 `cells`，
 *    换码制、加校验位都只改后端。
 * 3. **一次最多 50 张**（后端同限制），产品标签走另一套模板，不混在同一批里。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import type { CSSProperties } from 'vue'
import { useRoute } from 'vue-router'

import LabelSheet from '@/components/business/LabelSheet.vue'
import AppEmpty from '@/components/ui/AppEmpty.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { labelApi } from '@/services/labelApi'
import type { LabelPrintResult, LabelTemplate } from '@/services/labelApi'
import { masterApi } from '@/services/masterApi'
import type { ProductRow } from '@/services/masterTypes'
import { formatQty, workOrderApi } from '@/services/workOrderApi'
import type { WorkOrderRow } from '@/services/workOrderApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import WoKpi from '../components/WoKpi.vue'
import { WO_STATUS_LABELS, woStatusLabel, woStatusTone } from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const route = useRoute()
const store = useAppStore()

const MAX_LABELS = 50
/** CSS 里 1in = 96px，毫米换算成屏幕像素用于算缩放容器尺寸 */
const PX_PER_MM = 96 / 25.4

type Mode = 'WORK_ORDER' | 'PRODUCT'

const mode = ref<Mode>('WORK_ORDER')

/* ------------------------------------------------------------------ 模板 */
const templates = ref<LabelTemplate[]>([])
const templateCode = ref('')
const templatesLoading = ref(false)

const currentTemplate = computed(
  () => templates.value.find((item) => item.code === templateCode.value) ?? null,
)

async function loadTemplates(): Promise<void> {
  templatesLoading.value = true
  try {
    templates.value = await labelApi.templates(mode.value)
    if (!templates.value.some((item) => item.code === templateCode.value)) {
      templateCode.value = templates.value[0]?.code ?? ''
    }
  } catch (err) {
    templates.value = []
    store.notify(errorMessage(err), 'error')
  } finally {
    templatesLoading.value = false
  }
}

/* ------------------------------------------------------------------ 工单选择 */
const selected = ref<WorkOrderRow[]>([])
const selectedIds = computed(() => selected.value.map((row) => row.id))

const candidates = ref<WorkOrderRow[]>([])
const candidateLoading = ref(false)
const candidatePage = ref(1)
const candidatePageSize = ref(10)
const candidateTotal = ref(0)
const candidateKeyword = ref('')
const candidateStatus = ref('')

const PICK_STATUSES = [
  'DRAFT',
  'PLANNED',
  'DISPATCHED',
  'RUNNING',
  'PAUSED',
  'FINISHED',
  'RECEIVED',
  'CANCELLED',
]

function isSelected(id: number): boolean {
  return selected.value.some((row) => row.id === id)
}

function toggleSelect(row: WorkOrderRow): void {
  if (isSelected(row.id)) {
    selected.value = selected.value.filter((item) => item.id !== row.id)
    return
  }
  if (selected.value.length >= MAX_LABELS) {
    store.notify(`一次最多打印 ${MAX_LABELS} 张，请分批处理`, 'warning')
    return
  }
  selected.value = [...selected.value, row]
}

function clearSelection(): void {
  selected.value = []
}

function selectPage(): void {
  const room = MAX_LABELS - selected.value.length
  if (room <= 0) {
    store.notify(`一次最多打印 ${MAX_LABELS} 张，请分批处理`, 'warning')
    return
  }
  const next = candidates.value.filter((row) => !isSelected(row.id)).slice(0, room)
  if (!next.length) {
    store.notify('本页工单都已选中', 'info')
    return
  }
  selected.value = [...selected.value, ...next]
}

async function searchCandidates(): Promise<void> {
  candidateLoading.value = true
  try {
    const page = await workOrderApi.list({
      page: candidatePage.value,
      pageSize: candidatePageSize.value,
      keyword: candidateKeyword.value.trim() || undefined,
      status: candidateStatus.value || undefined,
    })
    candidates.value = page.list
    candidateTotal.value = page.total
  } catch (err) {
    candidates.value = []
    candidateTotal.value = 0
    store.notify(errorMessage(err), 'error')
  } finally {
    candidateLoading.value = false
  }
}

/* ------------------------------------------------------------------ 产品选择 */
const productKeyword = ref('')
const products = ref<ProductRow[]>([])
const productLoading = ref(false)
const productId = ref(0)
const batchNo = ref('')
const qty = ref('')

const currentProduct = computed(
  () => products.value.find((item) => item.id === productId.value) ?? null,
)

async function searchProducts(): Promise<void> {
  productLoading.value = true
  try {
    const page = await masterApi.products({
      keyword: productKeyword.value.trim() || undefined,
      pageSize: 10,
    })
    products.value = page.list
    if (!page.list.some((item) => item.id === productId.value)) {
      productId.value = page.list[0]?.id ?? 0
    }
  } catch (err) {
    products.value = []
    store.notify(errorMessage(err), 'error')
  } finally {
    productLoading.value = false
  }
}

function pickProduct(row: ProductRow): void {
  productId.value = row.id
}

/* ------------------------------------------------------------------ 预览 */
const result = ref<LabelPrintResult | null>(null)
const previewLoading = ref(false)
const previewError = ref('')
let previewSeq = 0
let previewTimer: ReturnType<typeof setTimeout> | undefined

const perPage = computed(() => {
  const grid = result.value?.template.grid
  return grid ? Math.max(1, grid.cols * grid.rows) : 0
})

const pageCount = computed(() => {
  if (!result.value) return 0
  return Math.max(1, Math.ceil(result.value.labels.length / Math.max(1, perPage.value)))
})

async function refreshPreview(): Promise<void> {
  const seq = ++previewSeq
  const template = templateCode.value || undefined

  if (mode.value === 'WORK_ORDER' ? !selected.value.length : !productId.value) {
    result.value = null
    previewError.value = ''
    previewLoading.value = false
    return
  }

  previewLoading.value = true
  previewError.value = ''
  try {
    const data =
      mode.value === 'WORK_ORDER'
        ? await labelApi.workOrders({ ids: selectedIds.value, template })
        : await labelApi.product(productId.value, {
            template,
            batchNo: batchNo.value.trim() || undefined,
            qty: qty.value || undefined,
          })
    if (seq === previewSeq) result.value = data
  } catch (err) {
    if (seq === previewSeq) {
      result.value = null
      previewError.value = errorMessage(err)
    }
  } finally {
    if (seq === previewSeq) previewLoading.value = false
  }
}

function schedulePreview(): void {
  if (previewTimer) clearTimeout(previewTimer)
  previewTimer = setTimeout(() => void refreshPreview(), 240)
}

/* ------------------------------------------------------------------ 缩放 */
const scale = ref(0.8)

function zoom(delta: number): void {
  const next = Math.round((scale.value + delta) * 10) / 10
  scale.value = Math.min(1.5, Math.max(0.4, next))
}

function resetZoom(): void {
  scale.value = 0.8
}

const showBorder = ref(true)
const showFieldLabel = ref(true)

const sheetSize = computed(() => {
  const page = result.value?.template.page
  if (!page) return { w: 0, h: 0 }
  return { w: page.w * PX_PER_MM, h: page.h * PX_PER_MM }
})

const frameStyle = computed<CSSProperties>(() => {
  const count = Math.max(pageCount.value, 1)
  const height = (sheetSize.value.h * count + 16 * (count - 1)) * scale.value
  return {
    width: `${sheetSize.value.w * scale.value}px`,
    height: `${Math.max(0, height)}px`,
  }
})

const innerStyle = computed<CSSProperties>(() => ({
  transform: `scale(${scale.value})`,
  transformOrigin: 'top left',
}))

/* ------------------------------------------------------------------ 打印 */
const PAGE_STYLE_ID = 'wo-label-page-style'

/** `@page` 无法用 CSS 变量，只能按模板动态注入一条规则 */
function ensurePageStyle(width: number, height: number): void {
  let el = document.getElementById(PAGE_STYLE_ID) as HTMLStyleElement | null
  if (!el) {
    el = document.createElement('style')
    el.id = PAGE_STYLE_ID
    document.head.appendChild(el)
  }
  el.textContent = `@page { size: ${width}mm ${height}mm; margin: 0; }`
}

const printing = ref(false)

async function printNow(): Promise<void> {
  if (!result.value || printing.value) return
  printing.value = true
  try {
    ensurePageStyle(result.value.template.page.w, result.value.template.page.h)
    await nextTick()
    window.print()
  } finally {
    printing.value = false
  }
}

/* ------------------------------------------------------------------ 联动 */
watch(selectedIds, schedulePreview)
watch(templateCode, schedulePreview)
watch(mode, async () => {
  result.value = null
  previewError.value = ''
  templateCode.value = ''
  await loadTemplates()
  if (mode.value === 'PRODUCT' && !products.value.length) await searchProducts()
  schedulePreview()
})

watch([productId, batchNo, qty], schedulePreview)

onMounted(async () => {
  await loadTemplates()
  await searchCandidates()

  // 从 WO-05「流转卡打印」跳过来时带了 ?id=，直接选中并出预览
  const id = Number(route.query.id ?? 0)
  if (id > 0) {
    try {
      const detail = await workOrderApi.detail(id)
      selected.value = [detail as unknown as WorkOrderRow]
    } catch (err) {
      store.notify(errorMessage(err), 'error')
    }
  }
})
</script>

<template>
  <CfgLayout page-id="WO-07" :error="previewError" @retry="refreshPreview">
    <template #head>
      <WoKpi label="打印对象" :value="mode === 'WORK_ORDER' ? '流转卡' : '产品标签'" />
      <WoKpi
        label="已选"
        :value="mode === 'WORK_ORDER' ? selected.length : productId ? 1 : 0"
        tone="brand"
      />
      <WoKpi label="每页张数" :value="perPage || '—'" />
      <WoKpi label="总页数" :value="pageCount || '—'" :tone="pageCount > 1 ? 'warn' : 'default'" />
    </template>

    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" :loading="previewLoading" @click="refreshPreview">
        刷新预览
      </CfgButton>
      <CfgButton
        variant="primary"
        icon="clipboard"
        :disabled="!result || previewLoading"
        :loading="printing"
        @click="printNow"
      >
        打印
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">打印对象</div>
        <div class="cfg-panel__body">
          <div class="lp-mode">
            <button
              class="lp-mode__btn"
              :class="{ 'is-on': mode === 'WORK_ORDER' }"
              type="button"
              @click="mode = 'WORK_ORDER'"
            >
              工单流转卡
            </button>
            <button
              class="lp-mode__btn"
              :class="{ 'is-on': mode === 'PRODUCT' }"
              type="button"
              @click="mode = 'PRODUCT'"
            >
              产品标签
            </button>
          </div>

          <div class="cfg-stack" style="margin-top: 12px">
            <CfgField label="标签模板" :hint="currentTemplate?.desc">
              <select v-model="templateCode" class="cfg-select" :disabled="templatesLoading">
                <option v-for="item in templates" :key="item.code" :value="item.code">
                  {{ item.name }}（{{ item.card.w }}×{{ item.card.h }}mm）
                </option>
              </select>
            </CfgField>
            <div v-if="currentTemplate" class="lp-tpl">
              <span>纸张 {{ currentTemplate.page.w }}×{{ currentTemplate.page.h }}mm</span>
              <span>每页 {{ currentTemplate.grid.cols }}×{{ currentTemplate.grid.rows }}</span>
            </div>
          </div>
        </div>
      </div>

      <div v-if="mode === 'WORK_ORDER'" class="cfg-panel">
        <div class="cfg-panel__head">选择工单</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <input
              v-model="candidateKeyword"
              class="cfg-input"
              type="search"
              placeholder="工单号 / 产品名称，回车查询"
              @keyup.enter="candidatePage = 1; searchCandidates()"
            />
            <select
              v-model="candidateStatus"
              class="cfg-select"
              @change="candidatePage = 1; searchCandidates()"
            >
              <option value="">全部状态</option>
              <option v-for="code in PICK_STATUSES" :key="code" :value="code">
                {{ WO_STATUS_LABELS[code] ?? code }}
              </option>
            </select>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="candidatePage = 1; searchCandidates()">
                查询
              </CfgButton>
              <CfgButton variant="ghost" @click="selectPage">全选本页</CfgButton>
            </div>
          </div>

          <div class="lp-pick">
            <label
              v-for="row in candidates"
              :key="row.id"
              class="lp-pick__item"
              :class="{ 'is-on': isSelected(row.id) }"
            >
              <input
                type="checkbox"
                :checked="isSelected(row.id)"
                @change="toggleSelect(row)"
              />
              <span class="lp-pick__main">
                <span class="lp-pick__no">{{ row.woNo }}</span>
                <span class="lp-pick__sub">
                  {{ row.productName || '—' }} · {{ formatQty(row.planQty) }}
                </span>
              </span>
              <AppTag :tone="woStatusTone(row.status)" size="sm">
                {{ row.statusLabel || woStatusLabel(row.status) }}
              </AppTag>
            </label>
            <p v-if="candidateLoading" class="cfg-muted">加载中…</p>
            <p v-else-if="!candidates.length" class="cfg-muted">没有匹配的工单</p>
          </div>

          <AppPagination
            :page="candidatePage"
            :page-size="candidatePageSize"
            :total="candidateTotal"
            :page-sizes="[10, 20, 50]"
            @update:page="(value: number) => { candidatePage = value; searchCandidates() }"
            @update:page-size="(value: number) => { candidatePageSize = value; candidatePage = 1; searchCandidates() }"
          />
        </div>
      </div>

      <div v-else class="cfg-panel">
        <div class="cfg-panel__head">选择产品</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="产品">
              <input
                v-model="productKeyword"
                class="cfg-input"
                placeholder="编码 / 名称，回车查询"
                @keyup.enter="searchProducts"
              />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="searchProducts">查询</CfgButton>
            </div>
          </div>

          <div class="lp-pick">
            <label
              v-for="row in products"
              :key="row.id"
              class="lp-pick__item"
              :class="{ 'is-on': row.id === productId }"
            >
              <input type="radio" :checked="row.id === productId" @change="pickProduct(row)" />
              <span class="lp-pick__main">
                <span class="lp-pick__no">{{ row.name }}</span>
                <span class="lp-pick__sub">{{ row.code }}{{ row.spec ? ` · ${row.spec}` : '' }}</span>
              </span>
            </label>
            <p v-if="productLoading" class="cfg-muted">加载中…</p>
            <p v-else-if="!products.length" class="cfg-muted">没有匹配的产品</p>
          </div>

          <div v-if="currentProduct" class="lp-tpl" style="margin-top: 10px">
            <span>已选 {{ currentProduct.name }}</span>
            <span>{{ currentProduct.code }}</span>
          </div>

          <div class="cfg-stack" style="margin-top: 12px">
            <CfgField label="批次号" hint="留空则使用产品编码">
              <input v-model="batchNo" class="cfg-input" placeholder="如 B20261102001" />
            </CfgField>
            <CfgField label="数量">
              <input v-model="qty" class="cfg-input" type="number" min="0" placeholder="可选" />
            </CfgField>
          </div>
        </div>
      </div>

      <div v-if="mode === 'WORK_ORDER' && selected.length" class="cfg-panel">
        <div class="cfg-panel__head">
          已选工单
          <span class="cfg-list__count">{{ selected.length }} / {{ MAX_LABELS }}</span>
        </div>
        <div class="cfg-panel__body">
          <div class="lp-chosen">
            <span v-for="row in selected" :key="row.id" class="lp-chip">
              {{ row.woNo }}
              <button class="lp-chip__x" type="button" title="移除" @click="toggleSelect(row)">
                ×
              </button>
            </span>
          </div>
          <CfgButton variant="ghost" size="sm" icon="trash" @click="clearSelection">
            清空选择
          </CfgButton>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">打印提示</div>
        <div class="cfg-panel__body">
          <p class="wo-toolbar-note">
            打印时请选择<b>「实际大小 / 100%」</b>，并关闭「适应页面宽度」，否则打印机
            会整体缩放，导致条码被压缩后扫不出来。
          </p>
          <p class="wo-toolbar-note">
            流转卡为 A4 四联套打，卡片边框即裁切线；打完沿边框裁开即可随工单流转。
          </p>
        </div>
      </div>
    </template>

    <div class="lp-stage">
      <div class="lp-toolbar">
        <div class="lp-zoom">
          <button class="lp-zoom__btn" type="button" title="缩小" @click="zoom(-0.1)">−</button>
          <button class="lp-zoom__value" type="button" title="重置" @click="resetZoom">
            {{ Math.round(scale * 100) }}%
          </button>
          <button class="lp-zoom__btn" type="button" title="放大" @click="zoom(0.1)">＋</button>
        </div>
        <label class="lp-switch">
          <input v-model="showBorder" type="checkbox" />
          显示裁切线
        </label>
        <label class="lp-switch">
          <input v-model="showFieldLabel" type="checkbox" />
          显示字段名
        </label>
        <span v-if="result" class="lp-toolbar__count">
          共 {{ result.labels.length }} 张 / {{ pageCount }} 页
        </span>
      </div>

      <div v-if="previewLoading && !result" class="lp-loading">正在生成预览…</div>

      <AppEmpty
        v-else-if="!result"
        :title="
          mode === 'WORK_ORDER'
            ? '还没有选择工单'
            : '还没有选择产品'
        "
        description="在左侧勾选要打印的对象，右侧会实时生成与打印完全一致的预览。"
      />

      <div v-else class="lp-frame-wrap">
        <div class="lp-frame" :style="frameStyle">
          <div class="lp-frame__inner" :style="innerStyle">
            <LabelSheet :result="result" :border="showBorder" :show-field-label="showFieldLabel" />
          </div>
        </div>
      </div>
    </div>
  </CfgLayout>

  <Teleport to="body">
    <div v-if="result" class="wo-label-print">
      <LabelSheet :result="result" border show-field-label />
    </div>
  </Teleport>
</template>

<style scoped>
/* ------------------------------------------------------------------ 模式切换 */
.lp-mode {
  display: flex;
  gap: 4px;
  padding: 3px;
  background: var(--bg-subtle, #f3f6f9);
  border-radius: 8px;
}

.lp-mode__btn {
  flex: 1;
  padding: 7px 8px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary, #5b6b7c);
  font-size: 13px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, box-shadow 0.15s;
}

.lp-mode__btn.is-on {
  background: #fff;
  color: var(--brand-600, #D9540F);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(16, 30, 48, 0.12);
}

.lp-tpl {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-tertiary, #8b98a8);
}

/* ------------------------------------------------------------------ 工单选择 */
.lp-pick {
  max-height: 300px;
  margin-top: 10px;
  overflow-y: auto;
  border: 1px solid var(--border-subtle, #e6ebf1);
  border-radius: 8px;
}

.lp-pick__item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-subtle, #eef2f6);
  cursor: pointer;
  transition: background 0.12s;
}

.lp-pick__item:last-child {
  border-bottom: none;
}

.lp-pick__item:hover {
  background: var(--bg-hover, #f7fafc);
}

.lp-pick__item.is-on {
  background: var(--brand-50, #FFF4EC);
}

.lp-pick__main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.lp-pick__no {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary, #1b2733);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lp-pick__sub {
  font-size: 12px;
  color: var(--text-tertiary, #8b98a8);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ------------------------------------------------------------------ 已选 */
.lp-chosen {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}

.lp-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 6px 3px 8px;
  border-radius: 999px;
  background: var(--brand-50, #FFF4EC);
  color: var(--brand-700, #8C3305);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.lp-chip__x {
  border: none;
  background: transparent;
  color: inherit;
  font-size: 14px;
  line-height: 1;
  padding: 0;
  cursor: pointer;
  opacity: 0.65;
}

.lp-chip__x:hover {
  opacity: 1;
}

/* ------------------------------------------------------------------ 预览区 */
.lp-stage {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border-radius: 12px;
  background: var(--bg-subtle, #eef2f6);
  min-height: 480px;
}

.lp-toolbar {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--text-secondary, #5b6b7c);
}

.lp-zoom {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--border-subtle, #dbe3ec);
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}

.lp-zoom__btn {
  width: 30px;
  height: 28px;
  border: none;
  background: #fff;
  color: inherit;
  font-size: 15px;
  cursor: pointer;
}

.lp-zoom__btn:hover {
  background: var(--bg-hover, #f2f6fa);
}

.lp-zoom__value {
  width: 54px;
  height: 28px;
  border: none;
  border-left: 1px solid var(--border-subtle, #dbe3ec);
  border-right: 1px solid var(--border-subtle, #dbe3ec);
  background: #fff;
  color: inherit;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
}

.lp-switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  user-select: none;
}

.lp-toolbar__count {
  margin-left: auto;
  color: var(--text-tertiary, #8b98a8);
  font-variant-numeric: tabular-nums;
}

.lp-frame-wrap {
  display: flex;
  justify-content: center;
  overflow: auto;
  padding-bottom: 4px;
}

.lp-frame {
  position: relative;
  flex: none;
}

.lp-frame__inner {
  position: absolute;
  top: 0;
  left: 0;
}

.lp-loading {
  padding: 64px 0;
  text-align: center;
  color: var(--text-tertiary, #8b98a8);
}
</style>

<style>
/* 打印根节点：屏幕上不占位，打印时独占整页 */
.wo-label-print {
  display: none;
}

@media print {
  body > *:not(.wo-label-print) {
    display: none !important;
  }

  .wo-label-print {
    display: block !important;
  }

  html,
  body {
    margin: 0 !important;
    padding: 0 !important;
    background: #fff !important;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
}
</style>
