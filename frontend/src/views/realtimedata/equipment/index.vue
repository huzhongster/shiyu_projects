<script setup lang="ts">
/**
 * 设备台账。
 *
 * 数据源只有 `GET /api/ts/devices`（设备目录 / 点位 / 非空读数）。
 * 原页面的「保养 / 维修计划」「OEE 三率」两个页签依赖
 * `/api/production/maintenance`、`/api/seat/devices/{id}/stats|stock`，
 * 后端均不存在，已删除。
 */
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import {
  getDevicePoints,
  getDevices,
  isAnalyzablePoint,
  pointGuardReason,
  unitText,
  type TsDevice,
  type TsPoint,
} from '@/api/diecast'
import { formatCapability } from '@/config/diecast'
import PointCapabilityDrawer from './PointCapabilityDrawer.vue'

const { t } = useI18n()

const rows = ref<TsDevice[]>([])
const loading = ref(false)
const keyword = ref('')

// 点位抽屉
const drawerVisible = ref(false)
const currentDevice = ref<TsDevice | null>(null)
const points = ref<TsPoint[]>([])
const pointsLoading = ref(false)
const pointSummary = ref<Record<string, any>>({})
const specPointCount = computed(() => (
  (points.value as any[]).filter((item) => item.limit_class && item.limit_class !== 'none').length
))

// 点位能力详情抽屉（二级抽屉）
const pointDrawerVisible = ref(false)
const currentPoint = ref<TsPoint | null>(null)

const filteredRows = computed(() => {
  const key = keyword.value.trim().toLowerCase()
  if (!key) return rows.value
  return rows.value.filter((row) => (
    (row.deviceId || '').toLowerCase().includes(key)
    || (row.deviceName || '').toLowerCase().includes(key)
    || (row.deviceKindName || '').toLowerCase().includes(key)
  ))
})

const loadDevices = async () => {
  loading.value = true
  try {
    const body = await getDevices()
    rows.value = body.devices || []
  }
  catch (error: any) {
    console.error('[equipment] 设备清单加载失败', error)
    ElMessage.error(error?.msg || t('error.load_failed'))
    rows.value = []
  }
  finally {
    loading.value = false
  }
}

const openPoints = async (row: TsDevice) => {
  currentDevice.value = row
  drawerVisible.value = true
  pointsLoading.value = true
  points.value = []
  pointSummary.value = {}
  try {
    const body = await getDevicePoints(row.deviceId)
    points.value = body.points
    pointSummary.value = (body as any).summary || {}
  }
  catch (error: any) {
    ElMessage.error(error?.msg || t('error.load_failed'))
  }
  finally {
    pointsLoading.value = false
  }
}

/** 点开单个点位 → 二级抽屉看这个点位的 Cp/Cpk/Cmk 与分布。 */
const openPointDetail = (point: TsPoint) => {
  currentPoint.value = point
  pointDrawerVisible.value = true
}

/**
 * 规范限性质标签。
 *
 * 不能用「lsl/usl 是否为 null」判断 —— 一刀切成「已配置」会把**试运行限**
 * 也算成可用规格限，而试运行限是不能拿来判合格的。
 */
const limitTag = (point: TsPoint) => {
  const lc = point.limit_class
  if (lc === 'engineering') return { type: 'danger', text: '工程限' }
  if (lc === 'provisional') return { type: 'warning', text: '试运行限' }
  return { type: 'info', text: '未配置' }
}

onMounted(loadDevices)
</script>

<template>
  <section class="equipment-page">
    <div class="toolbar">
      <el-input
        v-model="keyword"
        class="search"
        clearable
        placeholder="按设备号 / 名称 / 类型搜索"
      />
      <el-button :loading="loading" @click="loadDevices">刷新</el-button>
    </div>

    <el-table
      v-loading="loading"
      :data="filteredRows"
      row-key="deviceId"
      height="100%"
      border
      stripe
      @row-click="openPoints"
    >
      <el-table-column type="index" label="#" width="56" />
      <el-table-column prop="deviceId" label="设备编号" min-width="150" />
      <el-table-column prop="deviceName" label="设备名称" min-width="150" />
      <el-table-column prop="deviceKindName" label="设备类型" min-width="110" />
      <el-table-column prop="workstationCode" label="工位号" min-width="100" />
      <el-table-column prop="pointCount" label="点位数" width="90" align="right" />
      <el-table-column prop="rowCount" label="非空读数" width="120" align="right">
        <template #default="{ row }">
          {{ Number(row.rowCount || 0).toLocaleString() }}
        </template>
      </el-table-column>
      <el-table-column label="操作" width="110" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click.stop="openPoints(row)">点位</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-drawer
      v-model="drawerVisible"
      :title="`${currentDevice?.deviceName || ''} · 点位清单`"
      size="60%"
    >
      <div class="points-summary">
        <span>点位 {{ pointSummary.point_count ?? points.length }}</span>
        <span>可统计 {{ pointSummary.analyzable_point_count ?? '—' }}</span>
        <span>已配规范限 {{ specPointCount }}</span>
        <span class="points-summary__tip">点击任一行查看该点位的 Cp / Cpk / Cmk 与分布</span>
      </div>
      <el-table
        v-loading="pointsLoading"
        :data="points"
        size="small"
        border
        height="100%"
        row-key="paramCode"
        class="points-table"
        @row-click="openPointDetail"
      >
        <el-table-column prop="paramCode" label="点位编码" min-width="150" />
        <el-table-column prop="propertyName" label="名称" min-width="140" />
        <el-table-column label="单位" width="80">
          <template #default="{ row }">{{ unitText(row.unit) || '—' }}</template>
        </el-table-column>
        <el-table-column label="LSL" width="90" align="right">
          <template #default="{ row }">{{ formatCapability(row.lsl) }}</template>
        </el-table-column>
        <el-table-column label="USL" width="90" align="right">
          <template #default="{ row }">{{ formatCapability(row.usl) }}</template>
        </el-table-column>
        <el-table-column label="Target" width="90" align="right">
          <template #default="{ row }">{{ formatCapability(row.target) }}</template>
        </el-table-column>
        <el-table-column label="规范限" width="110">
          <template #default="{ row }">
            <el-tooltip
              :disabled="limitTag(row).type !== 'warning'"
              content="试运行限由历史基准反推并冻结，仅供观察漂移，不可用于合格判定"
              placement="top"
            >
              <el-tag :type="limitTag(row).type" size="small">
                {{ limitTag(row).text }}
              </el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column label="可统计" width="96">
          <template #default="{ row }">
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
        </el-table-column>
        <el-table-column label="操作" width="80" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="openPointDetail(row)">
              详情
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>

    <PointCapabilityDrawer
      v-model="pointDrawerVisible"
      :device="currentDevice"
      :point="currentPoint"
    />
  </section>
</template>

<style scoped lang="scss">
.equipment-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
  padding: var(--spac-base);
  box-sizing: border-box;

  .toolbar {
    display: flex;
    gap: var(--spac-sm);

    .search {
      width: 280px;
    }
  }

  .points-summary {
    display: flex;
    gap: 16px;
    align-items: center;
    font-size: 12px;
    color: #606266;
    margin-bottom: 8px;

    &__tip {
      margin-left: auto;
      color: #909399;
    }
  }

  // 行可点 → 给个手型光标，否则用户不知道能点
  :deep(.points-table .el-table__row) {
    cursor: pointer;
  }
}
</style>
