<script setup lang="ts">
/**
 * RD-19 变更台账（RD-019~021）
 *
 * 只收「已执行 / 已关闭」的变更单，重点看**执行效果核对**：
 * 执行后到 `verifyDueAt` 前必须回到这里点「核对」，系统会拿当前库存/工单快照
 * 与执行时的影响分析对比，给出 新增/消失/变化/一致 四类差异。
 *
 * 交互要点：
 * - 核对结果只作提示，不阻断关闭（关闭动作仍由 `allowedEvents` 控制）；
 * - 逾期未核对在列表里标红，并在 KPI 里计数，方便工程部追。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { formatDateTime, formatQty } from '@/services/qualityApi'
import type { Tone } from '@/services/qualityTypes'
import { emptyPage, rdApi, toNumber } from '@/services/rdApi'
import type { EcnDoc, EcnMeta, EcnStats, VerifyResult } from '@/services/rdApi'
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
import '../rd.css'

const store = useAppStore()

const STATUS_DICT: Record<string, string> = { EXECUTED: '已执行', CLOSED: '已关闭' }
const STATUS_TONES: Record<string, Tone> = { EXECUTED: 'done', CLOSED: 'neutral' }
const CHANGE_TYPE_DICT: Record<string, string> = {
  BOM: 'BOM 变更',
  ROUTE: '工艺变更',
  DRAWING: '图纸变更',
  MATERIAL: '换料变更',
}
const VERIFY_DICT: Record<string, string> = { PENDING: '待核对', DONE: '已核对', OVERDUE: '逾期未核对' }
const VERIFY_TONES: Record<string, Tone> = { PENDING: 'warning', DONE: 'done', OVERDUE: 'delay' }
const DIFF_LABELS: Array<{ key: 'added' | 'removed' | 'changed' | 'matched'; label: string }> = [
  { key: 'added', label: '新增影响' },
  { key: 'removed', label: '已消解' },
  { key: 'changed', label: '数量/金额变化' },
  { key: 'matched', label: '完全一致' },
]

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '' })
const page = ref(1)
const pageSize = ref(20)

const ledger = useAsyncData(() =>
  rdApi.ledger({
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
  }),
  emptyPage<EcnDoc>(),
)

const stats = useAsyncData<EcnStats>(() => rdApi.stats(), {
  total: 0,
  buckets: [],
  pending: 0,
  approved: 0,
  executed: 0,
  rejected: 0,
  highRisk: 0,
  verifyOverdue: 0,
  impactedAmount: 0,
  verifyDays: 7,
})

function rows(): EcnDoc[] {
  return ledger.data.value.list
}

function reloadAll(): void {
  ledger.reload()
  stats.reload()
}

function applyFilters(): void {
  page.value = 1
  ledger.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  applyFilters()
}

/* ------------------------------------------------------------------ 表格 */
const columns: TableColumn[] = [
  { key: 'ecnNo', title: '变更单号', minWidth: 160 },
  { key: 'title', title: '变更标题', minWidth: 180 },
  { key: 'changeType', title: '变更类型', width: 110 },
  { key: 'productName', title: '产品', minWidth: 130 },
  { key: 'newBomVersion', title: '新 BOM 版本', width: 120 },
  { key: 'executedAt', title: '执行时间', width: 150 },
  { key: 'verifyDueAt', title: '核对截止', width: 150 },
  { key: 'verifyResult', title: '核对状态', width: 120 },
  { key: 'status', title: '单据状态', width: 100 },
  { key: 'ops', title: '操作', width: 180, fixed: 'right' },
]

function exportCsv(): void {
  downloadCsv(
    `变更台账-${new Date().toISOString().slice(0, 10)}`,
    ['变更单号', '标题', '产品', '新 BOM 版本', '执行时间', '核对截止', '核对状态', '状态'],
    ['ecnNo', 'title', 'productName', 'newBomVersion', 'executedAt', 'verifyDueAt', 'verifyResultLabel', 'statusLabel'],
    rows() as unknown as Record<string, unknown>[],
  )
}

function verifyCode(row: EcnDoc): string {
  if (row.verifyResult === 'DONE') return 'DONE'
  if (row.verifyOverdue) return 'OVERDUE'
  return 'PENDING'
}

function canClose(row: EcnDoc): boolean {
  return (row.allowedEvents ?? []).includes('CLOSE')
}

/* ------------------------------------------------------------------ 核对 */
const verifyOpen = ref(false)
const verifyBusy = ref(false)
const verifyError = ref('')
const verifyTarget = ref<EcnDoc | null>(null)
const verifyResult = ref<VerifyResult | null>(null)

async function openVerify(row: EcnDoc): Promise<void> {
  verifyTarget.value = row
  verifyResult.value = null
  verifyError.value = ''
  verifyOpen.value = true
  verifyBusy.value = true
  try {
    verifyResult.value = await rdApi.verify(row.id)
    reloadAll()
  } catch (error) {
    verifyError.value = errorMessage(error)
  } finally {
    verifyBusy.value = false
  }
}

/* ------------------------------------------------------------------ 关闭 */
const closing = ref<number | null>(null)

async function closeDoc(row: EcnDoc): Promise<void> {
  if (!window.confirm(`确认关闭变更单 ${row.ecnNo}？关闭后进入归档，不可再变更。`)) return
  closing.value = row.id
  try {
    await rdApi.close(row.id)
    store.notify(`变更单 ${row.ecnNo} 已关闭`, 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    closing.value = null
  }
}

/* ------------------------------------------------------------------ 字典 */
const meta = ref<EcnMeta | null>(null)

const verifySummary = computed(() => {
  const diff = verifyResult.value?.diff
  if (!diff) return null
  return DIFF_LABELS.map((item) => ({ ...item, value: diff[item.key] ?? 0 }))
})

const verifyHasDelta = computed(() => {
  const diff = verifyResult.value?.diff
  if (!diff) return false
  return (diff.added ?? 0) + (diff.removed ?? 0) + (diff.changed ?? 0) > 0
})

function changeTypeDict(): Record<string, string> {
  return meta.value?.changeType ?? CHANGE_TYPE_DICT
}

onMounted(async () => {
  reloadAll()
  try {
    meta.value = await rdApi.meta()
  } catch {
    meta.value = null
  }
})
</script>

<template>
  <CfgLayout
    page-id="RD-19"
    :loading="ledger.loading.value && !ledger.data.value.list.length"
    :error="ledger.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <div class="rd-kpis">
        <QcKpi label="已执行变更" :value="stats.data.value.executed" tone="brand" />
        <QcKpi label="逾期未核对" :value="stats.data.value.verifyOverdue" tone="danger" />
        <QcKpi label="台账变更数" :value="ledger.data.value.total" />
        <QcKpi
          label="累计影响金额"
          :value="toNumber(stats.data.value.impactedAmount).toFixed(2)"
          unit="元"
          tone="warn"
        />
        <QcKpi label="核对期限" :value="stats.data.value.verifyDays" unit="天" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" :disabled="!rows().length" @click="exportCsv">导出 CSV</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="单号 / 标题 / 产品 / 变更原因">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="单据状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">已执行 + 已关闭</option>
                <option value="EXECUTED">仅已执行</option>
                <option value="CLOSED">仅已关闭</option>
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
        执行台账
        <span class="cfg-muted">共 {{ ledger.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="ledger.loading.value"
          empty="还没有执行过的变更单"
          testid="rd-ecn-ledger"
        >
          <template #cell-ecnNo="{ row }">
            <span class="cfg-mono">{{ row.ecnNo }}</span>
            <span v-if="row.urgentFlag" class="cfg-chip" style="margin-left: 6px">加急</span>
          </template>
          <template #cell-title="{ row }">{{ row.title }}</template>
          <template #cell-changeType="{ row }">
            {{ row.changeTypeLabel ?? changeTypeDict()[row.changeType] ?? row.changeType }}
          </template>
          <template #cell-productName="{ row }">
            <span :class="row.productName ? '' : 'cfg-muted'">{{ row.productName ?? '—' }}</span>
          </template>
          <template #cell-newBomVersion="{ row }">
            <span class="cfg-mono">{{ row.newBomVersion ?? '—' }}</span>
          </template>
          <template #cell-executedAt="{ row }">
            <span class="cfg-muted">{{ formatDateTime(row.executedAt) }}</span>
          </template>
          <template #cell-verifyDueAt="{ row }">
            <span :class="row.verifyOverdue ? 'cfg-danger' : 'cfg-muted'">{{ formatDateTime(row.verifyDueAt) }}</span>
          </template>
          <template #cell-verifyResult="{ row }">
            <QcStatusTag :code="verifyCode(row)" :dict="VERIFY_DICT" :tones="VERIFY_TONES" dot />
          </template>
          <template #cell-status="{ row }">
            <QcStatusTag :code="String(row.status)" :dict="STATUS_DICT" :tones="STATUS_TONES" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" icon="check" @click.stop="openVerify(row)">
                {{ verifyCode(row) === 'DONE' ? '重新核对' : '效果核对' }}
              </CfgAction>
              <CfgAction
                v-if="canClose(row)"
                tone="neutral"
                icon="inbox"
                :disabled="closing === row.id"
                @click.stop="closeDoc(row)"
              >
                关闭
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="ledger.data.value.total"
          @change="ledger.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">核对口径</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">
            核对会把当前在制工单 / 在途采购 / 库存旧料 / 待发订单重新算一遍，
            与执行时的影响快照逐条比对：
          </div>
          <div class="cfg-row"><span>新增影响</span><span class="cfg-muted">执行后又冒出新的受影响对象</span></div>
          <div class="cfg-row"><span>已消解</span><span class="cfg-muted">执行后对象已完结（如工单完工）</span></div>
          <div class="cfg-row"><span>数量/金额变化</span><span class="cfg-muted">同一对象但数量或金额变了</span></div>
          <div class="cfg-row"><span>完全一致</span><span class="cfg-muted">无差异</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">归档规则</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">
            核对不阻断关闭：确认旧料已消化、在途已处理即可关闭；
            关闭后单据进入只读归档，仍可在台账查询。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="verifyOpen"
    :title="`效果核对 · ${verifyTarget?.ecnNo ?? ''}`"
    :width="720"
    :loading="verifyBusy"
    confirm-text="知道了"
    @close="verifyOpen = false"
    @confirm="verifyOpen = false"
  >
    <div class="cfg-stack">
      <div v-if="verifyError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ verifyError }}</span>
      </div>
      <div v-if="verifyBusy" class="cfg-muted">正在比对当前快照…</div>
      <template v-else-if="verifyResult">
        <div class="rd-tags">
          <span
            v-for="item in verifySummary ?? []"
            :key="item.key"
            class="rd-tag"
            :class="item.value ? 'is-on' : ''"
          >
            {{ item.label }}<strong>{{ item.value }}</strong>
          </span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">核对时间</span>
          <span class="cfg-kv__value">{{ formatDateTime(verifyResult.verifiedAt) }}</span>
        </div>
        <div class="cfg-kv">
          <span class="cfg-kv__label">核对结论</span>
          <span class="cfg-kv__value">
            <QcStatusTag
              :code="verifyHasDelta ? 'OVERDUE' : 'DONE'"
              :dict="{ DONE: '无差异，可关闭', OVERDUE: '存在差异，请确认' }"
              :tones="{ DONE: 'done', OVERDUE: 'warning' }"
              dot
            />
          </span>
        </div>
        <div v-if="verifyResult.diff?.note" class="cfg-muted">{{ verifyResult.diff.note }}</div>

        <div class="qc-section-title">当前影响快照（{{ verifyResult.items.length }} 条）</div>
        <AppTable
          :rows="verifyResult.items"
          :columns="[
            { key: 'objectTypeLabel', title: '类型', width: 100 },
            { key: 'objectNo', title: '对象', minWidth: 140 },
            { key: 'productName', title: '产品 / 物料', minWidth: 130 },
            { key: 'qty', title: '数量', width: 90, align: 'right', type: 'number' },
            { key: 'amount', title: '金额', width: 100, align: 'right', type: 'number' },
            { key: 'handled', title: '跟进', width: 84 },
          ]"
          row-key="id"
          empty="当前没有受影响对象"
          testid="rd-ecn-verify-items"
        >
          <template #cell-objectTypeLabel="{ row }">{{ row.objectTypeLabel ?? row.objectType }}</template>
          <template #cell-objectNo="{ row }"><span class="cfg-mono">{{ row.objectNo ?? '—' }}</span></template>
          <template #cell-productName="{ row }">
            <span :class="row.productName ? '' : 'cfg-muted'">{{ row.productName ?? '—' }}</span>
          </template>
          <template #cell-qty="{ row }"><span class="cfg-mono">{{ formatQty(row.qty) }}</span></template>
          <template #cell-amount="{ row }"><span class="cfg-mono">{{ toNumber(row.amount).toFixed(2) }}</span></template>
          <template #cell-handled="{ row }">
            <QcStatusTag
              :code="row.handledFlag ? 'DONE' : 'PENDING'"
              :dict="{ DONE: '已处理', PENDING: '待处理' }"
              :tones="{ DONE: 'done', PENDING: 'warning' }"
              dot
            />
          </template>
        </AppTable>
      </template>
    </div>
  </AppModal>
</template>
