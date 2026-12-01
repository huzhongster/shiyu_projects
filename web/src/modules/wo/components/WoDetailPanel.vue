<script setup lang="ts">
/**
 * 工单详情面板（WO-04 页面主体 / WO-01 详情抽屉共用）。
 *
 * 数据：`GET /work-orders/{id}` 一次性返回 任务 + 工序节点 + 进度 + 领料摘要 + 报工条数，
 * 报工明细另查 `GET /work-reports?woId=`。
 * 动作：完全由后端 `allowedEvents` 驱动（DRAFT→START/CANCEL，RUNNING→FINISH …），
 * 前端不自己推断状态机，避免与后端 `state_machines.py` 分叉。
 */
import { computed, onMounted, ref, watch } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import AppTag from '@/components/ui/AppTag.vue'
import ProcessRail from '@/components/business/ProcessRail.vue'
import CustomFieldSection from '@/components/dynamic/CustomFieldSection.vue'
import { useAppStore } from '@/app/store'
import {
  formatDateTime,
  formatMoney,
  formatQty,
  toNumber,
  workOrderApi,
} from '@/services/workOrderApi'
import type { ProcessNode, WorkOrderDetail } from '@/services/workOrderApi'
import { workReportsApi } from '@/services/workReportApi'
import type { WorkReport } from '@/services/workReportApi'
import type { TabItem, TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoProgress from './WoProgress.vue'
import {
  APPROVE_LABELS,
  approveTone,
  canDo,
  osStatusLabel,
  priorityLabel,
  priorityTone,
  taskStatusLabel,
  taskStatusTone,
  woStatusLabel,
  woStatusTone,
} from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const props = withDefaults(defineProps<{ woId: number; compact?: boolean }>(), { compact: false })
const emit = defineEmits<{ changed: []; close: [] }>()

const store = useAppStore()
const tab = ref('tasks')
const acting = ref('')
const focusTaskId = ref(0)

const detail = useAsyncData<WorkOrderDetail | null>(
  () => (props.woId ? workOrderApi.detail(props.woId) : Promise.resolve(null)),
  null,
)

const reports = useAsyncData<WorkReport[]>(async () => {
  if (!props.woId) return []
  const page = await workReportsApi.list({ woId: props.woId, pageSize: 50 })
  return page.list
}, [])

const wo = computed(() => detail.data.value)
const nodes = computed<ProcessNode[]>(() => (wo.value?.processNodes ?? []) as unknown as ProcessNode[])
const materialItems = computed(() => wo.value?.materialSummary?.items ?? [])
const summary = computed(() => wo.value?.materialSummary?.summary ?? null)
const percent = computed(() => toNumber(wo.value?.progress?.percent ?? wo.value?.percent))

const tabs = computed<TabItem[]>(() => [
  { key: 'tasks', label: '工序任务', count: wo.value?.tasks?.length ?? 0 },
  { key: 'materials', label: '领料需求', count: materialItems.value.length },
  { key: 'reports', label: '报工记录', count: reports.data.value.length },
])

const taskColumns: TableColumn[] = [
  { key: 'seq', title: '#', width: 48, align: 'right' },
  { key: 'processName', title: '工序', minWidth: 140 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'qty', title: '完成 / 计划', width: 130, align: 'right' },
  { key: 'assigneeName', title: '负责人', width: 100 },
]

const materialColumns: TableColumn[] = [
  { key: 'materialName', title: '物料', minWidth: 150 },
  { key: 'requireQty', title: '需求', width: 84, align: 'right' },
  { key: 'netIssuedQty', title: '已领净额', width: 92, align: 'right' },
  { key: 'remainingQty', title: '待领', width: 84, align: 'right' },
  { key: 'stockQty', title: '库存', width: 84, align: 'right' },
]

const reportColumns: TableColumn[] = [
  { key: 'reportNo', title: '报工单号', width: 150 },
  { key: 'reporterName', title: '报工人', width: 96 },
  { key: 'goodQty', title: '合格', width: 76, align: 'right' },
  { key: 'defectQty', title: '不良', width: 76, align: 'right' },
  { key: 'wageAmount', title: '计件工资', width: 96, align: 'right' },
  { key: 'approveStatus', title: '审批', width: 96 },
  { key: 'createdAt', title: '时间', minWidth: 140 },
]

const taskRows = computed(() =>
  (wo.value?.tasks ?? []).map((task) => ({
    ...task,
    processName: task.processName ?? task.processNameSnapshot ?? '—',
    qty: `${formatQty(task.goodQty)} / ${formatQty(task.planQty)}`,
  })),
)

const canStart = computed(() => canDo(wo.value?.allowedEvents, 'START'))
const canWithdraw = computed(() => canDo(wo.value?.allowedEvents, 'WITHDRAW'))
const canFinish = computed(() => canDo(wo.value?.allowedEvents, 'FINISH'))
const canCancel = computed(() => canDo(wo.value?.allowedEvents, 'CANCEL'))
const isUrgent = computed(() => wo.value?.priority === 'URGENT')

/* ------------------------------------------------------------------ 动作 */
async function reload(): Promise<void> {
  await Promise.all([detail.reload(), reports.reload()])
}

async function run(key: string, action: () => Promise<unknown>, message: string): Promise<void> {
  acting.value = key
  try {
    await action()
    store.notify(message, 'success')
    await reload()
    emit('changed')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = ''
  }
}

function startOrder(): void {
  void run('start', () => workOrderApi.start(props.woId), '工单已开工')
}

function withdrawOrder(): void {
  void run('withdraw', () => workOrderApi.withdraw(props.woId), '工单已撤回')
}

function finishOrder(): void {
  void run('finish', () => workOrderApi.finish(props.woId), '工单已完工')
}

function toggleUrgent(): void {
  const next = !isUrgent.value
  void run('urgent', () => workOrderApi.setUrgent(props.woId, next), next ? '已标记加急' : '已取消加急')
}

/* 取消需要原因 */
const cancelOpen = ref(false)
const cancelReason = ref('')

function openCancel(): void {
  cancelReason.value = ''
  cancelOpen.value = true
}

async function confirmCancel(): Promise<void> {
  if (!cancelReason.value.trim()) {
    store.notify('请填写取消原因', 'warning')
    return
  }
  acting.value = 'cancel'
  try {
    await workOrderApi.cancel(props.woId, cancelReason.value.trim())
    cancelOpen.value = false
    store.notify('工单已取消', 'success')
    await reload()
    emit('changed')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = ''
  }
}

function selectNode(node: { id: string | number }): void {
  tab.value = 'tasks'
  focusTaskId.value = Number(node.id)
}

/* ------------------------------------------------------- 自定义字段（F-PLT-009） */
const customValues = ref<Record<string, unknown>>({})
const savingCustom = ref(false)
// 只有草稿态可改：开工后 `work_order` 状态机再无回到可编辑编辑窗口的路径
// （`allowedEvents` 里没有 UPDATE 这类事件，所以直接判 status）。
const canEditCustom = computed(() => wo.value?.status === 'DRAFT')

watch(
  () => wo.value?.customFields,
  (value) => {
    customValues.value = { ...(value ?? {}) }
  },
  { immediate: true },
)

async function saveCustom(): Promise<void> {
  savingCustom.value = true
  try {
    await workOrderApi.update(props.woId, { customFields: customValues.value })
    store.notify('扩展信息已保存', 'success')
    await reload()
    emit('changed')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    savingCustom.value = false
  }
}

onMounted(reload)
watch(() => props.woId, reload)
</script>

<template>
  <div class="wo-detail" data-testid="wo-detail">
    <div v-if="detail.loading.value && !wo" class="cfg-muted">加载中…</div>
    <div v-else-if="detail.error.value" class="cfg-alert">
      <span class="cfg-alert__icon">!</span>
      <span class="cfg-alert__text">{{ detail.error.value }}</span>
    </div>

    <template v-else-if="wo">
      <!-- 头卡 -->
      <div class="wo-hero">
        <div class="wo-hero__main">
          <div class="wo-hero__no">
            {{ wo.woNo }}
            <AppTag :tone="woStatusTone(wo.status)" size="sm">{{ wo.statusLabel || woStatusLabel(wo.status) }}</AppTag>
            <AppTag v-if="wo.delayLabel" tone="delay" size="sm">{{ wo.delayLabel }}</AppTag>
          </div>
          <div class="wo-hero__product">
            {{ wo.productName ?? '—' }}
            <span class="cfg-muted">· {{ wo.productCode ?? '—' }}</span>
            <template v-if="wo.productSpec"> · {{ wo.productSpec }}</template>
          </div>
          <div class="wo-hero__tags">
            <AppTag :tone="priorityTone(wo.priority)" size="sm" dot>
              {{ wo.priorityLabel || priorityLabel(wo.priority) }}
            </AppTag>
            <AppTag tone="neutral" size="sm">{{ wo.sourceLabel ?? wo.source ?? '—' }}</AppTag>
            <span class="cfg-muted">负责人 {{ wo.ownerName ?? '未指派' }}</span>
            <span class="cfg-muted">计划 {{ formatDateTime(wo.planStartAt) }} → {{ formatDateTime(wo.planEndAt) }}</span>
          </div>
        </div>
        <div class="wo-hero__side">
          <div class="wo-hero__qty">
            {{ formatQty(wo.planQty) }}<small>{{ wo.unitName ?? '件' }}</small>
          </div>
          <WoProgress :percent="percent" :done="wo.status === 'FINISHED'" :warn="Boolean(wo.delayLabel)" />
          <span class="cfg-muted">
            合格 {{ formatQty(wo.goodQtyTotal) }} · 不良 {{ formatQty(wo.defectQtyTotal) }}
            · 报工 {{ wo.reports ?? 0 }} 次
          </span>
        </div>
      </div>

      <!-- 动作 -->
      <div class="cfg-toolbar" style="margin-top: var(--sp-3)">
        <CfgButton v-if="canStart" variant="primary" icon="power" :loading="acting === 'start'" @click="startOrder">开工</CfgButton>
        <CfgButton v-if="canFinish" variant="primary" icon="check" :loading="acting === 'finish'" @click="finishOrder">完工</CfgButton>
        <CfgButton v-if="canWithdraw" variant="soft" icon="reset" :loading="acting === 'withdraw'" @click="withdrawOrder">撤回</CfgButton>
        <CfgButton v-if="canCancel" variant="ghost" icon="close" :loading="acting === 'cancel'" @click="openCancel">取消工单</CfgButton>
        <CfgButton variant="ghost" icon="star" :loading="acting === 'urgent'" @click="toggleUrgent">
          {{ isUrgent ? '取消加急' : '标记加急' }}
        </CfgButton>
        <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      </div>

      <!-- 工序泳道 -->
      <div class="wo-section-title">工序进度</div>
      <div class="wo-rail">
        <div class="wo-rail__hint">
          <span>点击节点查看对应任务</span>
          <span>{{ wo.progress?.taskDone ?? 0 }} / {{ wo.progress?.taskTotal ?? 0 }} 道工序已完成</span>
        </div>
        <ProcessRail
          v-if="nodes.length"
          :nodes="nodes"
          :delayed="Boolean(wo.delayLabel)"
          @select="selectNode"
        />
        <div v-else class="cfg-muted">该工单没有工艺路线任务</div>
      </div>

      <!-- 产量进度 -->
      <div class="wo-flow" style="margin-top: var(--sp-3)">
        <div class="wo-flow__cell">
          <div class="wo-flow__label">计划</div>
          <div class="wo-flow__value">{{ formatQty(wo.planQty) }}</div>
        </div>
        <div class="wo-flow__cell">
          <div class="wo-flow__label">已派工</div>
          <div class="wo-flow__value">
            {{ formatQty((wo.tasks ?? []).reduce((sum, task) => sum + toNumber(task.dispatchedQty), 0)) }}
          </div>
        </div>
        <div class="wo-flow__cell wo-flow__cell--in">
          <div class="wo-flow__label">合格产出</div>
          <div class="wo-flow__value">{{ formatQty(wo.goodQtyTotal) }}</div>
        </div>
        <div class="wo-flow__cell wo-flow__cell--out">
          <div class="wo-flow__label">不良</div>
          <div class="wo-flow__value">{{ formatQty(wo.defectQtyTotal) }}</div>
        </div>
        <div class="wo-flow__cell wo-flow__cell--net">
          <div class="wo-flow__label">完成率</div>
          <div class="wo-flow__value">{{ Math.round(percent) }}%</div>
        </div>
      </div>

      <!-- 自定义字段：实体没配过字段时自动不渲染 -->
      <div v-if="canEditCustom" class="wo-custom">
        <CustomFieldSection
          v-model="customValues"
          entity="work_order"
          title="扩展信息"
          :columns="2"
        />
        <div class="wo-custom__actions">
          <CfgButton
            variant="primary"
            icon="check"
            :loading="savingCustom"
            data-testid="wo-custom-save"
            @click="saveCustom"
          >
            保存扩展信息
          </CfgButton>
        </div>
      </div>
      <div v-else class="wo-custom">
        <CustomFieldSection
          :model-value="customValues"
          entity="work_order"
          title="扩展信息"
          :columns="2"
          readonly
        />
      </div>

      <!-- 分区 -->
      <div class="cfg-panel" style="margin-top: var(--sp-4)">
        <div class="cfg-panel__head">
          <AppTabs v-model="tab" :items="tabs" aria-label="工单详情分区" />
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <template v-if="tab === 'tasks'">
            <AppTable
              :rows="taskRows as unknown as Record<string, unknown>[]"
              :columns="taskColumns"
              row-key="id"
              :show-index="false"
              testid="wo-detail-tasks"
              empty="该工单尚未生成工序任务"
            >
              <template #cell-processName="{ row }">
                <div :class="Number(row.id) === focusTaskId ? 'wo-ok' : ''">
                  {{ row.processName }}
                  <AppTag v-if="Number(row.id) === focusTaskId" tone="done" size="sm">当前</AppTag>
                </div>
                <div class="cfg-muted">
                  <span v-if="row.isKey" class="wo-inline-tags"><AppTag tone="warning" size="sm">关键工序</AppTag></span>
                  <span v-if="row.outsourceStatus">委外 {{ osStatusLabel(row.outsourceStatus) }}</span>
                </div>
              </template>
              <template #cell-status="{ value }">
                <AppTag :tone="taskStatusTone(value)" size="sm">{{ taskStatusLabel(value) }}</AppTag>
              </template>
              <template #cell-qty="{ value }"><span class="num">{{ value }}</span></template>
            </AppTable>
          </template>

          <template v-else-if="tab === 'materials'">
            <div class="cfg-panel__body" style="padding: var(--sp-3) var(--sp-4)">
              <div class="wo-flow">
                <div class="wo-flow__cell">
                  <div class="wo-flow__label">需求合计</div>
                  <div class="wo-flow__value">{{ formatQty(summary?.requiredTotal) }}</div>
                </div>
                <div class="wo-flow__cell wo-flow__cell--in">
                  <div class="wo-flow__label">已领</div>
                  <div class="wo-flow__value">{{ formatQty(summary?.issuedTotal) }}</div>
                </div>
                <div class="wo-flow__cell">
                  <div class="wo-flow__label">已退</div>
                  <div class="wo-flow__value">{{ formatQty(summary?.returnedTotal) }}</div>
                </div>
                <div class="wo-flow__cell wo-flow__cell--out">
                  <div class="wo-flow__label">待领</div>
                  <div class="wo-flow__value">{{ formatQty(summary?.remainingTotal) }}</div>
                </div>
                <div class="wo-flow__cell wo-flow__cell--net">
                  <div class="wo-flow__label">齐套</div>
                  <div class="wo-flow__value">{{ summary?.allIssued ? '已齐套' : '未齐套' }}</div>
                </div>
              </div>
            </div>
            <AppTable
              :rows="materialItems as unknown as Record<string, unknown>[]"
              :columns="materialColumns"
              row-key="materialId"
              :show-index="false"
              testid="wo-detail-materials"
              empty="该工单未绑定 BOM，或 BOM 无用料行"
            >
              <template #cell-materialName="{ row }">
                <div>{{ row.materialName ?? '—' }}</div>
                <div class="cfg-muted">{{ row.materialCode ?? '—' }} · 单位用量 {{ formatQty(row.qtyPerUnit) }}</div>
              </template>
              <template #cell-requireQty="{ value }"><span class="num">{{ formatQty(value) }}</span></template>
              <template #cell-netIssuedQty="{ value }"><span class="num">{{ formatQty(value) }}</span></template>
              <template #cell-remainingQty="{ value }">
                <span class="num" :class="toNumber(value) > 0 ? 'wo-shortage' : 'wo-ok'">{{ formatQty(value) }}</span>
              </template>
              <template #cell-stockQty="{ value }"><span class="num">{{ formatQty(value) }}</span></template>
            </AppTable>
            <div class="cfg-toolbar" style="padding: var(--sp-2) var(--sp-4)">
              <CfgButton variant="soft" size="sm" icon="box" @click="$router.push('/wo/WO-10')">去领料退料</CfgButton>
            </div>
          </template>

          <template v-else>
            <AppTable
              :rows="reports.data.value as unknown as Record<string, unknown>[]"
              :columns="reportColumns"
              row-key="id"
              :loading="reports.loading.value"
              :show-index="false"
              testid="wo-detail-reports"
              empty="暂无报工记录"
            >
              <template #cell-reportNo="{ value }"><span class="cfg-mono">{{ value }}</span></template>
              <template #cell-goodQty="{ value }"><span class="num cfg-strong">{{ formatQty(value) }}</span></template>
              <template #cell-defectQty="{ value }">
                <span class="num" :class="toNumber(value) > 0 ? 'wo-shortage' : 'cfg-muted'">{{ formatQty(value) }}</span>
              </template>
              <template #cell-wageAmount="{ value }"><span class="num">{{ formatMoney(value) }}</span></template>
              <template #cell-approveStatus="{ value }">
                <AppTag :tone="approveTone(value)" size="sm">{{ APPROVE_LABELS[String(value)] ?? value }}</AppTag>
              </template>
              <template #cell-createdAt="{ value }"><span class="cfg-mono cfg-muted">{{ formatDateTime(value) }}</span></template>
            </AppTable>
          </template>
        </div>
      </div>

      <div v-if="wo.remark" class="cfg-note" style="margin-top: var(--sp-3)">备注：{{ wo.remark }}</div>
    </template>

    <AppModal
      :open="cancelOpen"
      title="取消工单"
      :width="480"
      confirm-text="确认取消"
      confirm-variant="danger"
      :loading="acting === 'cancel'"
      @close="cancelOpen = false"
      @confirm="confirmCancel"
    >
      <CfgField label="取消原因" hint="必填，将写入工单操作留痕">
        <input v-model="cancelReason" class="cfg-input" placeholder="例如：客户取消订单" />
      </CfgField>
    </AppModal>
  </div>
</template>

<style scoped>
.wo-detail { display: flex; flex-direction: column; min-width: 0; }
.cfg-strong { font-weight: 600; }
</style>
