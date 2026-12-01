<script setup lang="ts">
/**
 * EQ-02 保养与点检
 *
 * 数据源：`GET /devices/maintenance/due`（计划 + 到期设备）、
 * `GET /devices/{id}/checks`（点检记录）。
 * 写操作：`POST /devices/{id}/maintain` 执行保养（可结案计划并顺延周期）、
 * `POST /devices/{id}/spot-check` 现场点检（NG 会把设备置为维修中）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import { useAppStore } from '@/app/store'
import { deviceApi, formatDate } from '@/services/qualityApi'
import {
  CHECK_RESULT,
  CHECK_RESULT_TONE,
  CHECK_SHIFT,
  MAINTENANCE_KIND,
  PLAN_STATUS,
  PLAN_STATUS_TONE,
  toOptions,
} from '@/services/qualityTypes'
import type { Device, DeviceCheck, DeviceMaintenancePlan } from '@/services/qualityTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { TabItem, TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'

const store = useAppStore()

const KIND_OPTIONS = toOptions(MAINTENANCE_KIND)
const RESULT_OPTIONS = toOptions(CHECK_RESULT)
const SHIFT_OPTIONS = toOptions(CHECK_SHIFT)

const tab = ref<'plans' | 'checks'>('plans')
const tabs: TabItem[] = [
  { key: 'plans', label: '保养计划' },
  { key: 'checks', label: '点检记录' },
]

const days = ref(30)
const dueInfo = useAsyncData(() => deviceApi.due(days.value), {
  devices: [] as Device[],
  plans: [] as DeviceMaintenancePlan[],
  overdue: 0,
  dueSoon: 0,
})

const ledger = useAsyncData(() => deviceApi.ledger({ page: 1, pageSize: 200 }), {
  list: [] as Device[],
  items: [] as Device[],
  total: 0,
  page: 1,
  pageSize: 200,
  totalPages: 1,
})

const devices = computed(() => ledger.data.value.items ?? ledger.data.value.list ?? [])

const pendingPlans = computed(() =>
  dueInfo.data.value.plans.filter((plan) => plan.status !== 'DONE' && plan.status !== 'SKIPPED'),
)
const donePlans = computed(
  () => dueInfo.data.value.plans.filter((plan) => plan.status === 'DONE' || plan.status === 'SKIPPED').length,
)

function reloadAll(): void {
  dueInfo.reload()
  ledger.reload()
  if (checkDeviceId.value) checks.reload()
}

/* ------------------------------------------------------------------ 保养 */
const planColumns: TableColumn[] = [
  { key: 'planNo', title: '计划单号', width: 130, type: 'text' },
  { key: 'deviceName', title: '设备', minWidth: 150 },
  { key: 'planDate', title: '计划日期', width: 116 },
  { key: 'kind', title: '保养类型', width: 110 },
  { key: 'cycleDays', title: '周期(天)', width: 92, align: 'right' },
  { key: 'executorName', title: '执行人', width: 100 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'ops', title: '操作', width: 150, fixed: 'right' },
]

function planRows(): Record<string, unknown>[] {
  return dueInfo.data.value.plans as unknown as Record<string, unknown>[]
}

const maintainOpen = ref(false)
const maintainSaving = ref(false)
const maintainError = ref('')
const maintainTarget = ref<DeviceMaintenancePlan | null>(null)
const maintainForm = reactive({
  planDate: new Date().toISOString().slice(0, 10),
  done: true,
  cost: 0 as number | string,
  cycleDays: 90 as number | string,
  kind: 'PREVENTIVE',
  executorName: '',
  items: '',
  note: '',
})

function openMaintain(plan: DeviceMaintenancePlan): void {
  maintainTarget.value = plan
  maintainForm.planDate = new Date().toISOString().slice(0, 10)
  maintainForm.done = true
  maintainForm.cost = 0
  maintainForm.cycleDays = plan.cycleDays ?? 90
  maintainForm.kind = plan.kind ?? 'PREVENTIVE'
  maintainForm.executorName = plan.executorName ?? plan.ownerName ?? ''
  maintainForm.items = Array.isArray(plan.items)
    ? plan.items.map((item) => String((item as { name?: string }).name ?? '')).join('、')
    : ''
  maintainForm.note = ''
  maintainError.value = ''
  maintainOpen.value = true
}

async function submitMaintain(): Promise<void> {
  if (!maintainTarget.value) return
  maintainSaving.value = true
  maintainError.value = ''
  try {
    await deviceApi.maintain(maintainTarget.value.deviceId, {
      planId: maintainTarget.value.id,
      planDate: maintainForm.planDate,
      done: maintainForm.done,
      cost: Number(maintainForm.cost || 0),
      cycleDays: Number(maintainForm.cycleDays || 0),
      kind: maintainForm.kind,
      executorName: maintainForm.executorName || null,
      items: maintainForm.items
        ? maintainForm.items
            .split(/[\n,，、;；]/)
            .map((name) => name.trim())
            .filter(Boolean)
            .map((name) => ({ name, result: 'OK' }))
        : null,
      note: maintainForm.note || null,
    })
    store.notify('保养已登记，下次保养日期已顺延', 'success')
    maintainOpen.value = false
    reloadAll()
  } catch (error) {
    maintainError.value = errorMessage(error)
  } finally {
    maintainSaving.value = false
  }
}

/* ------------------------------------------------------------------ 点检 */
const checkDeviceId = ref<number | ''>('')
const checks = useAsyncData(
  () => (checkDeviceId.value ? deviceApi.checks(Number(checkDeviceId.value), 50) : Promise.resolve([])),
  [] as DeviceCheck[],
)

const checkColumns: TableColumn[] = [
  { key: 'checkDate', title: '点检日期', width: 116, type: 'text' },
  { key: 'shift', title: '班次', width: 84 },
  { key: 'result', title: '结论', width: 92 },
  { key: 'items', title: '点检项', minWidth: 220 },
  { key: 'abnormalDesc', title: '异常描述', minWidth: 180 },
  { key: 'checkerName', title: '点检人', width: 100 },
]

function checkRows(): Record<string, unknown>[] {
  return checks.data.value as unknown as Record<string, unknown>[]
}

function checkItemsText(row: unknown): string {
  const items = (row as DeviceCheck).items ?? []
  return items.map((item) => `${item.name}${item.result ? `(${item.result})` : ''}`).join('、') || '—'
}

const spotOpen = ref(false)
const spotSaving = ref(false)
const spotError = ref('')
const spotDeviceId = ref<number | ''>('')
const spotForm = reactive({
  result: 'OK',
  checkDate: new Date().toISOString().slice(0, 10),
  shift: 'DAY',
  abnormalDesc: '',
  reported: false,
  checkerName: '',
})
const spotItems = ref<Array<{ name: string; result: string }>>([
  { name: '油压/气压', result: 'OK' },
  { name: '温度', result: 'OK' },
  { name: '异响/振动', result: 'OK' },
])

function openSpot(deviceId?: number): void {
  spotDeviceId.value = deviceId ?? (checkDeviceId.value || '')
  spotForm.result = 'OK'
  spotForm.checkDate = new Date().toISOString().slice(0, 10)
  spotForm.shift = 'DAY'
  spotForm.abnormalDesc = ''
  spotForm.reported = false
  spotForm.checkerName = ''
  spotItems.value = [
    { name: '油压/气压', result: 'OK' },
    { name: '温度', result: 'OK' },
    { name: '异响/振动', result: 'OK' },
  ]
  spotError.value = ''
  spotOpen.value = true
}

function addSpotItem(): void {
  spotItems.value.push({ name: '', result: 'OK' })
}

function removeSpotItem(index: number): void {
  spotItems.value.splice(index, 1)
}

function syncSpotResult(): void {
  if (spotItems.value.some((item) => item.result === 'NG')) spotForm.result = 'NG'
  else if (spotForm.result === 'NG' && !spotForm.abnormalDesc) spotForm.result = 'OK'
}

async function submitSpot(): Promise<void> {
  spotError.value = ''
  if (!spotDeviceId.value) {
    spotError.value = '请选择点检设备'
    return
  }
  if (spotForm.result === 'NG' && !spotForm.abnormalDesc.trim()) {
    spotError.value = '判定为异常时必须填写异常描述'
    return
  }
  spotSaving.value = true
  try {
    await deviceApi.spotCheck(Number(spotDeviceId.value), {
      result: spotForm.result,
      checkDate: spotForm.checkDate,
      shift: spotForm.shift,
      items: spotItems.value.filter((item) => item.name.trim()),
      abnormalDesc: spotForm.abnormalDesc || null,
      reported: spotForm.reported,
      checkerName: spotForm.checkerName || null,
    })
    store.notify(spotForm.result === 'NG' ? '点检已提交，设备状态转为「维修中」' : '点检已提交', 'success')
    spotOpen.value = false
    checkDeviceId.value = Number(spotDeviceId.value)
    reloadAll()
  } catch (error) {
    spotError.value = errorMessage(error)
  } finally {
    spotSaving.value = false
  }
}

function onCheckDeviceChange(): void {
  checks.reload()
}

onMounted(() => {
  reloadAll()
})

// 台账加载完成后自动选中首台设备，避免点检页显示“请先选择设备”
watch(devices, (rows) => {
  if (checkDeviceId.value || !rows.length) return
  const first = rows[0]
  if (first) checkDeviceId.value = first.id
})
</script>

<template>
  <CfgLayout
    page-id="EQ-02"
    :loading="dueInfo.loading.value && !dueInfo.data.value.plans.length"
    :error="dueInfo.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="待执行计划" :value="pendingPlans.length" tone="warn" />
      <QcKpi label="已逾期" :value="dueInfo.data.value.overdue" :tone="dueInfo.data.value.overdue ? 'danger' : 'default'" />
      <QcKpi label="7 天内到期设备" :value="dueInfo.data.value.dueSoon" />
      <QcKpi label="已完成计划" :value="donePlans" />
      <span class="cfg-muted">保养完成后自动顺延下次保养日期；点检异常会把设备置为维修中。</span>
    </template>
    <template #head-actions>
      <select v-model.number="days" class="cfg-select" style="width: 120px" @change="dueInfo.reload()">
        <option :value="7">未来 7 天</option>
        <option :value="30">未来 30 天</option>
        <option :value="90">未来 90 天</option>
      </select>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openSpot()">现场点检</CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__body">
        <AppTabs v-model="tab" :items="tabs" aria-label="保养与点检" />
      </div>
    </div>

    <!-- 保养计划 -->
    <div v-if="tab === 'plans'" class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          待执行保养
          <span class="cfg-muted">{{ pendingPlans.length }} 条</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="planRows()"
            :columns="planColumns"
            row-key="id"
            :loading="dueInfo.loading.value"
            testid="eq-02-plan-table"
            :empty="{ type: 'default', title: '暂无待执行保养', description: '调整时间范围，或在「基础数据 - 设备」里设置保养周期' }"
          >
            <template #cell-deviceName="{ row }">              <div class="cfg-stack" style="gap: 2px">
                <span>{{ row.deviceName ?? '—' }}</span>
                <span class="cfg-muted cfg-mono">{{ row.deviceCode ?? '' }}</span>
              </div>
            </template>
            <template #cell-planDate="{ row }">
              <div class="cfg-stack" style="gap: 2px">
                <span class="cfg-mono">{{ formatDate(row.planDate) }}</span>
                <span v-if="row.status === 'OVERDUE'" class="cfg-danger">已逾期</span>
              </div>
            </template>
            <template #cell-kind="{ row }">
              <span class="cfg-muted">{{ row.kindLabel ?? MAINTENANCE_KIND[String(row.kind)] ?? '保养' }}</span>
            </template>
            <template #cell-cycleDays="{ value }">
              <span class="cfg-mono">{{ value ?? '—' }}</span>
            </template>
            <template #cell-executorName="{ row }">
              <span :class="row.executorName || row.ownerName ? '' : 'cfg-muted'">
                {{ row.executorName ?? row.ownerName ?? '未指定' }}
              </span>
            </template>
            <template #cell-status="{ value }">
              <QcStatusTag :code="String(value)" :dict="PLAN_STATUS" :tones="PLAN_STATUS_TONE" dot />
            </template>
            <template #cell-content="{ value }">
              <span class="cfg-muted">{{ value ?? '常规保养' }}</span>
            </template>
            <template #cell-ops="{ row }">
              <div class="cfg-ops">
                <CfgAction tone="brand" icon="check" @click.stop="openMaintain(row as unknown as DeviceMaintenancePlan)">
                  执行保养
                </CfgAction>
                <CfgAction tone="neutral" icon="check" @click.stop="openSpot(Number(row.deviceId))">点检</CfgAction>
              </div>
            </template>
          </AppTable>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          需保养设备
          <span class="cfg-muted">{{ dueInfo.data.value.devices.length }} 台</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!dueInfo.data.value.devices.length" class="cfg-muted">
            近 {{ days }} 天内没有设备进入保养周期。
          </div>
          <div v-for="device in dueInfo.data.value.devices" :key="device.id" class="cfg-row">
            <span>
              <span class="cfg-mono">{{ device.code }}</span>
              <span class="cfg-muted"> · {{ device.name }}</span>
            </span>
            <span class="cfg-inline" style="gap: var(--sp-2)">
              <span class="cfg-muted">下次 {{ formatDate(device.nextMaintenanceDate) }}</span>
              <AppTag :tone="device.maintenanceDue ? 'delay' : 'warning'" size="sm">
                {{ device.maintenanceDue ? '已到期' : `${device.daysToMaintenance ?? '—'} 天后` }}
              </AppTag>
              <CfgButton variant="ghost" size="sm" icon="clipboard" @click="openSpot(device.id)">点检</CfgButton>
            </span>
          </div>
        </div>
      </div>
    </div>

    <!-- 点检记录 -->
    <div v-else class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          点检记录
          <span class="cfg-inline" style="gap: var(--sp-2)">
            <select v-model.number="checkDeviceId" class="cfg-select" style="width: 220px" @change="onCheckDeviceChange">
              <option value="">请选择设备</option>
              <option v-for="device in devices" :key="device.id" :value="device.id">
                {{ device.code }} · {{ device.name }}
              </option>
            </select>
            <CfgButton variant="ghost" icon="refresh" size="sm" @click="checks.reload()">刷新</CfgButton>
            <CfgButton variant="primary" icon="plus" size="sm" @click="openSpot()">新建点检</CfgButton>
          </span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="checkRows()"
            :columns="checkColumns"
            row-key="id"
            :loading="checks.loading.value"
            testid="eq-02-check-table"
            :empty="{
              type: 'default',
              title: checkDeviceId ? '该设备暂无点检记录' : '请先选择设备',
              description: '点检记录由现场点检生成，异常会自动置设备为维修中',
            }"
          >
            <template #cell-checkDate="{ value }">
              <span class="cfg-mono">{{ formatDate(value) }}</span>
            </template>
            <template #cell-shift="{ value }">
              <span class="cfg-muted">{{ CHECK_SHIFT[String(value)] ?? '—' }}</span>
            </template>
            <template #cell-result="{ value }">
              <QcStatusTag :code="String(value)" :dict="CHECK_RESULT" :tones="CHECK_RESULT_TONE" dot />
            </template>
            <template #cell-items="{ row }">
              <span class="cfg-muted">{{ checkItemsText(row) }}</span>
            </template>
            <template #cell-abnormalDesc="{ value }">
              <span :class="value ? 'cfg-danger' : 'cfg-muted'">{{ value ?? '—' }}</span>
            </template>
            <template #cell-checkerName="{ value }">
              <span :class="value ? '' : 'cfg-muted'">{{ value ?? '—' }}</span>
            </template>
          </AppTable>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">保养流程</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>1. 到期提醒</span><span class="cfg-muted">按周期自动生成计划</span></div>
          <div class="cfg-row"><span>2. 执行保养</span><span class="cfg-muted">登记工时、费用与内容</span></div>
          <div class="cfg-row"><span>3. 顺延周期</span><span class="cfg-muted">下次保养日期自动更新</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">相关页面</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>设备台账</span><RouterLink class="cfg-link" to="/qc/EQ-01">EQ-01</RouterLink></div>
          <div class="cfg-row"><span>设备稼动率</span><RouterLink class="cfg-link" to="/rs/RS-06">设备报表</RouterLink></div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 执行保养 -->
  <AppModal
    :open="maintainOpen"
    title="执行保养"
    :width="560"
    :loading="maintainSaving"
    confirm-text="确认完成保养"
    @close="maintainOpen = false"
    @confirm="submitMaintain"
  >
    <div class="cfg-stack">
      <div v-if="maintainError" class="cfg-alert">
        <span class="cfg-alert__text">{{ maintainError }}</span>
      </div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">设备</span>
        <span class="cfg-kv__value">
          {{ maintainTarget?.deviceName }}（{{ maintainTarget?.deviceCode }}）
        </span>
      </div>
      <div class="qc-grid">
        <CfgField label="保养日期" required>
          <input v-model="maintainForm.planDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="保养类型">
          <select v-model="maintainForm.kind" class="cfg-select">
            <option v-for="item in KIND_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="执行人">
          <input v-model="maintainForm.executorName" class="cfg-input" placeholder="默认为当前登录人" />
        </CfgField>
        <CfgField label="费用(元)">
          <input v-model="maintainForm.cost" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="顺延周期(天)" hint="下次保养 = 保养日期 + 周期">
          <input v-model="maintainForm.cycleDays" class="cfg-input" type="number" min="1" step="1" />
        </CfgField>
      </div>
      <label class="cfg-check">
        <input v-model="maintainForm.done" type="checkbox" />
        <span>保养已完成（勾选后计划结案）</span>
      </label>
      <CfgField label="保养内容">
        <textarea v-model="maintainForm.items" class="cfg-input" rows="3" placeholder="润滑、紧固、精度校验…" />
      </CfgField>
      <CfgField label="备注">
        <textarea v-model="maintainForm.note" class="cfg-input" rows="2" placeholder="更换配件、异常处理（选填）" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 现场点检 -->
  <AppModal
    :open="spotOpen"
    title="现场点检"
    :width="720"
    :loading="spotSaving"
    confirm-text="提交点检"
    @close="spotOpen = false"
    @confirm="submitSpot"
  >
    <div class="cfg-stack">
      <div v-if="spotError" class="cfg-alert">
        <span class="cfg-alert__text">{{ spotError }}</span>
      </div>
      <div class="qc-grid">
        <CfgField label="设备" required>
          <select v-model.number="spotDeviceId" class="cfg-select">
            <option value="">请选择设备</option>
            <option v-for="device in devices" :key="device.id" :value="device.id">
              {{ device.code }} · {{ device.name }}
            </option>
          </select>
        </CfgField>
        <CfgField label="点检日期">
          <input v-model="spotForm.checkDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="班次">
          <select v-model="spotForm.shift" class="cfg-select">
            <option v-for="item in SHIFT_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="点检结论" required hint="任一项异常自动判为异常">
          <select v-model="spotForm.result" class="cfg-select">
            <option v-for="item in RESULT_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
      </div>

      <div class="qc-section-title">
        点检项目
        <span style="margin-left: auto">
          <CfgButton variant="ghost" icon="plus" size="sm" @click="addSpotItem">添加项目</CfgButton>
        </span>
      </div>
      <table class="qc-subtable">
        <thead>
          <tr>
            <th style="width: 36px">#</th>
            <th>项目</th>
            <th style="width: 96px">结果</th>
            <th style="width: 48px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, index) in spotItems" :key="index">
            <td>{{ index + 1 }}</td>
            <td><input v-model="item.name" class="cfg-input" placeholder="点检项名称" /></td>
            <td>
              <select v-model="item.result" class="cfg-select" @change="syncSpotResult">
                <option value="OK">正常</option>
                <option value="NG">异常</option>
              </select>
            </td>
            <td><CfgAction tone="danger" icon="trash" @click="removeSpotItem(index)">删除</CfgAction></td>
          </tr>
        </tbody>
      </table>

      <CfgField v-if="spotForm.result === 'NG'" label="异常描述" required>
        <textarea v-model="spotForm.abnormalDesc" class="cfg-input" rows="2" placeholder="如：液压压力不足 0.4MPa" />
      </CfgField>
      <CfgField label="点检人">
        <input v-model="spotForm.checkerName" class="cfg-input" placeholder="默认为当前登录人" />
      </CfgField>
      <label class="cfg-check">
        <input v-model="spotForm.reported" type="checkbox" />
        <span>已报修（异常设备将置为维修中）</span>
      </label>
    </div>
  </AppModal>
</template>
