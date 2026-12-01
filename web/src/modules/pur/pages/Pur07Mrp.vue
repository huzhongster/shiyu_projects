<script setup lang="ts">
/**
 * PUR-07 MRP 物料需求运算（PU-006~016）。
 *
 * 运算链路：BOM 逐层展开 → 低层码 → 净需求 → 批量规则 → 提前期倒推。
 * 支持「试算」（不落库）与「正式运算」（落库采购建议），并保留历史运算日志。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import {
  formatDate,
  formatQty,
  formatMoney,
  toNumber,
} from '@/services/financeApi'
import { mrpApi } from '@/services/mrpApi'
import type { MrpMeta, MrpRun, MrpRunRow, MrpTrace } from '@/services/mrpApi'
import { emptyPage } from '@/services/financeApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import PurKpi from '@/modules/pur/components/PurKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/pur/pur.css'

const store = useAppStore()
const router = useRouter()

const meta = useAsyncData<MrpMeta | null>(() => mrpApi.meta(), null)
const scopes = computed(() =>
  meta.data.value?.scopes ?? [
    { value: 'ALL_ORDERS', label: '全部未结订单' },
    { value: 'SELECTED_ORDERS', label: '指定订单' },
    { value: 'SELECTED_MATERIALS', label: '指定物料' },
  ],
)

const form = reactive({ scope: 'ALL_ORDERS', sourceIds: '' })
const running = ref(false)
const result = ref<MrpRun | null>(null)
const traceOpen = ref(false)

function sourceIdList(): number[] {
  return form.sourceIds
    .split(/[,，\s]+/)
    .map((item) => Number.parseInt(item, 10))
    .filter((item) => Number.isFinite(item) && item > 0)
}

function payload(): Record<string, unknown> {
  return {
    scope: form.scope,
    sourceIds: form.scope === 'ALL_ORDERS' ? undefined : sourceIdList(),
  }
}

async function simulate(): Promise<void> {
  running.value = true
  try {
    const data = await mrpApi.simulate(payload())
    result.value = { ...data, trace: data.trace ?? [] }
    store.notify(
      `试算完成：${data.suggestionCount} 条建议，耗时 ${data.durationMs} ms`,
      'success',
    )
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    running.value = false
  }
}

async function doRun(): Promise<void> {
  const scopeLabel = scopes.value.find((item) => item.value === form.scope)?.label
  if (!window.confirm(`按「${scopeLabel}」执行正式 MRP？将落库采购建议。`)) return
  running.value = true
  try {
    const data = await mrpApi.run(payload())
    result.value = { ...data, trace: data.trace ?? [] }
    store.notify(
      `运算完成：生成 ${data.suggestionCount} 条采购建议`,
      'success',
    )
    runs.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    running.value = false
  }
}

/* ------------------------------------------------------------ 建议表 */
const suggestionColumns: TableColumn[] = [
  { key: 'level', title: '层级', width: 68, align: 'right', type: 'number' },
  { key: 'productCode', title: '物料编码', minWidth: 130, primary: true },
  { key: 'productName', title: '物料名称', minWidth: 160 },
  { key: 'grossQty', title: '毛需求', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'onHandQty', title: '现存量', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'inTransitQty', title: '在途', width: 92, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'allocatedQty', title: '已占用', width: 92, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'netQty', title: '净需求', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'suggestQty', title: '建议采购', width: 108, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'lotRuleLabel', title: '批量规则', width: 110 },
  { key: 'needDate', title: '需求日', width: 108, format: (v) => formatDate(v) },
  { key: 'suggestDate', title: '建议下单', width: 108, format: (v) => formatDate(v) },
  { key: 'supplierName', title: '建议供应商', minWidth: 140 },
  { key: 'amount', title: '预估金额', width: 116, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
]

const traceColumns: TableColumn[] = [
  { key: 'level', title: '层', width: 56, align: 'right', type: 'number' },
  { key: 'materialCode', title: '物料', minWidth: 130, primary: true },
  { key: 'materialName', title: '名称', minWidth: 160 },
  { key: 'grossQty', title: '毛需求', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'onHandQty', title: '现存', width: 92, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'safetyStock', title: '安全库存', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'netQty', title: '净需求', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'suggestQty', title: '建议量', width: 100, align: 'right', type: 'number',
    format: (v) => formatQty(v) },
  { key: 'leadTimeDays', title: '提前期', width: 92, align: 'right', type: 'number' },
  { key: 'suggestDate', title: '下单日', width: 108, format: (v) => formatDate(v) },
]

const suggestionRows = computed(() => result.value?.suggestions ?? [])
const traceRows = computed<MrpTrace[]>(() => result.value?.trace ?? [])
const overdueCount = computed(
  () => suggestionRows.value.filter((item) => item.isOverdue).length,
)
const totalAmount = computed(() =>
  suggestionRows.value.reduce((sum, item) => sum + toNumber(item.amount), 0),
)

function toSuggestPage(): void {
  router.push('/pur/PUR-08')
}

/* ------------------------------------------------------------ 运算日志 */
const runsPage = ref(1)
const runs = useAsyncData(
  () => mrpApi.runs({ page: runsPage.value, pageSize: 10 }),
  emptyPage<MrpRunRow>(),
)

const runColumns: TableColumn[] = [
  { key: 'runNo', title: '运算号', minWidth: 170, primary: true },
  { key: 'scopeLabel', title: '范围', minWidth: 130 },
  { key: 'startedAt', title: '开始时间', width: 150, format: (v) => formatDate(v) },
  { key: 'durationMs', title: '耗时(ms)', width: 100, align: 'right', type: 'number' },
  { key: 'orderCount', title: '订单', width: 76, align: 'right', type: 'number' },
  { key: 'suggestionCount', title: '建议', width: 76, align: 'right', type: 'number' },
  { key: 'overdueCount', title: '超期', width: 76, align: 'right', type: 'number' },
  { key: 'statusLabel', title: '状态', width: 96 },
]

async function openRun(raw: Record<string, unknown>): Promise<void> {
  const row = raw as unknown as MrpRunRow
  try {
    const data = await mrpApi.runDetail(row.id)
    result.value = { ...data, trace: data.trace ?? [] }
    store.notify(`已载入 ${row.runNo}`, 'info')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

function changeRunPage(next: number): void {
  runsPage.value = next
  runs.reload()
}

onMounted(() => {
  meta.reload()
  runs.reload()
})
</script>

<template>
  <CfgLayout
    page-id="PUR-07"
    :loading="meta.loading.value && !meta.data.value"
    :error="meta.error.value"
    @retry="meta.reload"
  >
    <template #head>
      <PurKpi label="运算订单" :value="result?.orderCount ?? 0" />
      <PurKpi label="涉及物料" :value="result?.materialCount ?? 0" />
      <PurKpi label="采购建议" :value="result?.suggestionCount ?? 0" tone="brand" />
      <PurKpi label="超期项" :value="overdueCount" tone="danger" />
      <PurKpi label="预估金额" :value="formatMoney(totalAmount)" tone="warn" />
      <PurKpi label="耗时" :value="result?.durationMs ?? 0" unit="ms" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="inbox" @click="runs.reload">刷新日志</CfgButton>
      <CfgButton variant="ghost" icon="layers" :loading="running" @click="simulate">
        试算（不落库）
      </CfgButton>
      <CfgButton variant="soft" icon="factory" :loading="running" @click="doRun">
        执行运算
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">运算范围</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <button
              v-for="scope in scopes"
              :key="scope.value"
              type="button"
              class="cfg-list"
              :class="{ 'is-active': form.scope === scope.value }"
              style="text-align: left; cursor: pointer"
              @click="form.scope = scope.value"
            >
              <strong>{{ scope.label }}</strong>
            </button>
          </div>
          <CfgField
            v-if="form.scope !== 'ALL_ORDERS'"
            :label="form.scope === 'SELECTED_ORDERS' ? '订单 ID' : '物料 ID'"
            hint="逗号分隔，留空则报参数错误"
          >
            <AppInput v-model="form.sourceIds" placeholder="1,2,3" />
          </CfgField>
          <p class="fin-note">
            净需求 = 毛需求 + 安全库存 − 现存量 − 在途 − 在制 + 已占用；
            再按批量规则取整后，用提前期从需求日倒推下单日。
          </p>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">快捷入口</div>
        <div class="cfg-panel__body">
          <CfgButton variant="ghost" block icon="clipboard" @click="toSuggestPage">
            查看采购建议
          </CfgButton>
          <CfgButton variant="ghost" block icon="layers" @click="traceOpen = true">
            低层码展开轨迹（{{ traceRows.length }}）
          </CfgButton>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        {{ result ? `${result.isSimulation ? '试算' : '正式'}运算结果` : '运算结果' }}
        <span class="cfg-muted">
          {{ result?.scopeLabel ?? '' }} · {{ suggestionRows.length }} 条建议
        </span>
      </div>
      <div class="cfg-panel__body">
        <AppTable
          :rows="suggestionRows"
          :columns="suggestionColumns"
          row-key="productId"
          empty="点击「试算」或「执行运算」生成采购建议"
          testid="pur-mrp-suggestions"
        >
          <template #cell-productCode="{ row }">
            <span class="fin-inline">
              <span>{{ row.productCode }}</span>
              <span v-if="row.isOverdue" class="fin-loss">超期</span>
            </span>
          </template>
          <template #cell-suggestQty="{ row }">
            <span class="fin-strong">{{ formatQty(row.suggestQty) }} {{ row.unitName }}</span>
          </template>
        </AppTable>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        最近运算
        <span class="cfg-muted">{{ runs.data.value.total }} 次</span>
      </div>
      <div class="cfg-panel__body">
        <AppTable
          :rows="runs.data.value.list"
          :columns="runColumns"
          row-key="id"
          :loading="runs.loading.value"
          :page-start="(runsPage - 1) * 10"
          empty="还没有运算记录"
          testid="pur-mrp-runs"
          @row-click="openRun"
        />
        <div class="fin-inline" style="margin-top: var(--sp-3)">
          <CfgButton
            variant="ghost"
            size="sm"
            :disabled="runsPage <= 1"
            @click="changeRunPage(runsPage - 1)"
          >上一页</CfgButton>
          <span class="fin-note">
            第 {{ runsPage }} / {{ runs.data.value.totalPages }} 页
          </span>
          <CfgButton
            variant="ghost"
            size="sm"
            :disabled="runsPage >= runs.data.value.totalPages"
            @click="changeRunPage(runsPage + 1)"
          >下一页</CfgButton>
        </div>
      </div>
    </div>
  </CfgLayout>

  <AppDrawer
    :open="traceOpen"
    title="低层码与净需求轨迹"
    :width="640"
    @close="traceOpen = false"
  >
    <p class="fin-note">按低层码从 1 层向下逐层展开，每个物料只运算一次，避免重复计算。</p>
    <AppTable
      :rows="traceRows"
      :columns="traceColumns"
      row-key="materialId"
      empty="还没有展开轨迹，请先运算"
      testid="pur-mrp-trace"
    />
  </AppDrawer>
</template>
