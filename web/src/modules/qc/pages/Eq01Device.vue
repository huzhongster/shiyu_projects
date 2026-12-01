<script setup lang="ts">
/**
 * EQ-01 设备台账
 *
 * 数据源：`GET /devices/ledger`（返回 `items` 而非 `list`）、
 * `GET /devices/{id}/overview`、`GET /devices/{id}/utilization`。
 * 台账展示状态、保养周期/到期提示与稼动率；日报按「设备日报」模式录入，
 * 点检结果 NG 会把设备置为维修中。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { deviceApi, formatDate, formatQty } from '@/services/qualityApi'
import { CHECK_RESULT, CHECK_SHIFT, DEVICE_STATUS, DEVICE_STATUS_TONE, toOptions } from '@/services/qualityTypes'
import type { Device, DeviceOverview, DeviceUtilization } from '@/services/qualityTypes'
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

const store = useAppStore()

const STATUS_OPTIONS = toOptions(DEVICE_STATUS)
const RESULT_OPTIONS = toOptions(CHECK_RESULT)
const SHIFT_OPTIONS = toOptions(CHECK_SHIFT)

const filters = reactive({
  keyword: '',
  status: '',
})
const page = ref(1)
const pageSize = ref(20)

const ledger = useAsyncData(
  () =>
    deviceApi.ledger({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      warnDays: 7,
    }),
  { list: [] as Device[], items: [] as Device[], total: 0, page: 1, pageSize: 20, totalPages: 1 },
)

const dueInfo = useAsyncData(() => deviceApi.due(30), {
  devices: [] as Device[],
  plans: [],
  overdue: 0,
  dueSoon: 0,
})

const devices = computed(() => ledger.data.value.items ?? ledger.data.value.list ?? [])

const runningCount = computed(() => devices.value.filter((row) => row.status === 'RUNNING').length)
const repairCount = computed(() => devices.value.filter((row) => row.status === 'REPAIR').length)
const dueCount = computed(() => devices.value.filter((row) => row.maintenanceDue).length)

function reloadAll(): void {
  ledger.reload()
  dueInfo.reload()
}

const columns: TableColumn[] = [
  { key: 'code', title: '设备编号', minWidth: 130, type: 'text' },
  { key: 'name', title: '设备名称', minWidth: 150 },
  { key: 'type', title: '类型', width: 110 },
  { key: 'processName', title: '所在工序', width: 110 },
  { key: 'ownerName', title: '责任人', width: 96 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'maintenanceCycleDays', title: '保养周期', width: 96, align: 'right' },
  { key: 'nextMaintenanceDate', title: '下次保养', width: 150 },
  { key: 'utilizationInfo', title: '可用工时', width: 110 },
  { key: 'ops', title: '操作', width: 180, fixed: 'right' },
]

function rows(): Record<string, unknown>[] {
  return devices.value as unknown as Record<string, unknown>[]
}

/** 表格插槽的 row 为通用 Record，这里收敛成设备类型。 */
function asDevice(row: unknown): Device {
  return row as Device
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detailLoading = ref(false)
const current = ref<Device | null>(null)
const overview = ref<DeviceOverview | null>(null)
const utilization = ref<DeviceUtilization | null>(null)

async function openDetail(row: Device): Promise<void> {
  current.value = row
  detailOpen.value = true
  detailLoading.value = true
  overview.value = null
  utilization.value = null
  try {
    const [ov, ut] = await Promise.all([deviceApi.overview(row.id, 7), deviceApi.utilization(row.id, 7)])
    overview.value = ov
    utilization.value = ut
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    detailLoading.value = false
  }
}

const gaugePercent = computed(() => {
  const value = Number(utilization.value?.gauge.utilization ?? 0)
  return Math.max(0, Math.min(100, Math.round(value)))
})

const trend = computed(() => utilization.value?.days ?? overview.value?.trend ?? [])
const maxUtilization = computed(() =>
  Math.max(1, ...trend.value.map((day) => Number(day.utilization ?? 0))),
)

function barHeight(value: number): string {
  return `${Math.max(2, (Number(value ?? 0) / maxUtilization.value) * 100)}%`
}

function isToday(date: string): boolean {
  return String(date).slice(0, 10) === new Date().toISOString().slice(0, 10)
}

/* ------------------------------------------------------------------ 设备日报 */
const reportOpen = ref(false)
const reportSaving = ref(false)
const reportError = ref('')
const reportForm = reactive({
  reportDate: new Date().toISOString().slice(0, 10),
  runMinutes: 480 as number | string,
  downMinutes: 0 as number | string,
  availableMinutes: 480 as number | string,
  outputQty: 0 as number | string,
  downReason: '',
  reporterName: '',
  note: '',
})

function openReport(device: Device): void {
  current.value = device
  reportForm.reportDate = new Date().toISOString().slice(0, 10)
  reportForm.runMinutes = 480
  reportForm.downMinutes = 0
  reportForm.availableMinutes = Number(device.availableHours ?? 480)
  reportForm.outputQty = 0
  reportForm.downReason = ''
  reportForm.reporterName = ''
  reportForm.note = ''
  reportError.value = ''
  reportOpen.value = true
}

async function submitReport(): Promise<void> {
  if (!current.value) return
  reportError.value = ''
  if (Number(reportForm.runMinutes) < 0) {
    reportError.value = '运行时长不能为负'
    return
  }
  reportSaving.value = true
  try {
    await deviceApi.dailyReport(current.value.id, {
      reportDate: reportForm.reportDate,
      runMinutes: Number(reportForm.runMinutes || 0),
      downMinutes: Number(reportForm.downMinutes || 0),
      availableMinutes: Number(reportForm.availableMinutes || 0),
      outputQty: Number(reportForm.outputQty || 0),
      downReason: reportForm.downReason || null,
      reporterName: reportForm.reporterName || null,
      note: reportForm.note || null,
    })
    store.notify('设备日报已保存（同一天重复提交会覆盖）', 'success')
    reportOpen.value = false
    if (detailOpen.value && current.value) openDetail(current.value)
  } catch (error) {
    reportError.value = errorMessage(error)
  } finally {
    reportSaving.value = false
  }
}

/* ------------------------------------------------------------------ 点检 */
const checkOpen = ref(false)
const checkSaving = ref(false)
const checkError = ref('')
const checkItems = ref<Array<{ name: string; result: string }>>([
  { name: '油压/气压', result: 'OK' },
  { name: '温度', result: 'OK' },
  { name: '异响/振动', result: 'OK' },
])
const checkForm = reactive({
  result: 'OK',
  checkDate: new Date().toISOString().slice(0, 10),
  shift: 'DAY',
  abnormalDesc: '',
  reported: false,
  checkerName: '',
})

function openCheck(device: Device): void {
  current.value = device
  checkForm.result = 'OK'
  checkForm.checkDate = new Date().toISOString().slice(0, 10)
  checkForm.shift = 'DAY'
  checkForm.abnormalDesc = ''
  checkForm.reported = false
  checkForm.checkerName = ''
  checkItems.value = [
    { name: '油压/气压', result: 'OK' },
    { name: '温度', result: 'OK' },
    { name: '异响/振动', result: 'OK' },
  ]
  checkError.value = ''
  checkOpen.value = true
}

function addCheckItem(): void {
  checkItems.value.push({ name: '', result: 'OK' })
}

function removeCheckItem(index: number): void {
  checkItems.value.splice(index, 1)
}

/** 任一检验项为 NG 时自动把整单判定为 NG。 */
function syncCheckResult(): void {
  if (checkItems.value.some((item) => item.result === 'NG')) checkForm.result = 'NG'
  else if (checkForm.result === 'NG' && !checkForm.abnormalDesc) checkForm.result = 'OK'
}

async function submitCheck(): Promise<void> {
  if (!current.value) return
  checkError.value = ''
  if (checkForm.result === 'NG' && !checkForm.abnormalDesc.trim()) {
    checkError.value = '判定为异常时必须填写异常描述'
    return
  }
  checkSaving.value = true
  try {
    await deviceApi.spotCheck(current.value.id, {
      result: checkForm.result,
      checkDate: checkForm.checkDate,
      shift: checkForm.shift,
      items: checkItems.value.filter((item) => item.name.trim()),
      abnormalDesc: checkForm.abnormalDesc || null,
      reported: checkForm.reported,
      checkerName: checkForm.checkerName || null,
    })
    store.notify(
      checkForm.result === 'NG' ? '点检已提交，设备状态转为「维修中」' : '点检已提交',
      'success',
    )
    checkOpen.value = false
    reloadAll()
    if (detailOpen.value && current.value) openDetail(current.value)
  } catch (error) {
    checkError.value = errorMessage(error)
  } finally {
    checkSaving.value = false
  }
}

/* ------------------------------------------------------------------ 其他 */
function applyFilters(): void {
  page.value = 1
  ledger.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  applyFilters()
}

function maintenanceText(row: Device): string {
  if (row.maintenanceDue) return '已到期'
  if (row.daysToMaintenance === null || row.daysToMaintenance === undefined) return '—'
  return `${row.daysToMaintenance} 天后`
}

function exportCsv(): void {
  downloadCsv(
    `设备台账-${new Date().toISOString().slice(0, 10)}`,
    ['设备编号', '设备名称', '类型', '所在工序', '责任人', '状态', '保养周期(天)', '下次保养', '可用工时(分钟/天)'],
    ['code', 'name', 'type', 'processName', 'ownerName', 'status', 'maintenanceCycleDays', 'nextMaintenanceDate', 'availableHours'],
    rows(),
  )
}

onMounted(() => {
  reloadAll()
})
</script>

<template>
  <CfgLayout
    page-id="EQ-01"
    :loading="ledger.loading.value && !devices.length"
    :error="ledger.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="设备总数" :value="ledger.data.value.total" />
      <QcKpi label="运行中" :value="runningCount" tone="brand" />
      <QcKpi label="维修中" :value="repairCount" :tone="repairCount ? 'danger' : 'default'" />
      <QcKpi label="保养到期" :value="dueCount" :tone="dueCount ? 'warn' : 'default'" />
      <span class="cfg-muted">稼动率 = 运行时长 / 可用时长；保养到期设备会标红提示。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出台账</CfgButton>
      <RouterLink class="cfg-link" to="/qc/EQ-02">
        <CfgButton variant="secondary" icon="clipboard">保养与点检</CfgButton>
      </RouterLink>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="设备编号 / 名称">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="设备状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" block @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">保养提醒</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>30 天内到期</span>
            <span class="cfg-mono">{{ dueInfo.data.value.dueSoon }}</span>
          </div>
          <div class="cfg-row">
            <span>已逾期</span>
            <span class="cfg-mono" :class="dueInfo.data.value.overdue ? 'cfg-danger' : ''">
              {{ dueInfo.data.value.overdue }}
            </span>
          </div>
          <div class="cfg-row">
            <RouterLink class="cfg-link" to="/qc/EQ-02">去执行保养</RouterLink>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        设备台账
        <span class="cfg-muted">共 {{ ledger.data.value.total }} 台</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="ledger.loading.value"
          testid="eq-01-device-table"
          :empty="{ type: 'default', title: '暂无设备', description: '设备档案在「基础数据 - 设备」中维护' }"
        >
          <template #cell-code="{ value }">
            <span class="cfg-mono" style="font-weight: 600">{{ value }}</span>
          </template>
          <template #cell-type="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '—' }}</span>
          </template>
          <template #cell-processName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '—' }}</span>
          </template>
          <template #cell-ownerName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '未指定' }}</span>
          </template>
          <template #cell-status="{ value }">
            <QcStatusTag :code="String(value)" :dict="DEVICE_STATUS" :tones="DEVICE_STATUS_TONE" dot />
          </template>
          <template #cell-maintenanceCycleDays="{ value }">
            <span class="cfg-mono">{{ value ? `${value} 天` : '—' }}</span>
          </template>
          <template #cell-nextMaintenanceDate="{ row }">
            <div class="cfg-stack" style="gap: 2px">
              <span class="cfg-mono">{{ formatDate(row.nextMaintenanceDate) }}</span>
              <span v-if="row.maintenanceDue" class="cfg-danger">{{ maintenanceText(asDevice(row)) }}</span>
              <span v-else-if="row.maintenanceWarn" class="cfg-muted" style="color: var(--warn)">
                {{ maintenanceText(asDevice(row)) }}
              </span>
              <span v-else class="cfg-muted">{{ maintenanceText(asDevice(row)) }}</span>
            </div>
          </template>
          <template #cell-utilizationInfo="{ row }">
            <span class="cfg-mono">{{ formatQty(row.availableHours ?? 480) }} 分钟/天</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" icon="grid" @click.stop="openDetail(asDevice(row))">详情</CfgAction>
              <CfgAction tone="brand" icon="clipboard" @click.stop="openReport(asDevice(row))">日报</CfgAction>
              <CfgAction tone="neutral" icon="check" @click.stop="openCheck(asDevice(row))">点检</CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="display: flex; justify-content: flex-end; padding: var(--sp-2) 0 0">
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="ledger.data.value.total"
            @change="ledger.reload()"
          />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">状态说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>运行中</span><span class="cfg-muted">可参与排产与报工</span></div>
          <div class="cfg-row"><span>待机</span><span class="cfg-muted">可用但未排产</span></div>
          <div class="cfg-row"><span>维修中</span><span class="cfg-muted">点检异常自动置此状态</span></div>
          <div class="cfg-row"><span>停用</span><span class="cfg-muted">不参与排产</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">稼动率口径</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>按报工工时</span><span class="cfg-muted">由报工记录汇总</span></div>
          <div class="cfg-row"><span>按设备日报</span><span class="cfg-muted">人工录入运行/停机</span></div>
          <div class="cfg-row"><span>可用时长</span><span class="cfg-muted">默认 480 分钟/天（8 小时），可逐台设置</span></div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 设备详情 -->
  <AppDrawer
    :open="detailOpen"
    :title="current ? `${current.name} · ${current.code}` : '设备详情'"
    :width="640"
    :loading="detailLoading"
    show-footer
    confirm-text="关闭"
    @close="detailOpen = false"
    @confirm="detailOpen = false"
  >
    <div v-if="current" class="cfg-stack">
      <div class="qc-kpis">
        <QcKpi label="状态" :value="DEVICE_STATUS[current.status] ?? current.status" />
        <QcKpi label="可用工时" :value="formatQty(current.availableHours ?? 480)" unit="分钟/天" />
        <QcKpi
          label="距下次保养"
          :value="current.daysToMaintenance ?? '—'"
          unit="天"
          :tone="current.maintenanceDue ? 'danger' : current.maintenanceWarn ? 'warn' : 'default'"
        />
      </div>

      <div class="qc-section-title">近 7 天稼动率</div>
      <div class="cfg-inline" style="align-items: center; gap: var(--sp-6)">
        <div class="qc-gauge" :style="{ '--pct': gaugePercent }">
          <div class="qc-gauge__inner">
            <div class="qc-gauge__value">{{ gaugePercent }}%</div>
            <div class="qc-gauge__label">稼动率</div>
          </div>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <div class="qc-bars">
            <div
              v-for="day in trend"
              :key="day.date"
              class="qc-bars__col"
              :class="{ 'is-today': isToday(day.date) }"
            >
              <div
                class="qc-bars__bar"
                :class="{ 'qc-bars__bar--warn': Number(day.utilization) < 40 }"
                :style="{ height: barHeight(day.utilization) }"
                :title="`${day.date}：${day.utilization}%`"
              />
              <div class="qc-bars__label">{{ String(day.date).slice(5) }}</div>
            </div>
          </div>
          <div class="cfg-inline" style="gap: var(--sp-4)">
            <span class="cfg-muted">运行 {{ utilization?.gauge.runMinutes ?? 0 }} 分钟</span>
            <span class="cfg-muted">停机 {{ utilization?.gauge.downMinutes ?? 0 }} 分钟</span>
            <span class="cfg-muted">可用 {{ utilization?.gauge.capacityMinutes ?? 0 }} 分钟</span>
          </div>
        </div>
      </div>

      <div class="qc-section-title">保养记录</div>
      <div v-if="!overview?.recentPlans?.length" class="cfg-muted">暂无保养记录</div>
      <div v-for="plan in overview?.recentPlans ?? []" :key="plan.id" class="cfg-row">
        <span>
          <span class="cfg-mono">{{ formatDate(plan.planDate) }}</span>
          <span class="cfg-muted"> · {{ plan.kindLabel ?? plan.kind ?? '保养' }}</span>
        </span>
        <span class="cfg-muted">
          {{ plan.executorName ?? plan.ownerName ?? '—' }} ·
          {{ plan.statusLabel ?? plan.status }}
        </span>
      </div>

      <div class="qc-section-title">点检记录</div>
      <div v-if="!overview?.recentChecks?.length" class="cfg-muted">暂无点检记录</div>
      <div v-for="check in overview?.recentChecks ?? []" :key="check.id" class="cfg-row">
        <span>
          <span class="cfg-mono">{{ formatDate(check.checkDate) }}</span>
          <span class="cfg-muted"> · {{ CHECK_SHIFT[String(check.shift)] ?? '—' }}</span>
        </span>
        <AppTag :tone="check.result === 'NG' ? 'delay' : 'done'" size="sm">
          {{ CHECK_RESULT[check.result] ?? check.result }}
        </AppTag>
      </div>

      <div class="cfg-inline" style="gap: var(--sp-2)">
        <CfgButton variant="secondary" icon="clipboard" @click="openReport(current)">录入日报</CfgButton>
        <CfgButton variant="secondary" icon="check" @click="openCheck(current)">现场点检</CfgButton>
        <RouterLink class="cfg-link" to="/qc/EQ-02">去保养计划</RouterLink>
      </div>
    </div>
  </AppDrawer>

  <!-- 设备日报 -->
  <AppModal
    :open="reportOpen"
    title="设备日报"
    :width="560"
    :loading="reportSaving"
    confirm-text="保存日报"
    @close="reportOpen = false"
    @confirm="submitReport"
  >
    <div class="cfg-stack">
      <div v-if="reportError" class="cfg-alert">
        <span class="cfg-alert__text">{{ reportError }}</span>
      </div>
      <p class="cfg-muted" style="margin: 0">
        同一设备同一天只保留一条日报，重复提交会覆盖。稼动率 = 运行时长 / 可用时长。
      </p>
      <div class="qc-grid">
        <CfgField label="日期" required>
          <input v-model="reportForm.reportDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="可用时长(分钟)">
          <input v-model="reportForm.availableMinutes" class="cfg-input" type="number" min="0" step="10" />
        </CfgField>
        <CfgField label="运行时长(分钟)" required>
          <input v-model="reportForm.runMinutes" class="cfg-input" type="number" min="0" step="10" />
        </CfgField>
        <CfgField label="停机时长(分钟)">
          <input v-model="reportForm.downMinutes" class="cfg-input" type="number" min="0" step="10" />
        </CfgField>
        <CfgField label="产出数量">
          <input v-model="reportForm.outputQty" class="cfg-input" type="number" min="0" step="1" />
        </CfgField>
        <CfgField label="填报人">
          <input v-model="reportForm.reporterName" class="cfg-input" placeholder="默认为当前登录人" />
        </CfgField>
      </div>
      <CfgField label="停机原因">
        <input v-model="reportForm.downReason" class="cfg-input" placeholder="如：换模、缺料、故障" />
      </CfgField>
      <CfgField label="备注">
        <textarea v-model="reportForm.note" class="cfg-input" rows="2" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 现场点检 -->
  <AppModal
    :open="checkOpen"
    title="设备点检"
    :width="720"
    :loading="checkSaving"
    confirm-text="提交点检"
    @close="checkOpen = false"
    @confirm="submitCheck"
  >
    <div class="cfg-stack">
      <div v-if="checkError" class="cfg-alert">
        <span class="cfg-alert__text">{{ checkError }}</span>
      </div>
      <div class="qc-grid">
        <CfgField label="点检日期">
          <input v-model="checkForm.checkDate" class="cfg-input" type="date" />
        </CfgField>
        <CfgField label="班次">
          <select v-model="checkForm.shift" class="cfg-select">
            <option v-for="item in SHIFT_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="点检结论" required hint="任一项异常自动判为异常">
          <select v-model="checkForm.result" class="cfg-select">
            <option v-for="item in RESULT_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="点检人">
          <input v-model="checkForm.checkerName" class="cfg-input" placeholder="默认为当前登录人" />
        </CfgField>
      </div>

      <div class="qc-section-title">
        点检项目
        <span style="margin-left: auto">
          <CfgButton variant="ghost" icon="plus" size="sm" @click="addCheckItem">添加项目</CfgButton>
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
          <tr v-for="(item, index) in checkItems" :key="index">
            <td>{{ index + 1 }}</td>
            <td><input v-model="item.name" class="cfg-input" placeholder="点检项名称" /></td>
            <td>
              <select v-model="item.result" class="cfg-select" @change="syncCheckResult">
                <option value="OK">正常</option>
                <option value="NG">异常</option>
              </select>
            </td>
            <td><CfgAction tone="danger" icon="trash" @click="removeCheckItem(index)">删除</CfgAction></td>
          </tr>
        </tbody>
      </table>

      <CfgField v-if="checkForm.result === 'NG'" label="异常描述" required>
        <textarea v-model="checkForm.abnormalDesc" class="cfg-input" rows="2" placeholder="如：主轴异响，已停机" />
      </CfgField>
      <label class="cfg-check">
        <input v-model="checkForm.reported" type="checkbox" />
        <span>已报修（异常设备将置为维修中）</span>
      </label>
    </div>
  </AppModal>
</template>
