<script setup lang="ts">
/**
 * 质量检测（原 `qualityInspection`，去掉供应链相关的假接口）。
 *
 * 只消费真实接口：
 *  - `GET /api/quality/overview`  整线质量概览（覆盖率 / 可分析点位 / 快照数）
 *  - `GET /api/ts/devices`        设备清单
 *  - `GET /api/ts/devices/{id}/points`  点位清单（数据质量 / 可统计 / 规范限）
 *
 * 关键点：全库 78 个点位的 LSL/USL/Target 都是 null，所以“规范限”列必须
 * 显示「未配置」，Cpk 一类的数值一律用 `formatCapability` 渲染成 `—`。
 */
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import DataTable, { type DataTableColumn } from '@/components/DataTable.vue'
import {
  getDevicePoints,
  getDevices,
  getQualityOverview,
  isAnalyzablePoint,
  pointGuardReason,
  type QualityOverview,
  type TsDevice,
  type TsPoint,
} from '@/api/diecast'
import { DIECAST_DEVICES, formatCapability } from '@/config/diecast'

const { t } = useI18n()

interface PointRow extends TsPoint {
  deviceName: string
  /** 唯一行键：同一 paramCode 可能出现在多台设备上。 */
  rowKey: string
}

const loading = ref(false)
const deviceFilter = ref('')
const devices = ref<TsDevice[]>([])
const overview = ref<QualityOverview | null>(null)
const pointMap = ref<Record<string, TsPoint[]>>({})
const keyword = ref('')

const allRows = computed<PointRow[]>(() => {
  const list: PointRow[] = []
  for (const meta of DIECAST_DEVICES) {
    if (deviceFilter.value && meta.deviceId !== deviceFilter.value) continue
    const device = devices.value.find((item) => item.deviceId === meta.deviceId)
    const points = pointMap.value[meta.deviceId] || []
    for (const point of points) {
      list.push({ ...point, deviceName: device?.deviceName || meta.name, rowKey: `${meta.deviceId}|${point.paramCode}` })
    }
  }
  return list
})

const rows = computed<PointRow[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return allRows.value
  return allRows.value.filter((row) => (
    `${row.deviceId} ${row.deviceName} ${row.paramCode} ${row.propertyName} ${row.category}`
      .toLowerCase()
      .includes(kw)
  ))
})

const kpis = computed(() => [
  { label: '设备数', value: String(overview.value?.device_count ?? devices.value.length ?? '—') },
  { label: '点位数', value: String(overview.value?.point_count ?? allRows.value.length) },
  { label: '可分析点位', value: String(overview.value?.analyzable_point_count ?? '—') },
  {
    label: '规范限覆盖率',
    value: overview.value ? `${(overview.value.spec_coverage * 100).toFixed(2)}%` : '—',
  },
  { label: '能力快照', value: String(overview.value?.capability_snapshot_count ?? '—') },
])

const hasSpec = (row: PointRow) => (
  row.lsl !== null && row.lsl !== undefined
) || (
  row.usl !== null && row.usl !== undefined
)

const columns = computed<DataTableColumn[]>(() => [
  { prop: 'deviceName', label: '设备', width: 14 },
  { prop: 'paramCode', label: '点位编码', minWidth: 16 },
  { prop: 'propertyName', label: '点位名称', minWidth: 14, render: (_c, row) => row.propertyName || '—' },
  { prop: 'unit', label: '单位', width: 8, render: (_c, row) => row.unit || '—' },
  { prop: 'lsl', label: 'LSL', width: 9, render: (_c, row) => formatCapability(row.lsl) },
  { prop: 'usl', label: 'USL', width: 9, render: (_c, row) => formatCapability(row.usl) },
  { label: '规范限', width: 10, slot: 'spec' },
  { label: '可统计', width: 9, slot: 'usable' },
  { prop: 'dataQuality', label: '数据质量', width: 12, render: (_c, row) => row.dataQuality || '—' },
  { prop: 'meaning', label: '含义', minWidth: 18, showTooltip: true, render: (_c, row) => row.meaning || '—' },
])

const load = async () => {
  loading.value = true
  const errors: string[] = []

  const [deviceRes, overviewRes] = await Promise.allSettled([getDevices(), getQualityOverview()])
  if (deviceRes.status === 'fulfilled') devices.value = deviceRes.value.devices || []
  else errors.push('/api/ts/devices')

  if (overviewRes.status === 'fulfilled') overview.value = overviewRes.value
  else errors.push('/api/quality/overview')

  const pointResults = await Promise.allSettled(
    DIECAST_DEVICES.map(async (meta) => [meta.deviceId, await getDevicePoints(meta.deviceId)] as const),
  )
  const map: Record<string, TsPoint[]> = {}
  for (const result of pointResults) {
    if (result.status === 'fulfilled') map[result.value[0]] = result.value[1].points
    else errors.push(`/api/ts/devices/${'?'}/points`)
  }
  pointMap.value = map

  loading.value = false
  if (errors.length) ElMessage.warning(`部分接口调用失败：${[...new Set(errors)].join('、')}`)
}

const refresh = async () => {
  pointMap.value = {}
  await load()
}

onMounted(load)
</script>

<template>
  <main class="page-container">
    <div class="kpi-bar">
      <div v-for="item in kpis" :key="item.label" class="kpi-item">
        <span class="kpi-label">{{ item.label }}</span>
        <span class="kpi-value">{{ item.value }}</span>
      </div>
      <el-button class="kpi-refresh" :icon="Refresh" link @click="refresh">刷新</el-button>
    </div>

    <section class="toolbar">
      <el-select v-model="deviceFilter" class="filter-item" clearable placeholder="全部设备">
        <el-option
          v-for="item in DIECAST_DEVICES"
          :key="item.deviceId"
          :label="`${item.name}（${item.deviceId}）`"
          :value="item.deviceId"
        />
      </el-select>
      <el-input v-model="keyword" class="filter-item" clearable placeholder="点位/名称关键字" />
      <span class="count-hint">共 {{ rows.length }} 个点位</span>
    </section>

    <DataTable
      :loading="loading"
      :data="rows"
      :columns="columns"
      show-index
      row-key="rowKey"
    >
      <template #spec="{ row }">
        <el-tag :type="hasSpec(row) ? 'success' : 'warning'" size="small">
          {{ hasSpec(row) ? '已配置' : '未配置' }}
        </el-tag>
      </template>
      <template #usable="{ row }">
        <el-tooltip
          :disabled="isAnalyzablePoint(row)"
          :content="pointGuardReason(row) || '该点位不适合做统计分析'"
          placement="top"
        >
          <el-tag :type="isAnalyzablePoint(row) ? 'success' : 'info'" size="small">
            {{ isAnalyzablePoint(row) ? '可统计' : '不可统计' }}
          </el-tag>
        </el-tooltip>
      </template>
    </DataTable>

    <p class="hint">
      规范限列大部分为「未配置」是数据现状（78 个点位里只有 20 个有规范限，且都是
      试运行限）：控制图不依赖规范限，Cp/Cpk 需要先配置规范限。可用
      「过程能力 → 一键生成试运行规范限」先得到一组冻结在历史基准上的参考限。
    </p>
  </main>
</template>

<style scoped lang="scss">
.kpi-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spac-base);
  padding: var(--spac-sm) var(--spac-base);
  margin-bottom: var(--spac-sm);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-md);
}

.kpi-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 96px;
}

.kpi-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.kpi-value {
  font-size: var(--text-lg);
  font-weight: 600;
  color: var(--text-color);
}

.kpi-refresh {
  margin-left: auto;
}

.filter-item {
  width: 220px;
}

.count-hint {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.hint {
  margin: var(--spac-sm) 0 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}
</style>
