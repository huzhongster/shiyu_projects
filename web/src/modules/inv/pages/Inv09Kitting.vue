<script setup lang="ts">
/**
 * INV-09 齐套计算
 *
 * - 按工单：`GET /stock/kitting/{woId}` 返回工单物料齐套结果（AC-INV-020）
 * - 按产品：`POST /stock/kitting` 按 BOM 展开（maxLevel 层）汇总可用量并给出缺口
 *
 * 齐套三态：齐套（可开工）/ 缺料（有缺口但库存 > 0）/ 无料（库存为 0）。
 * 缺口可直接跳转采购建议（PUR-05）或工单（WO-01）。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { fetchOptions, formatQty, inventoryApi, toNumber } from '@/services/inventoryApi'
import type { ApiOption } from '@/services/inventoryApi'
import type { InvKittingLine, InvKittingResult, InvKittingWo } from '@/services/inventoryTypes'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const store = useAppStore()
const router = useRouter()

const products = ref<ApiOption[]>([])
const form = reactive({
  productId: '' as string | number,
  qty: 1,
  maxLevel: 3,
  includeOnTheWay: false,
})
const woId = ref<string>('')

const result = ref<InvKittingResult | null>(null)
const resultLoading = ref(false)
const resultError = ref('')

const woResult = ref<InvKittingWo | null>(null)
const woLoading = ref(false)
const woError = ref('')

const summary = computed(() => result.value?.summary ?? null)
const shortageLines = computed(() =>
  (result.value?.lines ?? []).filter((line) => toNumber(line.shortageQty) > 0),
)
const woShortageItems = computed(() =>
  (woResult.value?.items ?? []).filter((item) => toNumber(item.shortageQty) > 0),
)

const columns: TableColumn[] = [
  { key: 'levelNo', title: '层级', width: 88 },
  { key: 'product', title: '物料', minWidth: 208 },
  { key: 'needQty', title: '需求量', width: 104, align: 'right', type: 'number' },
  { key: 'stockQty', title: '结存', width: 96, align: 'right', type: 'number' },
  { key: 'availableQty', title: '可用量', width: 100, align: 'right', type: 'number' },
  { key: 'shortageQty', title: '缺口', width: 100, align: 'right', type: 'number' },
  { key: 'state', title: '齐套状态', width: 108 },
]

function stateOf(line: InvKittingLine): string {
  if (line.kitted) return '齐套'
  if (toNumber(line.availableQty) <= 0) return '无料'
  return '缺料'
}

function stateClass(line: InvKittingLine): string {
  if (line.kitted) return 'inv-diff-up'
  if (toNumber(line.availableQty) <= 0) return 'inv-shortage'
  return 'cfg-danger'
}

async function calc(): Promise<void> {
  if (!form.productId) {
    resultError.value = '请选择产品'
    return
  }
  resultLoading.value = true
  resultError.value = ''
  try {
    result.value = await inventoryApi.kittingCalc({
      productId: Number(form.productId),
      qty: Number(form.qty) || 1,
      maxLevel: Number(form.maxLevel) || 3,
      includeOnTheWay: form.includeOnTheWay,
    })
    store.notify(
      result.value.summary.kitted ? '齐套完成：物料齐全' : `齐套完成：${result.value.summary.shortageLines} 行存在缺口`,
      result.value.summary.kitted ? 'success' : 'warning',
    )
  } catch (error) {
    result.value = null
    resultError.value = errorMessage(error)
  } finally {
    resultLoading.value = false
  }
}

async function loadWo(): Promise<void> {
  const id = Number(woId.value)
  if (!id) {
    woError.value = '请输入工单 ID'
    return
  }
  woLoading.value = true
  woError.value = ''
  try {
    woResult.value = await inventoryApi.kittingOfWo(id)
  } catch (error) {
    woResult.value = null
    woError.value = errorMessage(error)
  } finally {
    woLoading.value = false
  }
}

function goReplenish(): void {
  router.push('/pur/PUR-05')
}

function goWorkOrder(): void {
  router.push('/wo/WO-01')
}

onMounted(async () => {
  products.value = await fetchOptions('product')
  form.productId = products.value[0]?.id ?? ''
})
</script>

<template>
  <CfgLayout page-id="INV-09">
    <template #head>
      <InvKpi label="展开层数" :value="form.maxLevel" />
      <InvKpi
        label="齐套行数"
        :value="summary ? `${summary.totalLines - summary.shortageLines}/${summary.totalLines}` : '—'"
        tone="brand"
      />
      <InvKpi label="缺口行" :value="summary?.shortageLines ?? 0" tone="warn" />
      <InvKpi
        label="齐套结论"
        :value="summary ? (summary.kitted ? '可开工' : '待补料') : '—'"
        :tone="summary?.kitted ? 'brand' : 'danger'"
      />
      <span class="cfg-muted">
        需求 = 计划数量 × 单位用量 ÷ 基准数量 × (1 + 损耗率)；可用量 = Σ(结存 − 锁定)。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="file" @click="goWorkOrder">工单列表</CfgButton>
      <CfgButton variant="soft" icon="inbox" @click="goReplenish">采购建议</CfgButton>
      <CfgButton variant="primary" icon="refresh" :loading="resultLoading" @click="calc">
        计算齐套
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">按产品计算</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="产品" required>
              <select v-model="form.productId" class="cfg-select">
                <option v-for="item in products" :key="item.id" :value="item.id">
                  {{ item.code }} · {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="计划数量">
              <input v-model="form.qty" class="cfg-input" type="number" min="1" step="1" />
            </CfgField>
            <CfgField label="BOM 展开层数" hint="默认 3 层，最大 9 层">
              <input v-model="form.maxLevel" class="cfg-input" type="number" min="1" max="9" />
            </CfgField>
            <label class="cfg-inline">
              <input v-model="form.includeOnTheWay" type="checkbox" />
              <span>计入在途数量</span>
            </label>
            <div v-if="resultError" class="cfg-danger">{{ resultError }}</div>
            <CfgButton variant="primary" icon="layers" :loading="resultLoading" @click="calc">
              计算
            </CfgButton>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">按工单查询</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="工单 ID">
              <input
                v-model="woId"
                class="cfg-input"
                type="number"
                placeholder="如 1"
                @keyup.enter="loadWo"
              />
            </CfgField>
            <div v-if="woError" class="cfg-danger">{{ woError }}</div>
            <CfgButton variant="soft" icon="clipboard" :loading="woLoading" @click="loadWo">
              查询工单齐套
            </CfgButton>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        工单齐套
        <span class="cfg-muted">
          {{ woResult ? `${woResult.woNo} · ${woResult.ready ? '齐套' : `缺 ${woShortageItems.length} 项`}` : '未查询' }}
        </span>
      </div>
      <div class="cfg-panel__body">
        <table v-if="woResult" class="cfg-table" data-testid="inv-kitting-wo">
          <thead>
            <tr>
              <th>物料</th><th class="inv-num">需求量</th><th class="inv-num">结存</th>
              <th class="inv-num">可用量</th><th class="inv-num">缺口</th><th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in woResult.items" :key="item.productId">
              <td>
                <div>{{ item.productName ?? '—' }}</div>
                <div class="cfg-muted">{{ item.productCode ?? '—' }}</div>
              </td>
              <td class="inv-num">{{ formatQty(item.requireQty) }}</td>
              <td class="inv-num">{{ formatQty(item.stockQty) }}</td>
              <td class="inv-num">{{ formatQty(item.availableQty) }}</td>
              <td class="inv-num">
                <span :class="toNumber(item.shortageQty) > 0 ? 'cfg-danger' : ''">
                  {{ formatQty(item.shortageQty) }}
                </span>
              </td>
              <td>
                <span v-if="toNumber(item.shortageQty) > 0" class="cfg-danger">缺料</span>
                <span v-else class="inv-diff-up">齐套</span>
              </td>
            </tr>
          </tbody>
        </table>
        <div v-else class="cfg-muted">输入工单 ID 后查询该工单的物料齐套情况。</div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        齐套计算结果
        <span class="cfg-muted">
          {{ result ? `计算于 ${result.computedAt} · ${result.lines.length} 行` : '未计算' }}
        </span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="result?.lines ?? []"
          :columns="columns"
          row-key="id"
          :loading="resultLoading"
          empty="请先在左侧选择产品并计算齐套"
          testid="inv-kitting-result"
        >
          <template #cell-levelNo="{ row }">
            <span class="inv-kitting-tree__level">{{ row.levelNo }}</span>
          </template>
          <template #cell-product="{ row }">
            <div class="inv-kitting-tree__name">
              <span v-if="row.isKey" class="inv-batch-chip">关键件</span>
              {{ row.productName ?? '—' }}
            </div>
            <div class="cfg-muted">
              {{ row.productCode ?? '—' }}
              <template v-if="row.specification"> · {{ row.specification }}</template>
            </div>
          </template>
          <template #cell-needQty="{ row }">{{ formatQty(row.needQty) }}</template>
          <template #cell-stockQty="{ row }">{{ formatQty(row.stockQty) }}</template>
          <template #cell-availableQty="{ row }">{{ formatQty(row.availableQty) }}</template>
          <template #cell-shortageQty="{ row }">
            <span :class="toNumber(row.shortageQty) > 0 ? 'inv-shortage' : ''">
              {{ formatQty(row.shortageQty) }}
            </span>
          </template>
          <template #cell-state="{ row }">
            <span :class="stateClass(row)">{{ stateOf(row) }}</span>
          </template>
        </AppTable>
      </div>
      <div v-if="result && shortageLines.length" class="cfg-panel__body">
        <div class="inv-note">
          共 {{ shortageLines.length }} 行存在缺口，缺口数量合计
          {{ formatQty(shortageLines.reduce((sum, line) => sum + toNumber(line.shortageQty), 0)) }}；
          可直接生成采购建议。
        </div>
        <CfgButton variant="soft" icon="inbox" style="margin-top: 8px" @click="goReplenish">
          生成采购建议
        </CfgButton>
      </div>
      <div v-if="result" class="cfg-panel__body cfg-muted">
        结果为计算时快照，不会随库存变动自动刷新。
      </div>
    </div>
  </CfgLayout>
</template>
