<script setup lang="ts">
/**
 * WO-10 工单领料与退料。
 *
 * 语义：领料 = 生成并确认 `WO_ISSUE` **出库**单（库存减少）；退料 = `WO_RETURN`
 * **入库**单（库存增加）。先选工单，再按 BOM 用量逐行填写数量。
 *
 * 数量上限：领料 ≤ `remainingQty`（需求 − 已领净额），退料 ≤ `netIssuedQty`
 * （已领 − 已退）。后端超量会整体 400 并给出逐行原因，不会生成半张单据。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { warehouseApi } from '@/services/masterDataApi'
import type { MasterOption } from '@/services/masterDataTypes'
import {
  formatDate,
  formatQty,
  toNumber,
  workOrderApi,
} from '@/services/workOrderApi'
import type { MaterialRow, MaterialSummary, WorkOrderRow } from '@/services/workOrderApi'
import type { TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoKpi from '../components/WoKpi.vue'
import { woStatusLabel, woStatusTone } from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const store = useAppStore()

/* ------------------------------------------------------------------ 选工单 */
const keyword = ref('')
const woId = ref(0)
const candidates = ref<WorkOrderRow[]>([])
const searching = ref(false)

async function findOrders(): Promise<void> {
  searching.value = true
  try {
    const page = await workOrderApi.list({
      keyword: keyword.value.trim() || undefined,
      status: 'DRAFT,RUNNING',
      pageSize: 20,
      sort: '-createdAt',
    })
    candidates.value = page.list
    if (!page.list.length) store.notify('没有符合条件的在制工单', 'warning')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    searching.value = false
  }
}

const current = computed(() => candidates.value.find((row) => row.id === woId.value) ?? null)

/* ------------------------------------------------------------------ 领料数据 */
const summary = useAsyncData<MaterialSummary | null>(
  () => (woId.value ? workOrderApi.materials(woId.value) : Promise.resolve(null)),
  null,
)

const mode = ref<'issue' | 'return'>('issue')
const warehouseId = ref(0)
const remark = ref('')
const submitting = ref(false)
const inputs = reactive<Record<number, string>>({})
const warehouses = ref<MasterOption[]>([])

const items = computed(() => summary.data.value?.items ?? [])
const totals = computed(() =>
  summary.data.value?.summary
  ?? { requiredTotal: 0, issuedTotal: 0, returnedTotal: 0, remainingTotal: 0, allIssued: false },
)

function maxOf(row: MaterialRow): number {
  return mode.value === 'issue' ? toNumber(row.remainingQty) : toNumber(row.netIssuedQty)
}

function setInput(materialId: number, value: string): void {
  inputs[materialId] = value
}

function fillAll(): void {
  for (const row of items.value) inputs[row.materialId] = String(maxOf(row))
}

function clearAll(): void {
  for (const row of items.value) inputs[row.materialId] = ''
}

function switchMode(next: 'issue' | 'return'): void {
  mode.value = next
  clearAll()
}

const lines = computed(() =>
  items.value
    .map((row) => ({ productId: row.materialId, qty: toNumber(inputs[row.materialId]) }))
    .filter((line) => line.qty > 0),
)

const plannedTotal = computed(() => lines.value.reduce((sum, line) => sum + line.qty, 0))
const overRows = computed(() =>
  items.value.filter((row) => toNumber(inputs[row.materialId]) > maxOf(row)),
)
const shortRows = computed(() =>
  mode.value === 'issue'
    ? items.value.filter((row) => toNumber(inputs[row.materialId]) > toNumber(row.stockQty))
    : [],
)

async function loadWarehouses(): Promise<void> {
  try {
    const page = await warehouseApi.list({ pageSize: 100 })
    warehouses.value = page.list.map((row) => ({ id: row.id, label: row.name, code: row.code ?? null }))
    if (!warehouseId.value && warehouses.value.length) {
      warehouseId.value = warehouses.value[0]?.id ?? 0
    }
  } catch {
    warehouses.value = []
  }
}

async function selectOrder(row: WorkOrderRow): Promise<void> {
  woId.value = row.id
  mode.value = 'issue'
  clearAll()
  remark.value = ''
  try {
    await summary.reload()
    const first = items.value[0]
    if (first?.warehouseId) warehouseId.value = first.warehouseId
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function submit(): Promise<void> {
  if (!woId.value) {
    store.notify('请先选择工单', 'warning')
    return
  }
  if (!lines.value.length) {
    store.notify('请填写至少一行数量', 'warning')
    return
  }
  if (overRows.value.length) {
    store.notify(`有 ${overRows.value.length} 行超出可${mode.value === 'issue' ? '领' : '退'}数量`, 'warning')
    return
  }
  submitting.value = true
  try {
    const payload = {
      lines: lines.value,
      warehouseId: warehouseId.value || undefined,
      remark: remark.value || undefined,
    }
    if (mode.value === 'issue') {
      await workOrderApi.issueMaterial(woId.value, payload)
      store.notify('领料成功，库存已扣减', 'success')
    } else {
      await workOrderApi.returnMaterial(woId.value, payload)
      store.notify('退料成功，库存已回补', 'success')
    }
    clearAll()
    remark.value = ''
    await summary.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    submitting.value = false
  }
}

const columns: TableColumn[] = [
  { key: 'materialName', title: '物料', minWidth: 190 },
  { key: 'unitName', title: '单位', width: 64 },
  { key: 'requireQty', title: '需求', width: 86, align: 'right' },
  { key: 'netIssuedQty', title: '已领净额', width: 96, align: 'right' },
  { key: 'remainingQty', title: '待领', width: 86, align: 'right' },
  { key: 'stockQty', title: '当前库存', width: 96, align: 'right' },
  { key: 'input', title: '本次数量', width: 130 },
]

const tableRows = computed(() =>
  items.value.map((row) => ({
    ...row,
    maxQty: maxOf(row),
    unitName: row.unitName ?? '',
  })),
)

onMounted(() => {
  void loadWarehouses()
  void findOrders()
})
</script>

<template>
  <CfgLayout page-id="WO-10">
    <template #head>
      <WoKpi label="需求合计" :value="formatQty(totals.requiredTotal)" />
      <WoKpi label="已领合额" :value="formatQty(totals.issuedTotal)" tone="brand" />
      <WoKpi label="已退" :value="formatQty(totals.returnedTotal)" />
      <WoKpi label="待领" :value="formatQty(totals.remainingTotal)" tone="warn" />
      <WoKpi label="齐套状态" :value="totals.allIssued ? '已齐套' : '未齐套'" :tone="totals.allIssued ? 'done' : 'danger'" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="summary.reload()">刷新 BOM</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">选择工单</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="工单号 / 产品">
              <input v-model="keyword" class="cfg-input" type="search" placeholder="回车搜索" @keyup.enter="findOrders" />
            </CfgField>
            <CfgButton variant="soft" icon="filter" :loading="searching" @click="findOrders">搜索在制工单</CfgButton>
          </div>
          <div class="wo-pick-list">
            <button
              v-for="row in candidates"
              :key="row.id"
              type="button"
              class="wo-pick"
              :class="{ 'is-active': row.id === woId }"
              @click="selectOrder(row)"
            >
              <span class="wo-pick__no">{{ row.woNo }}</span>
              <span class="wo-pick__name">{{ row.productName ?? '—' }}</span>
              <span class="cfg-muted">{{ formatDate(row.planEndAt) }}</span>
            </button>
            <p v-if="!candidates.length" class="cfg-muted">暂无候选工单，先搜索。</p>
          </div>
        </div>
      </div>
    </template>

    <div v-if="!woId" class="cfg-panel">
      <div class="cfg-panel__head">未选择工单</div>
      <div class="cfg-panel__body">
        <p class="cfg-muted">在左侧选择一张在制工单后，系统会按 BOM 展开该工单的物料需求。</p>
      </div>
    </div>

    <template v-else>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          {{ current?.woNo ?? `工单 #${woId}` }}
          <AppTag v-if="current" :tone="woStatusTone(current.status)" size="sm">
            {{ current.statusLabel || woStatusLabel(current.status) }}
          </AppTag>
          <span class="cfg-muted">{{ current?.productName ?? '' }}</span>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-inline" style="margin-bottom: var(--sp-3)">
            <CfgButton
              :variant="mode === 'issue' ? 'primary' : 'ghost'"
              icon="box"
              @click="switchMode('issue')"
            >
              领料（出库）
            </CfgButton>
            <CfgButton
              :variant="mode === 'return' ? 'primary' : 'ghost'"
              icon="reset"
              @click="switchMode('return')"
            >
              退料（入库）
            </CfgButton>
            <CfgButton variant="ghost" @click="fillAll">全部填入</CfgButton>
            <CfgButton variant="ghost" @click="clearAll">清空</CfgButton>
          </div>
          <p class="wo-toolbar-note" style="margin-bottom: var(--sp-3)">
            {{ mode === 'issue'
              ? '领料按「待领」上限校验，提交后立即出库并扣减库存。'
              : '退料按「已领净额」上限校验，提交后立即入库并回补库存。' }}
          </p>

          <AppTable
            :rows="tableRows as unknown as Record<string, unknown>[]"
            :columns="columns"
            row-key="materialId"
            :loading="summary.loading.value"
            :show-index="false"
            testid="wo-10-table"
            empty="该工单未绑定 BOM，或 BOM 无用料行"
          >
            <template #cell-materialName="{ row }">
              <div>{{ row.materialName ?? '—' }}</div>
              <div class="cfg-muted">{{ row.materialCode ?? '—' }} {{ row.spec ?? '' }}</div>
            </template>
            <template #cell-requireQty="{ value }"><span class="num">{{ formatQty(value) }}</span></template>
            <template #cell-netIssuedQty="{ value }"><span class="num">{{ formatQty(value) }}</span></template>
            <template #cell-remainingQty="{ value }">
              <span class="num" :class="toNumber(value) > 0 ? 'wo-shortage' : 'wo-ok'">{{ formatQty(value) }}</span>
            </template>
            <template #cell-stockQty="{ value }">
              <span class="num" :class="toNumber(value) <= 0 ? 'wo-shortage' : ''">{{ formatQty(value) }}</span>
            </template>
            <template #cell-input="{ row }">
              <input
                class="cfg-input wo-line-input"
                type="number"
                min="0"
                step="1"
                :max="row.maxQty"
                :value="inputs[Number(row.materialId)] ?? ''"
                :placeholder="`≤ ${formatQty(row.maxQty)}`"
                @input="setInput(Number(row.materialId), ($event.target as HTMLInputElement).value)"
              />
            </template>
          </AppTable>

          <div class="wo-issue-footer">
            <div class="cfg-inline">
              <CfgField label="领退仓库">
                <select v-model.number="warehouseId" class="cfg-select">
                  <option :value="0" disabled>请选择仓库</option>
                  <option v-for="option in warehouses" :key="option.id" :value="option.id">{{ option.label }}</option>
                </select>
              </CfgField>
              <CfgField label="备注">
                <input v-model="remark" class="cfg-input" placeholder="选填，写入单据备注" />
              </CfgField>
            </div>
            <div class="wo-issue-footer__submit">
              <span class="cfg-muted">
                已填 {{ lines.length }} 行 · 合计 <span class="num">{{ formatQty(plannedTotal) }}</span>
              </span>
              <CfgButton
                :variant="mode === 'issue' ? 'primary' : 'danger-solid'"
                icon="save"
                :loading="submitting"
                @click="submit"
              >
                {{ mode === 'issue' ? '提交领料' : '提交退料' }}
              </CfgButton>
            </div>
          </div>

          <div v-if="overRows.length" class="cfg-alert" style="margin-top: var(--sp-3)">
            <span class="cfg-alert__icon">!</span>
            <span class="cfg-alert__text">
              有 {{ overRows.length }} 行超出上限：{{ overRows.map((row) => row.materialName).join('、') }}
            </span>
          </div>
          <div v-else-if="shortRows.length" class="cfg-alert cfg-alert--warn" style="margin-top: var(--sp-3)">
            <span class="cfg-alert__icon">!</span>
            <span class="cfg-alert__text">
              库存不足：{{ shortRows.map((row) => row.materialName).join('、') }}，提交后可能被库存校验拦截。
            </span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>

<style scoped>
.wo-pick-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: var(--sp-3);
  max-height: 420px;
  overflow: auto;
}
.wo-pick {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 2px var(--sp-2);
  padding: var(--sp-2);
  text-align: left;
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  cursor: pointer;
}
.wo-pick:hover { background: var(--fill-2); }
.wo-pick.is-active { border-color: var(--brand-500); background: var(--brand-50); }
.wo-pick__no { font-family: var(--mono, monospace); font-size: var(--fs-12); color: var(--text-2); }
.wo-pick__name { font-size: var(--fs-13); color: var(--text-1); grid-column: 1 / -1; }
.wo-pick .cfg-muted { grid-column: 2; grid-row: 1; font-size: var(--fs-12); }
.wo-issue-footer {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--sp-4);
  flex-wrap: wrap;
  margin-top: var(--sp-3);
}
.wo-issue-footer__submit {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
}
</style>
