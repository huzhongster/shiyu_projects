<script setup lang="ts">
/**
 * INV-12 批次与效期（WM-022 效期分级与锁定 / WM-019 智能选批）
 *
 * - `GET /stock/expiry` 五级效期清单（EXPIRED / D7 / D15 / WARN / FRESH）
 * - `POST /stock/batches/lock|unlock` 批次锁定与解锁（锁定后禁止出库）
 * - `POST /stock/batches/expiry/scan` 效期扫描，按配置自动锁定命中批次
 * - `POST /stock/batches/recommend` 选批试算：FEFO / FIFO / AUTO，给出拆分与排除原因
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import {
  formatDate,
  formatDateTime,
  formatMoney,
  formatQty,
} from '@/services/inventoryApi'
import {
  PICK_POLICY,
  TIER_LABEL,
  TIER_OPTIONS,
  TIER_ORDER,
  TIER_TONE,
  invBatchApi,
} from '@/services/invBatchApi'
import type {
  InvExpiryPage,
  InvExpiryRow,
  InvRecommendation,
  InvScanResult,
} from '@/services/invBatchApi'
import { downloadCsv } from '@/services/reportApi'
import { fetchOptions } from '@/services/salesApi'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const store = useAppStore()

const EMPTY_EXPIRY: InvExpiryPage = {
  list: [],
  total: 0,
  page: 1,
  pageSize: 20,
  totalPages: 0,
  summary: {},
  tiers: [],
  settings: { d7: 7, d15: 15, autoLock: false },
}

interface Option {
  id: number
  label: string
}

const filters = reactive({
  keyword: '',
  tier: '',
  locked: '',
  productId: '' as string | number,
  includeZeroQty: '',
})
const page = ref(1)
const pageSize = ref(20)
const selected = ref<Array<string | number>>([])

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    tier: filters.tier || undefined,
    locked: filters.locked === 'yes' ? true : filters.locked === 'no' ? false : undefined,
    productId: filters.productId || undefined,
    includeZeroQty: filters.includeZeroQty === 'yes' ? true : undefined,
  }
}

const expiry = useAsyncData(() => invBatchApi.expiry(query()), EMPTY_EXPIRY)
const products = ref<Option[]>([])
const warehouses = ref<Option[]>([])

const rows = computed(() => expiry.data.value.list ?? [])
const tiers = computed(() => expiry.data.value.tiers ?? [])
const settingsInfo = computed(() => expiry.data.value.settings ?? EMPTY_EXPIRY.settings)

function tierCount(tier: string): number {
  return tiers.value.find((item) => item.tier === tier)?.count ?? 0
}

const columns: TableColumn[] = [
  { key: 'batchNo', title: '批号', width: 148, fixed: 'left' },
  { key: 'product', title: '物料', minWidth: 200 },
  { key: 'qty', title: '批次数量', width: 104, align: 'right', type: 'number' },
  { key: 'producedAt', title: '生产日期', width: 110 },
  { key: 'expireAt', title: '到期日期', width: 110 },
  { key: 'daysLeft', title: '剩余天数', width: 96, align: 'right', type: 'number' },
  { key: 'tier', title: '效期分级', width: 116 },
  { key: 'qcStatus', title: '质检状态', width: 100 },
  { key: 'lock', title: '锁定', width: 160 },
  { key: 'ops', title: '操作', width: 112, fixed: 'right' },
]

/* ------------------------------------------------------------------ 锁定 */
const lockOpen = ref(false)
const lockTargets = ref<string[]>([])
const lockReason = ref('')
const lockSaving = ref(false)

function openLock(targets?: string[]): void {
  const list = targets ?? selected.value.map((key) => String(key))
  if (!list.length) {
    store.notify('请先勾选要锁定的批次', 'warning')
    return
  }
  lockTargets.value = list
  lockReason.value = ''
  lockOpen.value = true
}

async function submitLock(): Promise<void> {
  if (!lockReason.value.trim()) {
    store.notify('请填写锁定原因', 'warning')
    return
  }
  lockSaving.value = true
  try {
    const result = await invBatchApi.lock({
      batchNos: lockTargets.value,
      reason: lockReason.value.trim(),
    })
    store.notify(
      result.skipped.length
        ? `已锁定 ${result.count} 个批次，${result.skipped.length} 个已锁定被跳过`
        : `已锁定 ${result.count} 个批次`,
      result.skipped.length ? 'warning' : 'success',
    )
    lockOpen.value = false
    selected.value = []
    expiry.reload()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    lockSaving.value = false
  }
}

async function unlockOne(row: InvExpiryRow): Promise<void> {
  try {
    const result = await invBatchApi.unlock({ batchNos: [row.batchNo] })
    store.notify(
      result.count ? `批次 ${row.batchNo} 已解锁` : '批次未处于锁定状态',
      result.count ? 'success' : 'info',
    )
    expiry.reload()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 效期扫描 */
const scanOpen = ref(false)
const scanTiers = ref<string[]>(['EXPIRED', 'D7'])
const scanDryRun = ref(true)
const scanSaving = ref(false)
const scanResult = ref<InvScanResult | null>(null)

function openScan(): void {
  scanResult.value = null
  scanDryRun.value = true
  scanTiers.value = ['EXPIRED', 'D7']
  scanOpen.value = true
}

function toggleScanTier(tier: string): void {
  scanTiers.value = scanTiers.value.includes(tier)
    ? scanTiers.value.filter((item) => item !== tier)
    : [...scanTiers.value, tier]
}

async function submitScan(): Promise<void> {
  if (!scanTiers.value.length) {
    store.notify('请选择要扫描的效期分级', 'warning')
    return
  }
  scanSaving.value = true
  try {
    scanResult.value = await invBatchApi.expiryScan({
      tiers: scanTiers.value,
      dryRun: scanDryRun.value,
    })
    const result = scanResult.value
    store.notify(
      result.dryRun
        ? `试算完成：命中 ${result.matched} 个批次（未落库）`
        : `扫描完成：锁定 ${result.locked} 个批次`,
      result.dryRun ? 'info' : 'success',
    )
    if (!result.dryRun) expiry.reload()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    scanSaving.value = false
  }
}

/* ------------------------------------------------------------------ 选批试算 */
const pickOpen = ref(false)
const pickForm = reactive({
  productId: '' as string | number,
  warehouseId: '' as string | number,
  qty: 1,
  policy: 'AUTO',
  allowExpired: false,
  reason: '',
})
const pickSaving = ref(false)
const pickResult = ref<InvRecommendation | null>(null)
const pickError = ref('')

const policyOptions = computed(() =>
  Object.entries(PICK_POLICY)
    .filter(([value]) => value !== 'NONE')
    .map(([value, label]) => ({ value, label })),
)

function openPick(): void {
  pickResult.value = null
  pickError.value = ''
  pickForm.policy = 'AUTO'
  pickForm.allowExpired = false
  pickForm.reason = ''
  if (!pickForm.warehouseId && warehouses.value.length) {
    const first = warehouses.value[0]
    if (first) pickForm.warehouseId = first.id
  }
  pickOpen.value = true
}

async function submitPick(): Promise<void> {
  if (!pickForm.productId) {
    pickError.value = '请选择物料'
    return
  }
  if (!pickForm.warehouseId) {
    pickError.value = '请选择仓库'
    return
  }
  if (!pickForm.qty || Number(pickForm.qty) <= 0) {
    pickError.value = '数量必须大于 0'
    return
  }
  pickSaving.value = true
  pickError.value = ''
  try {
    pickResult.value = await invBatchApi.recommend({
      productId: Number(pickForm.productId),
      warehouseId: Number(pickForm.warehouseId),
      qty: Number(pickForm.qty),
      policy: pickForm.policy || undefined,
      allowExpired: pickForm.allowExpired || undefined,
      expiryOverrideReason: pickForm.reason.trim() || undefined,
    })
  } catch (error) {
    pickError.value = errorMessage(error)
    pickResult.value = null
  } finally {
    pickSaving.value = false
  }
}

/* ------------------------------------------------------------------ 动作 */
function reloadAll(): void {
  expiry.reload()
}

function applyFilters(): void {
  page.value = 1
  selected.value = []
  expiry.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.tier = ''
  filters.locked = ''
  filters.productId = ''
  filters.includeZeroQty = ''
  applyFilters()
}

function quickTier(tier: string): void {
  filters.tier = tier
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `批次效期-${new Date().toISOString().slice(0, 10)}`,
    ['批号', '物料编码', '物料名称', '数量', '生产日期', '到期日期', '剩余天数', '效期分级',
      '质检状态', '锁定原因', '状态'],
    ['batchNo', 'productCode', 'productName', 'qty', 'producedAt', 'expireAt', 'daysLeft',
      'tierLabel', 'qcStatusLabel', 'lockReason', 'statusLabel'],
    rows.value as unknown as Array<Record<string, unknown>>,
  )
}

onMounted(async () => {
  reloadAll()
  products.value = await fetchOptions('product')
  warehouses.value = await fetchOptions('warehouse')
})
</script>

<template>
  <CfgLayout
    page-id="INV-12"
    :loading="expiry.loading.value && !expiry.data.value.list.length"
    :error="expiry.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <InvKpi label="已过期" :value="tierCount('EXPIRED')" tone="danger" />
      <InvKpi label="7 天内" :value="tierCount('D7')" tone="danger" />
      <InvKpi label="15 天内" :value="tierCount('D15')" tone="warn" />
      <InvKpi label="临期预警" :value="tierCount('WARN')" />
      <InvKpi label="正常" :value="tierCount('FRESH')" tone="brand" />
      <span class="cfg-muted">
        分级阈值 {{ settingsInfo.d7 }} / {{ settingsInfo.d15 }} 天，自动锁定
        {{ settingsInfo.autoLock ? '已开启' : '未开启' }}
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="filter" @click="openPick">选批试算</CfgButton>
      <CfgButton variant="soft" icon="check" @click="openScan">效期扫描</CfgButton>
      <CfgButton variant="primary" icon="inbox" @click="openLock()">批量锁定</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="批号 / 物料编码 / 名称"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="效期分级">
              <select v-model="filters.tier" class="cfg-select" @change="applyFilters">
                <option value="">全部分级</option>
                <option v-for="item in TIER_OPTIONS" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="锁定状态">
              <select v-model="filters.locked" class="cfg-select" @change="applyFilters">
                <option value="">全部</option>
                <option value="yes">已锁定</option>
                <option value="no">未锁定</option>
              </select>
            </CfgField>
            <CfgField label="物料">
              <select v-model="filters.productId" class="cfg-select" @change="applyFilters">
                <option value="">全部物料</option>
                <option v-for="item in products" :key="item.id" :value="item.id">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="零库存批次">
              <select v-model="filters.includeZeroQty" class="cfg-select" @change="applyFilters">
                <option value="">隐藏</option>
                <option value="yes">显示</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        批次效期清单
        <span class="cfg-muted">
          共 {{ expiry.data.value.total }} 个批次 · 已勾选 {{ selected.length }} 个
        </span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          v-model:selected-keys="selected"
          :rows="rows"
          :columns="columns"
          row-key="batchNo"
          selectable
          :loading="expiry.loading.value"
          empty="没有符合条件的批次"
          testid="inv-batches"
        >
          <template #cell-batchNo="{ row }">
            <span class="cfg-mono">{{ row.batchNo }}</span>
          </template>
          <template #cell-product="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <div class="cfg-muted">
              {{ row.productCode ?? '—' }}
              <template v-if="row.spec"> · {{ row.spec }}</template>
            </div>
          </template>
          <template #cell-qty="{ row }">{{ formatQty(row.qty) }}</template>
          <template #cell-producedAt="{ row }">{{ formatDate(row.producedAt) }}</template>
          <template #cell-expireAt="{ row }">{{ formatDate(row.expireAt) }}</template>
          <template #cell-daysLeft="{ row }">
            <span :class="Number(row.daysLeft) < 0 ? 'cfg-danger' : ''">
              {{ row.daysLeft === null || row.daysLeft === undefined ? '—' : `${row.daysLeft} 天` }}
            </span>
          </template>
          <template #cell-tier="{ row }">
            <AppTag :tone="TIER_TONE[row.tier] ?? 'neutral'" size="sm">
              {{ row.tierLabel ?? TIER_LABEL[row.tier] ?? row.tier }}
            </AppTag>
          </template>
          <template #cell-qcStatus="{ row }">{{ row.qcStatusLabel ?? row.qcStatus ?? '—' }}</template>
          <template #cell-lock="{ row }">
            <div v-if="row.locked" class="cfg-stack">
              <AppTag tone="delay" size="sm">已锁定</AppTag>
              <span class="cfg-muted">
                {{ row.lockReason }} · {{ formatDateTime(row.lockedAt) }}
              </span>
            </div>
            <span v-else class="cfg-muted">未锁定</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction
                v-if="!row.locked"
                tone="neutral"
                @click.stop="openLock([row.batchNo])"
              >
                锁定
              </CfgAction>
              <CfgAction v-else tone="brand" @click.stop="unlockOne(row)">解锁</CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="expiry.data.value.total"
          @change="expiry.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">五级效期</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <button
              v-for="tier in TIER_ORDER"
              :key="tier"
              type="button"
              class="cfg-kv inv-tier-row"
              @click="quickTier(tier)"
            >
              <span>
                <AppTag :tone="TIER_TONE[tier] ?? 'neutral'" size="sm">
                  {{ TIER_LABEL[tier] }}
                </AppTag>
              </span>
              <strong>{{ tierCount(tier) }}</strong>
            </button>
            <div class="cfg-muted">
              点击分级可快速筛选；已过期批次禁止出库，需填写覆盖原因才能放行。
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">选批策略</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="cfg-kv"><span>FEFO</span><strong>先到期先出</strong></div>
            <div class="cfg-kv"><span>FIFO</span><strong>先进先出</strong></div>
            <div class="cfg-kv"><span>AUTO</span><strong>有保质期走 FEFO</strong></div>
            <div class="cfg-muted">
              单据未指定策略时依次取：单据 → 物料 → 系统默认，最后按保质期自动判定。
            </div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="lockOpen"
    title="锁定批次"
    :loading="lockSaving"
    confirm-text="确认锁定"
    @close="lockOpen = false"
    @confirm="submitLock"
  >
    <p class="cfg-muted">
      将锁定 {{ lockTargets.length }} 个批次：<span class="cfg-mono">{{ lockTargets.join('、') }}</span>
    </p>
    <CfgField label="锁定原因" required>
      <input v-model="lockReason" class="cfg-input" placeholder="如：客诉隔离 / 待复检" />
    </CfgField>
    <div class="cfg-muted">锁定后该批次不参与自动选批，出库确认会被拦截，需先解锁。</div>
  </AppModal>

  <AppModal
    :open="scanOpen"
    title="效期扫描"
    :width="720"
    :loading="scanSaving"
    :confirm-text="scanDryRun ? '试算' : '执行锁定'"
    @close="scanOpen = false"
    @confirm="submitScan"
  >
    <CfgField label="扫描分级" required>
      <div class="cfg-inline">
        <button
          v-for="item in TIER_OPTIONS"
          :key="item.value"
          type="button"
          class="cfg-chip"
          :class="{ 'is-active': scanTiers.includes(item.value) }"
          @click="toggleScanTier(item.value)"
        >
          {{ item.label }}
        </button>
      </div>
    </CfgField>
    <CfgField label="执行方式">
      <select v-model="scanDryRun" class="cfg-select">
        <option :value="true">仅试算（不落库）</option>
        <option :value="false">执行锁定</option>
      </select>
    </CfgField>
    <div v-if="scanResult" class="cfg-stack" data-testid="inv-scan-result">
      <div class="cfg-muted">
        扫描 {{ scanResult.scanned }} 个批次，命中 {{ scanResult.matched }} 个，锁定
        {{ scanResult.locked }} 个（{{ scanResult.dryRun ? '试算' : '已落库' }}）。
      </div>
      <div v-for="item in scanResult.items.slice(0, 8)" :key="item.batchId" class="cfg-kv">
        <span class="cfg-mono">{{ item.batchNo }}</span>
        <span>
          {{ item.productName ?? '—' }} · {{ item.tierLabel }} · {{ formatQty(item.qty) }}
        </span>
      </div>
      <div v-if="!scanResult.items.length" class="cfg-muted">没有命中任何批次。</div>
    </div>
  </AppModal>

  <AppModal
    :open="pickOpen"
    title="智能选批试算"
    :width="960"
    :loading="pickSaving"
    confirm-text="试算"
    @close="pickOpen = false"
    @confirm="submitPick"
  >
    <p class="cfg-muted">
      试算不占用库存，仅按策略给出批次拆分建议；实际出库请到出库单执行自动选批。
    </p>
    <div class="inv-pick-form">
      <CfgField label="物料" required>
        <select v-model="pickForm.productId" class="cfg-select">
          <option value="">请选择物料</option>
          <option v-for="item in products" :key="item.id" :value="item.id">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="数量" required>
        <input v-model.number="pickForm.qty" class="cfg-input" type="number" min="0.0001" step="1" />
      </CfgField>
      <CfgField label="仓库" required>
        <select v-model="pickForm.warehouseId" class="cfg-select">
          <option value="">请选择仓库</option>
          <option v-for="item in warehouses" :key="item.id" :value="item.id">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="选批策略">
        <select v-model="pickForm.policy" class="cfg-select">
          <option v-for="item in policyOptions" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="允许过期批次">
        <select v-model="pickForm.allowExpired" class="cfg-select">
          <option :value="false">不允许</option>
          <option :value="true">允许（需填覆盖原因）</option>
        </select>
      </CfgField>
    </div>
    <CfgField label="过期覆盖原因">
      <input v-model="pickForm.reason" class="cfg-input" placeholder="仅在允许过期批次时必填" />
    </CfgField>

    <div v-if="pickError" class="cfg-danger">{{ pickError }}</div>

    <div v-if="pickResult" class="cfg-stack" data-testid="inv-pick-result">
      <div class="cfg-inline">
        <AppTag tone="running" size="sm">{{ pickResult.policyLabel }}</AppTag>
        <span class="cfg-muted">
          来源 {{ pickResult.policySourceLabel }} · 需要 {{ formatQty(pickResult.requiredQty) }}
          · 已选 {{ formatQty(pickResult.pickedQty) }}
          <template v-if="!pickResult.complete">
            · 短缺 {{ formatQty(pickResult.shortQty) }}
          </template>
        </span>
      </div>
      <table class="app-table" data-testid="inv-pick-lines">
        <thead>
          <tr>
            <th scope="col">批号</th>
            <th scope="col">效期分级</th>
            <th scope="col">到期日期</th>
            <th scope="col" class="is-right">可用数量</th>
            <th scope="col" class="is-right">建议数量</th>
            <th scope="col" class="is-right">单位成本</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="pick in pickResult.picks" :key="pick.batchNo">
            <td class="cfg-mono">{{ pick.batchNo || '无批次' }}</td>
            <td>
              <AppTag :tone="TIER_TONE[pick.tier] ?? 'neutral'" size="sm">
                {{ pick.tierLabel }}
              </AppTag>
            </td>
            <td>{{ formatDate(pick.expireAt) }}</td>
            <td class="is-right">{{ formatQty(pick.available) }}</td>
            <td class="is-right">{{ formatQty(pick.qty) }}</td>
            <td class="is-right">{{ formatMoney(pick.unitCost) }}</td>
          </tr>
          <tr v-if="!pickResult.picks.length">
            <td colspan="6" class="cfg-muted">没有可用批次</td>
          </tr>
        </tbody>
      </table>
      <div v-if="pickResult.excluded.length" class="cfg-stack">
        <div class="cfg-muted">已排除 {{ pickResult.excluded.length }} 个批次：</div>
        <div v-for="item in pickResult.excluded.slice(0, 6)" :key="item.batchNo" class="cfg-kv">
          <span class="cfg-mono">{{ item.batchNo }}</span>
          <span>{{ item.reasonLabel ?? item.reason }}</span>
        </div>
      </div>
      <div v-for="warning in pickResult.warnings" :key="warning" class="cfg-muted">
        · {{ warning }}
      </div>
    </div>
  </AppModal>
</template>

<style scoped>
.inv-tier-row {
  width: 100%;
  border: none;
  background: transparent;
  padding: 4px 0;
  cursor: pointer;
  text-align: left;
}

.inv-pick-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 16px;
}

.cfg-chip {
  border: 1px solid var(--border, #d7dce3);
  border-radius: 999px;
  padding: 4px 12px;
  background: transparent;
  cursor: pointer;
  font-size: 13px;
}

.cfg-chip.is-active {
  border-color: var(--brand-500, #F2681F);
  color: var(--brand-500, #F2681F);
  background: rgba(242, 104, 31, 0.08);
}
</style>
