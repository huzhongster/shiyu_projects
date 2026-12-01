<script setup lang="ts">
/**
 * FIN-04 账龄分析。
 *
 * 按往来单位汇总 0-30 / 31-60 / 61-90 / 90+ 四档余额，可指定截止日重算，
 * 并可直接下钻到超期单据清单。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import {
  financeApi,
  formatDate,
  formatMoney,
  toNumber,
  today,
} from '@/services/financeApi'
import type {
  AgingPartnerRow,
  AgingResult,
  FinanceInvoice,
  InvoiceDirection,
  OverdueLevel,
} from '@/services/financeApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import FinKpi from '@/modules/fin/components/FinKpi.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/fin/fin.css'

const store = useAppStore()
const router = useRouter()

const direction = ref<InvoiceDirection>('AR')
const asOf = ref(today())
const isAr = computed(() => direction.value === 'AR')
const partnerLabel = computed(() => (isAr.value ? '客户' : '供应商'))

const EMPTY: AgingResult = { direction: 'AR', asOf: today(), buckets: [], total: 0, partners: [] }

const aging = useAsyncData(
  () => financeApi.aging(direction.value, asOf.value || undefined),
  EMPTY,
)

const rows = computed(() => aging.data.value.partners)
const total = computed(() => toNumber(aging.data.value.total))
const bucketMax = computed(() =>
  Math.max(1, ...aging.data.value.buckets.map((item) => toNumber(item.amount))),
)

const columns = computed<TableColumn[]>(() => [
  { key: 'partnerName', title: partnerLabel.value, minWidth: 180, primary: true },
  { key: 'count', title: '单据数', width: 88, align: 'right', type: 'number' },
  { key: 'b0_30', title: '0-30 天', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'b31_60', title: '31-60 天', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'b61_90', title: '61-90 天', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'b90p', title: '90 天以上', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'total', title: '合计', width: 124, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'ops', title: '操作', width: 96, fixed: 'right' },
])

function switchDirection(key: string): void {
  direction.value = key === 'AP' ? 'AP' : 'AR'
  aging.reload()
}

function reload(): void {
  aging.reload()
}

onMounted(reload)

function reset(): void {
  asOf.value = today()
  aging.reload()
}

function exportCsv(): void {
  downloadCsv(
    `${partnerLabel.value}账龄-${asOf.value}`,
    [partnerLabel.value, '单据数', '0-30 天', '31-60 天', '61-90 天', '90 天以上', '合计'],
    ['partnerName', 'count', 'b0_30', 'b31_60', 'b61_90', 'b90p', 'total'],
    rows.value as unknown as Array<Record<string, unknown>>,
  )
}

function goDetail(raw: Record<string, unknown>): void {
  const row = raw as unknown as AgingPartnerRow
  router.push({
    path: isAr.value ? '/fin/FIN-01' : '/fin/FIN-02',
    query: { keyword: row.partnerName },
  })
}

/* ------------------------------------------------------------ 超期明细 */
const overdueOpen = ref(false)
const overdueLoading = ref(false)
const overdueLevel = ref('')
const overdueLevels = ref<OverdueLevel[]>([])
const overdueRows = ref<FinanceInvoice[]>([])
const overdueAmount = ref(0)

async function openOverdue(level = ''): Promise<void> {
  overdueOpen.value = true
  overdueLoading.value = true
  overdueLevel.value = level
  try {
    const data = await financeApi.overdue(direction.value, level || undefined)
    overdueRows.value = data.list
    overdueLevels.value = data.levels
    overdueAmount.value = toNumber(data.amount)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    overdueLoading.value = false
  }
}

const overdueColumns: TableColumn[] = [
  { key: 'docNo', title: '单据号', minWidth: 160, primary: true },
  { key: 'partnerName', title: '往来单位', minWidth: 150 },
  { key: 'dueDate', title: '到期日', width: 110, format: (v) => formatDate(v) },
  { key: 'balance', title: '余额', width: 118, align: 'right', type: 'number',
    format: (v) => formatMoney(v) },
  { key: 'overdueDays', title: '逾期(天)', width: 96, align: 'right', type: 'number' },
  { key: 'levelLabel', title: '风险等级', width: 108 },
]
</script>

<template>
  <CfgLayout
    page-id="FIN-04"
    :loading="aging.loading.value && !rows.length"
    :error="aging.error.value"
    @retry="reload"
  >
    <template #head>
      <FinKpi :label="isAr ? '应收余额' : '应付余额'" :value="formatMoney(total)" tone="brand" />
      <FinKpi :label="partnerLabel + '数'" :value="rows.length" />
      <FinKpi
        label="90 天以上"
        :value="formatMoney(aging.data.value.buckets.find((b) => b.key === 'b90p')?.amount)"
        tone="danger"
      />
      <FinKpi label="截止日" :value="formatDate(aging.data.value.asOf)" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="clipboard" @click="openOverdue('')">超期清单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">分档金额</div>
        <div class="cfg-panel__body">
          <div class="fin-bucket">
            <div v-for="bucket in aging.data.value.buckets" :key="bucket.key" class="fin-bucket__row">
              <span>{{ bucket.label }}</span>
              <span class="fin-bucket__track">
                <span
                  class="fin-bucket__bar"
                  :class="bucket.key === 'b90p' ? 'fin-bucket__bar--danger'
                    : bucket.key === 'b61_90' ? 'fin-bucket__bar--warn' : ''"
                  :style="{ width: `${Math.round((toNumber(bucket.amount) / bucketMax) * 100)}%` }"
                />
              </span>
              <span class="fin-bucket__amount">{{ formatMoney(bucket.amount) }}</span>
            </div>
          </div>
          <p class="fin-note">
            截止日 {{ formatDate(aging.data.value.asOf) }}；账龄 = 截止日 − 到期日，未到期计入 0-30 档。
          </p>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">风险分级</div>
        <div class="cfg-panel__body">
          <div class="fin-detail">
            <button
              v-for="level in overdueLevels"
              :key="level.value"
              class="fin-detail__row"
              type="button"
              style="width: 100%; background: none; border-left: 0; border-right: 0; border-top: 0; cursor: pointer"
              @click="openOverdue(level.value)"
            >
              <span>{{ level.label }}</span>
              <strong>{{ formatMoney(level.amount) }}</strong>
            </button>
          </div>
          <p v-if="!overdueLevels.length" class="fin-note">点「超期清单」加载分级</p>
        </div>
      </div>
    </template>

    <AppTabs
      :items="[{ key: 'AR', label: '应收账龄' }, { key: 'AP', label: '应付账龄' }]"
      :model-value="direction"
      @update:model-value="switchDirection"
    />

    <div class="cfg-panel">
      <div class="cfg-panel__head">计算口径</div>
      <div class="cfg-panel__body">
        <div class="fin-inline">
          <CfgField label="截止日">
            <AppInput v-model="asOf" type="date" />
          </CfgField>
          <CfgButton variant="soft" icon="filter" @click="reload">重算</CfgButton>
          <CfgButton variant="ghost" @click="reset">回到今天</CfgButton>
          <span class="fin-note">共 {{ rows.length }} 家{{ partnerLabel }}</span>
        </div>
      </div>
    </div>

    <AppTable
      :rows="rows"
      :columns="columns"
      row-key="partnerId"
      :loading="aging.loading.value"
      empty="所选口径下没有未结清余额"
      testid="fin-aging"
      @row-click="goDetail"
    >
      <template #cell-total="{ row }">
        <span class="fin-strong">{{ formatMoney(row.total) }}</span>
      </template>
      <template #cell-b90p="{ row }">
        <span :class="toNumber(row.b90p) > 0 ? 'fin-loss' : 'cfg-muted'">
          {{ formatMoney(row.b90p) }}
        </span>
      </template>
      <template #cell-ops="{ row }">
        <div class="cfg-ops" @click.stop>
          <CfgButton variant="ghost" size="sm" @click="goDetail(row)">明细</CfgButton>
        </div>
      </template>
    </AppTable>
  </CfgLayout>

  <AppDrawer
    :open="overdueOpen"
    :title="`${isAr ? '应收' : '应付'}超期清单`"
    :width="640"
    @close="overdueOpen = false"
  >
    <div class="fin-inline" style="margin-bottom: var(--sp-3)">
      <CfgButton
        v-for="level in [{ value: '', label: '全部' }, ...overdueLevels]"
        :key="level.value || 'all'"
        :variant="overdueLevel === level.value ? 'primary' : 'ghost'"
        size="sm"
        @click="openOverdue(level.value)"
      >{{ level.label }}</CfgButton>
      <span class="fin-note">合计 {{ formatMoney(overdueAmount) }}</span>
    </div>
    <AppTable
      :rows="overdueRows"
      :columns="overdueColumns"
      row-key="id"
      :loading="overdueLoading"
      empty="没有超期单据"
      testid="fin-overdue"
    />
  </AppDrawer>
</template>
