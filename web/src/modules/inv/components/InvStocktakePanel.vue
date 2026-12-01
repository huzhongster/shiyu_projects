<script setup lang="ts">
/**
 * 盘点执行面板（INV-05 盘点单详情抽屉）。
 *
 * 流程：创建盘点单（草稿）→ 录入实盘数（自动转「盘点中」）→ 完成盘点（按差异生成调整流水）。
 * 规则（BR-INV-041）：差异率 > 5% 时必须填写差异原因，否则后端返回 40001。
 */
import { computed, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import { useAppStore } from '@/app/store'
import { formatMoney, formatQty, inventoryApi } from '@/services/inventoryApi'
import { STOCKTAKE_STATUS, STOCKTAKE_STATUS_TONE } from '@/services/inventoryTypes'
import type { InvStocktake, InvStocktakeLine } from '@/services/inventoryTypes'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import InvKpi from '@/modules/inv/components/InvKpi.vue'
import InvStatusTag from '@/modules/inv/components/InvStatusTag.vue'
import '@/modules/cfg/cfg.css'
import '@/modules/inv/inv.css'

const props = defineProps<{ open: boolean; stocktakeId: number | null }>()
const emit = defineEmits<{ close: []; changed: [] }>()

const store = useAppStore()

const detail = ref<InvStocktake | null>(null)
const loading = ref(false)
const saving = ref(false)
const counts = reactive<Record<number, string>>({})

const editable = computed(() => ['DRAFT', 'COUNTING'].includes(detail.value?.status ?? ''))

async function load(): Promise<void> {
  if (!props.stocktakeId) return
  loading.value = true
  try {
    const data = await inventoryApi.stocktakeDetail(props.stocktakeId)
    detail.value = data
    Object.keys(counts).forEach((key) => delete counts[Number(key)])
    for (const line of data.lines ?? []) {
      counts[line.id] = line.countQty === null || line.countQty === undefined
        ? ''
        : String(line.countQty)
    }
  } catch (error) {
    store.notify(error instanceof Error ? error.message : '加载盘点单失败', 'error')
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.open, props.stocktakeId] as const,
  ([open]) => {
    if (open) void load()
  },
  { immediate: true },
)

function diffOf(line: InvStocktakeLine): number | null {
  const raw = counts[line.id]
  if (raw === undefined || raw.trim() === '') return null
  const value = Number(raw)
  if (Number.isNaN(value)) return null
  return value - Number(line.bookQty)
}

const filledCount = computed(() =>
  (detail.value?.lines ?? []).filter((line) => diffOf(line) !== null).length,
)

async function saveCounts(): Promise<void> {
  if (!detail.value) return
  const lines = Object.entries(counts)
    .filter(([, value]) => value !== '')
    .map(([key, value]) => ({ lineId: Number(key), countQty: Number(value) }))
  if (!lines.length) {
    store.notify('请至少录入一行实盘数量', 'warning')
    return
  }
  saving.value = true
  try {
    await inventoryApi.saveStocktakeCounts(detail.value.id, lines)
    store.notify('盘点数量已保存', 'success')
    await load()
    emit('changed')
  } catch (error) {
    store.notify(error instanceof Error ? error.message : '保存失败', 'error')
  } finally {
    saving.value = false
  }
}

/* -------------------------------------------------------------- 完成 / 取消 */
const finishOpen = ref(false)
const finishReason = ref('')
const finishError = ref('')
const finishSaving = ref(false)
const needReason = computed(() => Math.abs(Number(detail.value?.diffRate ?? 0)) > 0.05)

function openFinish(): void {
  finishError.value = ''
  finishReason.value = ''
  finishOpen.value = true
}

async function submitFinish(): Promise<void> {
  if (!detail.value) return
  if (needReason.value && !finishReason.value.trim()) {
    finishError.value = '差异率超过 5%，必须填写差异原因'
    return
  }
  finishSaving.value = true
  try {
    await inventoryApi.finishStocktake(detail.value.id, {
      reason: finishReason.value.trim() || undefined,
    })
    store.notify('盘点已完成，差异已生成调整流水', 'success')
    finishOpen.value = false
    emit('changed')
    emit('close')
  } catch (error) {
    finishError.value = error instanceof Error ? error.message : '完成盘点失败'
  } finally {
    finishSaving.value = false
  }
}

const cancelOpen = ref(false)
const cancelReason = ref('')
const cancelSaving = ref(false)

async function submitCancel(): Promise<void> {
  if (!detail.value) return
  cancelSaving.value = true
  try {
    await inventoryApi.cancelStocktake(detail.value.id, {
      reason: cancelReason.value.trim() || undefined,
    })
    store.notify('盘点单已作废', 'success')
    cancelOpen.value = false
    emit('changed')
    emit('close')
  } catch (error) {
    store.notify(error instanceof Error ? error.message : '作废失败', 'error')
  } finally {
    cancelSaving.value = false
  }
}
</script>

<template>
  <AppDrawer
    :open="open"
    :title="detail ? `盘点单 ${detail.stNo}` : '盘点单'"
    :width="640"
    :loading="saving"
    :show-footer="editable"
    confirm-text="保存盘点数"
    @close="emit('close')"
    @confirm="saveCounts"
  >
    <div v-if="loading" class="cfg-muted">加载中…</div>
    <template v-else-if="detail">
      <div class="inv-kpis">
        <InvKpi label="盘点状态" :value="STOCKTAKE_STATUS[detail.status] ?? detail.status" />
        <InvKpi label="账面数量" :value="formatQty(detail.bookQty)" />
        <InvKpi
          label="差异数量"
          :value="formatQty(detail.diffQty)"
          :tone="Number(detail.diffQty ?? 0) < 0 ? 'danger' : 'brand'"
        />
        <InvKpi label="差异金额" :value="formatMoney(detail.diffAmount)" />
        <InvKpi
          label="差异率"
          :value="`${(Number(detail.diffRate ?? 0) * 100).toFixed(2)}%`"
          :tone="Math.abs(Number(detail.diffRate ?? 0)) > 0.05 ? 'warn' : 'default'"
        />
      </div>

      <dl class="inv-kv-tight">
        <div><dt>盘点仓库</dt><dd>{{ detail.warehouseName ?? '—' }}</dd></div>
        <div><dt>盘点方式</dt><dd>{{ detail.countModeLabel ?? detail.countMode }}</dd></div>
        <div>
          <dt>状态</dt>
          <dd>
            <InvStatusTag
              :code="detail.status"
              :dict="STOCKTAKE_STATUS"
              :tones="STOCKTAKE_STATUS_TONE"
              dot
            />
          </dd>
        </div>
        <div><dt>明细行数</dt><dd>{{ detail.lineCount }}</dd></div>
        <div><dt>已录数</dt><dd>{{ filledCount }} / {{ detail.lines?.length ?? 0 }}</dd></div>
        <div><dt>差异行数</dt><dd>{{ detail.diffCount }}</dd></div>
        <div><dt>开始时间</dt><dd>{{ detail.startedAt ?? '—' }}</dd></div>
        <div><dt>完成时间</dt><dd>{{ detail.finishedAt ?? '—' }}</dd></div>
      </dl>

      <div class="inv-section-title">实盘录入</div>
      <div class="inv-count-grid">
        <div class="inv-count-grid__head">
          <span>#</span><span>物料</span><span>账面</span><span>实盘</span><span>差异</span><span />
        </div>
        <div v-for="(line, index) in detail.lines ?? []" :key="line.id" class="inv-count-grid__row">
          <span>{{ index + 1 }}</span>
          <span>
            <div>{{ line.productName ?? '—' }}</div>
            <div class="cfg-muted">{{ line.productCode ?? '—' }}</div>
          </span>
          <span>{{ formatQty(line.bookQty) }}</span>
          <span>
            <input
              v-model="counts[line.id]"
              class="cfg-input"
              type="number"
              step="0.0001"
              :disabled="!editable"
              :data-testid="`inv-count-${line.id}`"
            />
          </span>
          <span>
            <span
              v-if="diffOf(line) !== null"
              :class="Number(diffOf(line)) > 0 ? 'inv-diff-up' : Number(diffOf(line)) < 0 ? 'inv-diff-down' : ''"
            >
              {{ formatQty(diffOf(line)) }}
            </span>
            <span v-else class="cfg-muted">—</span>
          </span>
          <span>
            <span v-if="line.batchNo" class="inv-batch-chip">{{ line.batchNo }}</span>
          </span>
        </div>
      </div>

      <div v-if="editable" class="cfg-inline" style="margin-top: 12px">
        <button class="cfg-link" type="button" @click="openFinish">完成盘点并生成调整</button>
        <button class="cfg-link" type="button" @click="cancelOpen = true">作废盘点单</button>
      </div>
      <div v-else class="inv-note" style="margin-top: 12px">
        盘点单已完成或已作废，明细只读。
      </div>
    </template>
  </AppDrawer>

  <AppModal
    :open="finishOpen"
    title="完成盘点"
    :loading="finishSaving"
    confirm-text="确认完成"
    @close="finishOpen = false"
    @confirm="submitFinish"
  >
    <p class="cfg-muted">
      完成后将按差异生成盘盈 / 盘亏调整流水，并同步结存与批次台账。
      <template v-if="needReason">当前差异率 {{ ((detail?.diffRate ?? 0) * 100).toFixed(2) }}% 超过 5%，
        必须填写差异原因。</template>
    </p>
    <CfgField label="差异原因" :required="needReason">
      <textarea v-model="finishReason" class="cfg-input" rows="3" placeholder="如：领用未登记 / 计量误差" />
    </CfgField>
    <div v-if="finishError" class="cfg-danger">{{ finishError }}</div>
  </AppModal>

  <AppModal
    :open="cancelOpen"
    title="作废盘点单"
    :loading="cancelSaving"
    confirm-variant="danger"
    confirm-text="确认作废"
    @close="cancelOpen = false"
    @confirm="submitCancel"
  >
    <CfgField label="作废原因">
      <textarea v-model="cancelReason" class="cfg-input" rows="3" placeholder="可选" />
    </CfgField>
  </AppModal>
</template>
