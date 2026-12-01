<script setup lang="ts">
/**
 * SAL-08 报价工作台
 *
 * 三栏联动的快速报价流程：
 * 左「询价录入」——粘贴客户询价文本 → AI 识别（`/ai/parse-inquiry`）→ 行级产品匹配；
 * 中「报价行与成本」——逐行选产品/数量 → 实时试算（`/preview`）展开 BOM 成本；
 * 右「建议价与毛利」——保底价/建议价/历史区间 + AI 解释（`/ai/explain`）。
 * 最终一次性 `POST /sales/quotations` 生成草稿报价单，再进入 SAL-07 走审批。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import {
  fetchOptions,
  formatDate,
  formatMoney,
  formatQty,
  toNumber,
} from '@/services/salesApi'
import type { ApiOption } from '@/services/salesApi'
import { quotationApi } from '@/services/quotationApi'
import { COST_CATEGORY, COST_SOURCE } from '@/services/quotationTypes'
import type {
  AiExplainResult,
  InquiryLine,
  InquiryParseResult,
  QuotePreview,
  SimilarResult,
} from '@/services/quotationTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import SalKpi from '@/modules/sal/components/SalKpi.vue'
import '@/modules/cfg/cfg.css'
import '@/modules/sal/sal.css'

const store = useAppStore()
const router = useRouter()

function pct(value: unknown): string {
  return `${(toNumber(value) * 100).toFixed(2)}%`
}

const customers = ref<ApiOption[]>([])
const products = ref<ApiOption[]>([])

const form = reactive({
  customerId: '' as string | number,
  inquiryNo: '',
  currency: 'CNY',
  taxRate: 13 as string | number,
  validDays: 30 as string | number,
  minMarginRate: '' as string | number,
})

/* ---------------------------------------------------------------- 报价行 */
interface WorkLine {
  key: number
  productId: string | number
  qty: string | number
  price: string | number
}

let keySeq = 1
const workLines = ref<WorkLine[]>([{ key: keySeq, productId: '', qty: 1, price: '' }])
const activeKey = ref(keySeq)

const activeLine = computed(
  () => workLines.value.find((line) => line.key === activeKey.value) ?? null,
)
const pricedCount = computed(
  () => workLines.value.filter((line) => line.productId !== '' && toNumber(line.qty) > 0).length,
)
const draftAmount = computed(() =>
  workLines.value.reduce((sum, line) => sum + toNumber(line.qty) * toNumber(line.price), 0),
)

function addLine(): void {
  keySeq += 1
  workLines.value.push({ key: keySeq, productId: '', qty: 1, price: '' })
  activeKey.value = keySeq
}

function removeLine(key: number): void {
  workLines.value = workLines.value.filter((line) => line.key !== key)
  if (!workLines.value.length) addLine()
  if (activeKey.value === key) activeKey.value = workLines.value[0]?.key ?? 0
}

function onRowClick(row: Record<string, unknown>): void {
  activeKey.value = Number(row.key)
}

/** 行内「试算」：先切到该行，再立刻按当前输入重算。 */
function pick(key: number | string): void {
  activeKey.value = Number(key)
  void runPreview()
}

const lineCountLabel = computed(() => ` / ${workLines.value.length}`)

/* ------------------------------------------------------------ 试算与成本 */
const preview = ref<QuotePreview | null>(null)
const previewLoading = ref(false)
const previewError = ref('')

const costItems = computed(() => preview.value?.cost.items ?? [])
const historyRows = computed(() => preview.value?.history ?? [])
const advice = computed(() => preview.value?.advice ?? null)
const RESOLVE_SOURCE_LABELS: Record<string, string> = {
  PRICE_LIST: '客户价目表命中',
  HISTORY: '历史成交价参考',
  NONE: '无可用价格，需手工填写',
}
const resolveLabel = computed(() => {
  const source = preview.value?.resolve?.source ?? ''
  return RESOLVE_SOURCE_LABELS[source] ?? (source || '—')
})

async function runPreview(): Promise<void> {
  const line = activeLine.value
  if (!line || line.productId === '' || !(toNumber(line.qty) > 0)) {
    preview.value = null
    previewError.value = ''
    return
  }
  previewLoading.value = true
  previewError.value = ''
  try {
    const result = await quotationApi.preview({
      productId: Number(line.productId),
      customerId: form.customerId ? Number(form.customerId) : undefined,
      qty: toNumber(line.qty),
      price: toNumber(line.price) > 0 ? toNumber(line.price) : undefined,
    })
    preview.value = result
    if (!(toNumber(line.price) > 0)) line.price = result.price
  } catch (error) {
    preview.value = null
    previewError.value = errorMessage(error)
  } finally {
    previewLoading.value = false
  }
}

let previewTimer: ReturnType<typeof setTimeout> | undefined
watch(
  () => [activeLine.value?.productId, activeLine.value?.qty] as const,
  () => {
    if (previewTimer) clearTimeout(previewTimer)
    previewTimer = setTimeout(() => void runPreview(), 320)
  },
)

/* ------------------------------------------------------------ AI 询价识别 */
const inquiryText = ref('')
const parsing = ref(false)
const parsed = ref<InquiryParseResult | null>(null)

async function runParse(): Promise<void> {
  if (!inquiryText.value.trim()) {
    store.notify('请先粘贴客户询价内容', 'warning')
    return
  }
  parsing.value = true
  try {
    parsed.value = await quotationApi.aiParseInquiry({
      text: inquiryText.value,
      customerId: form.customerId ? Number(form.customerId) : undefined,
    })
    if (parsed.value.degraded) {
      store.notify('大模型不可用，已用规则引擎给出候选行，可人工修正', 'warning')
    } else {
      store.notify(`识别出 ${parsed.value.lines.length} 行询价`, 'success')
    }
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    parsing.value = false
  }
}

function adoptLine(item: InquiryLine): void {
  if (!item.matchedProductId) {
    store.notify('请先为该行选择匹配产品', 'warning')
    return
  }
  keySeq += 1
  workLines.value.push({
    key: keySeq,
    productId: item.matchedProductId,
    qty: item.qty ?? 1,
    price: item.suggestPrice ?? '',
  })
  activeKey.value = keySeq
  void runPreview()
}

function adoptAll(): void {
  const lines = (parsed.value?.lines ?? []).filter((item) => item.matchedProductId)
  if (!lines.length) {
    store.notify('没有可直接采用的匹配行', 'warning')
    return
  }
  lines.forEach((item) => adoptLine(item))
}

/* ------------------------------------------------------------- 相似产品 */
const similarKeyword = ref('')
const similarLoading = ref(false)
const similar = ref<SimilarResult | null>(null)

async function runSimilar(): Promise<void> {
  const keyword = similarKeyword.value.trim()
  if (!keyword) {
    store.notify('请输入产品名称关键字', 'warning')
    return
  }
  similarLoading.value = true
  try {
    similar.value = await quotationApi.aiSimilarProducts({
      keyword,
      customerId: form.customerId ? Number(form.customerId) : undefined,
      limit: 5,
    })
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    similarLoading.value = false
  }
}

/* ---------------------------------------------------------------- AI 解释 */
const explain = ref<AiExplainResult | null>(null)
const explaining = ref(false)

async function runExplain(): Promise<void> {
  const line = activeLine.value
  if (!line || line.productId === '') {
    store.notify('请先选择一条报价行的产品', 'warning')
    return
  }
  explaining.value = true
  try {
    explain.value = await quotationApi.aiExplain({
      productId: Number(line.productId),
      customerId: form.customerId ? Number(form.customerId) : undefined,
      qty: toNumber(line.qty) || 1,
      price: toNumber(line.price) || undefined,
      minMarginRate: toNumber(form.minMarginRate) > 0 ? toNumber(form.minMarginRate) / 100 : 0,
    })
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    explaining.value = false
  }
}

watch(() => activeLine.value?.productId, () => {
  explain.value = null
})

/* -------------------------------------------------------------- 生成报价单 */
const saving = ref(false)

function canGenerate(): boolean {
  return workLines.value.some(
    (line) => line.productId !== '' && toNumber(line.qty) > 0,
  )
}

async function generate(): Promise<void> {
  const lines = workLines.value
    .filter((line) => line.productId !== '' && toNumber(line.qty) > 0)
    .map((line) => ({
      productId: Number(line.productId),
      qty: toNumber(line.qty),
      price: toNumber(line.price) > 0 ? toNumber(line.price) : null,
    }))
  if (!lines.length) {
    store.notify('请至少配置一条报价行', 'warning')
    return
  }
  saving.value = true
  try {
    const created = await quotationApi.create({
      customerId: form.customerId ? Number(form.customerId) : null,
      inquiryNo: form.inquiryNo.trim() || null,
      currency: form.currency,
      taxRate: toNumber(form.taxRate),
      validDays: toNumber(form.validDays) > 0 ? toNumber(form.validDays) : null,
      minMarginRate: toNumber(form.minMarginRate) > 0 ? toNumber(form.minMarginRate) / 100 : 0,
      lines,
    })
    store.notify(`报价单 ${created.quoteNo} 已生成`, 'success')
    await router.push('/sal/SAL-07')
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    saving.value = false
  }
}

function resetAll(): void {
  keySeq += 1
  workLines.value = [{ key: keySeq, productId: '', qty: 1, price: '' }]
  activeKey.value = keySeq
  preview.value = null
  previewError.value = ''
  parsed.value = null
  similar.value = null
  similarKeyword.value = ''
  explain.value = null
  inquiryText.value = ''
  form.inquiryNo = ''
}

onMounted(async () => {
  const [customerList, productList] = await Promise.all([
    fetchOptions('customer').catch(() => []),
    fetchOptions('product').catch(() => []),
  ])
  customers.value = customerList
  products.value = productList
})
</script>

<template>
  <CfgLayout page-id="SAL-08">
    <template #head>
      <SalKpi label="报价行" :value="pricedCount" :unit="lineCountLabel" />
      <SalKpi label="参考合计" :value="formatMoney(draftAmount)" tone="brand" />
      <SalKpi
        v-if="advice"
        label="当前行毛利率"
        :value="pct(advice.grossMargin)"
        :tone="advice.belowFloor ? 'danger' : 'default'"
      />
      <SalKpi v-if="advice" label="保底价" :value="formatMoney(advice.floorPrice)" />
      <span class="cfg-muted">先选产品与数量，系统自动取价 + 展开 BOM 成本 + 给出建议价。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="reset" @click="resetAll">清空</CfgButton>
      <CfgButton variant="ghost" icon="refresh" :loading="previewLoading" @click="runPreview">
        重新试算
      </CfgButton>
      <CfgButton
        variant="primary"
        icon="check"
        :loading="saving"
        :disabled="!canGenerate()"
        @click="generate"
      >
        生成报价单
      </CfgButton>
    </template>

    <!-- 左：询价录入 -->
    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">询价信息</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="客户">
              <select v-model="form.customerId" class="cfg-select">
                <option value="">临时客户</option>
                <option v-for="item in customers" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="询价单号">
              <input v-model="form.inquiryNo" class="cfg-input" type="text" placeholder="客户询价编号" />
            </CfgField>
            <div class="sal-form-grid">
              <CfgField label="币种">
                <select v-model="form.currency" class="cfg-select">
                  <option value="CNY">CNY</option>
                  <option value="USD">USD</option>
                  <option value="EUR">EUR</option>
                  <option value="HKD">HKD</option>
                </select>
              </CfgField>
              <CfgField label="税率(%)">
                <input v-model="form.taxRate" class="cfg-input" type="number" min="0" max="100" step="0.01" />
              </CfgField>
              <CfgField label="有效天数">
                <input v-model="form.validDays" class="cfg-input" type="number" min="1" step="1" />
              </CfgField>
              <CfgField label="最低毛利率(%)">
                <input
                  v-model="form.minMarginRate"
                  class="cfg-input"
                  type="number"
                  min="0"
                  max="99"
                  step="0.01"
                  placeholder="例如 15"
                />
              </CfgField>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          AI 询价识别
          <span v-if="parsed?.degraded" class="cfg-muted">规则降级</span>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <textarea
              v-model="inquiryText"
              class="cfg-input"
              rows="5"
              placeholder="粘贴客户询价文本，例如：&#10;M6 内六角螺丝 1000 个&#10;不锈钢支架 A 型 200 件"
            />
            <div class="cfg-inline">
              <CfgButton variant="soft" icon="grid" :loading="parsing" @click="runParse">
                AI 识别询价
              </CfgButton>
              <CfgButton
                v-if="parsed?.lines.length"
                variant="ghost"
                icon="check"
                @click="adoptAll"
              >
                全部采用
              </CfgButton>
            </div>
            <div v-if="parsed" class="cfg-stack">
              <div
                v-for="(item, index) in parsed.lines"
                :key="index"
                class="cfg-panel"
                style="box-shadow: none"
              >
                <div class="cfg-panel__body">
                  <div class="cfg-stack">
                    <div class="cfg-inline" style="justify-content: space-between">
                      <span>{{ item.productName || '未识别品名' }}</span>
                      <span class="cfg-muted">{{ formatQty(item.qty) }} {{ item.unitName || '' }}</span>
                    </div>
                    <select v-model="item.matchedProductId" class="cfg-select">
                      <option value="">选择匹配产品</option>
                      <option
                        v-for="candidate in item.candidates"
                        :key="candidate.productId"
                        :value="candidate.productId"
                      >
                        {{ candidate.productName }}（{{ candidate.productCode }}，匹配
                        {{ pct(candidate.score) }}）
                      </option>
                    </select>
                    <div class="cfg-inline" style="justify-content: space-between">
                      <span class="cfg-muted">
                        <template v-if="item.suggestPrice">
                          建议价 {{ formatMoney(item.suggestPrice) }}
                        </template>
                        <template v-else>暂无取价</template>
                      </span>
                      <CfgAction tone="brand" @click="adoptLine(item)">采用</CfgAction>
                    </div>
                  </div>
                </div>
              </div>
              <div v-if="!parsed.lines.length" class="cfg-muted">未识别出有效询价行，请检查文本格式。</div>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">相似产品推荐</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="cfg-inline">
              <input
                v-model="similarKeyword"
                class="cfg-input"
                type="search"
                placeholder="产品名称 / 规格关键字"
                @keyup.enter="runSimilar"
              />
              <CfgButton variant="soft" :loading="similarLoading" @click="runSimilar">搜索</CfgButton>
            </div>
            <div v-for="item in similar?.items ?? []" :key="item.productId" class="cfg-kv">
              <span class="cfg-kv__label">{{ item.productName }}</span>
              <span class="cfg-kv__value">
                {{ formatMoney(item.standardCost) }} · 相似度 {{ pct(item.score) }}
              </span>
            </div>
            <div v-if="similar && !similar.items.length" class="cfg-muted">没有相似产品。</div>
          </div>
        </div>
      </div>
    </template>

    <!-- 中：报价行 + 成本 -->
    <div class="cfg-panel">
      <div class="cfg-panel__head">
        报价行
        <span class="cfg-muted">单价留空则按价目表自动取价</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="workLines"
          :columns="[
            { key: 'productId', title: '产品', minWidth: 240 },
            { key: 'qty', title: '数量', width: 110 },
            { key: 'price', title: '含税单价', width: 130 },
            { key: 'amount', title: '金额', width: 130, align: 'right' },
            { key: 'ops', title: '', width: 96 },
          ]"
          row-key="key"
          empty="请添加报价行"
          testid="sal-quote-worklines"
          @row-click="onRowClick"
        >
          <template #cell-productId="{ row }">
            <select v-model="row.productId" class="cfg-select" @focus="activeKey = row.key">
              <option value="">选择产品</option>
              <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
            </select>
          </template>
          <template #cell-qty="{ row }">
            <input v-model="row.qty" class="cfg-input" type="number" min="0.0001" step="1" />
          </template>
          <template #cell-price="{ row }">
            <input
              v-model="row.price"
              class="cfg-input"
              type="number"
              min="0"
              step="0.01"
              placeholder="自动取价"
            />
          </template>
          <template #cell-amount="{ row }">
            <span class="cfg-mono">
              {{ toNumber(row.price) > 0 ? formatMoney(toNumber(row.qty) * toNumber(row.price)) : '待取价' }}
            </span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click.stop="pick(row.key)">试算</CfgAction>
              <CfgAction tone="danger" @click.stop="removeLine(row.key)">删除</CfgAction>
            </div>
          </template>
        </AppTable>
      </div>
      <div class="cfg-panel__body cfg-inline" style="justify-content: space-between">
        <CfgButton variant="soft" icon="plus" @click="addLine">添加报价行</CfgButton>
        <span class="sal-total">
          参考合计 <b>{{ formatMoney(draftAmount) }}</b>
        </span>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        成本构成
        <span v-if="preview" class="cfg-muted">
          单位成本 {{ formatMoney(preview.cost.unitCost) }} · 合计
          {{ formatMoney(preview.cost.total) }} · 交期 {{ preview.cost.leadDays }} 天
        </span>
        <span v-else-if="previewLoading" class="cfg-muted">试算中…</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <div v-if="previewError" class="cfg-alert cfg-alert--danger">
          <span class="cfg-alert__text">{{ previewError }}</span>
        </div>
        <AppTable
          :rows="costItems"
          :columns="[
            { key: 'category', title: '类别', width: 110 },
            { key: 'itemName', title: '成本项', minWidth: 220 },
            { key: 'qty', title: '用量', width: 100, align: 'right', type: 'number' },
            { key: 'unit', title: '单位', width: 80 },
            { key: 'unitCost', title: '单价', width: 110, align: 'right', type: 'number' },
            { key: 'amount', title: '金额', width: 120, align: 'right', type: 'number' },
            { key: 'source', title: '来源', width: 130 },
          ]"
          row-key="itemName"
          :show-index="false"
          empty="选择产品后自动展开 BOM 成本"
        >
          <template #cell-category="{ row }">{{ COST_CATEGORY[row.category] ?? row.category }}</template>
          <template #cell-itemName="{ row }">
            <div>{{ row.itemName || '—' }}</div>
            <div v-if="row.itemCode" class="cfg-muted">{{ row.itemCode }}</div>
          </template>
          <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
          <template #cell-unitCost="{ row }">{{ formatMoney(row.unitCost) }}</template>
          <template #cell-amount="{ row }">
            <span class="cfg-mono">{{ formatMoney(row.amount) }}</span>
          </template>
          <template #cell-source="{ row }">
            <span class="cfg-muted">{{ COST_SOURCE[row.source] ?? row.source ?? '—' }}</span>
          </template>
        </AppTable>
      </div>
    </div>

    <!-- 右：建议价与 AI -->
    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          价格建议
          <span v-if="preview" class="cfg-muted">{{ preview.productName }}</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!advice" class="cfg-muted">选择一条报价行后显示建议价。</div>
          <div v-else class="cfg-stack">
            <div class="cfg-kv">
              <span class="cfg-kv__label">当前报价</span>
              <span class="cfg-kv__value cfg-mono">{{ formatMoney(advice.price) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">单位成本</span>
              <span class="cfg-kv__value cfg-mono">{{ formatMoney(advice.cost) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">毛利率</span>
              <span class="cfg-kv__value">{{ pct(advice.grossMargin) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">底线毛利率</span>
              <span class="cfg-kv__value">{{ pct(advice.minMarginRate) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">保底价</span>
              <span class="cfg-kv__value cfg-mono">{{ formatMoney(advice.floorPrice) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">上限参考</span>
              <span class="cfg-kv__value cfg-mono">{{ formatMoney(advice.ceilingPrice) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">距保底价</span>
              <span class="cfg-kv__value">{{ formatMoney(advice.gapToFloor) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">历史区间</span>
              <span class="cfg-kv__value">
                {{ advice.historyCount ? `${formatMoney(advice.historyMin)} ~ ${formatMoney(advice.historyMax)}` : '无历史价' }}
              </span>
            </div>
            <div v-if="advice.belowFloor" class="cfg-alert cfg-alert--danger">
              <span class="cfg-alert__text">当前报价低于保底价，提交流程会被拦截。</span>
            </div>
            <div v-if="preview?.resolve?.source === 'NONE'" class="sal-note">
              该产品没有价目表 / 历史成交价可用，请直接在报价行手工填写单价。
            </div>
            <div class="sal-note">取价来源：{{ resolveLabel }}</div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          AI 报价解释
          <span v-if="explain?.degraded" class="cfg-muted">已降级</span>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgButton variant="soft" icon="grid" :loading="explaining" @click="runExplain">
              生成解释
            </CfgButton>
            <div v-if="explain" class="sal-note">{{ explain.narrative }}</div>
            <div v-else class="cfg-muted">把规则算出的取价、成本、毛利翻译成一段可读说明。</div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">历史成交价</div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="historyRows"
            :columns="[
              { key: 'refNo', title: '单据号', minWidth: 140 },
              { key: 'refPrice', title: '单价', width: 100, align: 'right', type: 'number' },
              { key: 'refDate', title: '日期', width: 110 },
            ]"
            row-key="refNo"
            :show-index="false"
            empty="暂无历史成交"
          >
            <template #cell-refPrice="{ row }">
              <span class="cfg-mono">{{ formatMoney(row.refPrice) }}</span>
            </template>
            <template #cell-refDate="{ row }">{{ formatDate(row.refDate) }}</template>
          </AppTable>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
