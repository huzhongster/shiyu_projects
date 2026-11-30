<script setup lang="ts">
/**
 * 产线总览（压铸车间）。
 *
 * 相对原 `seatLine2/assemblyLine2.vue` 的关键变化：
 *  1. **删除所有设备连接线**：不再渲染 `<svg>` / `<path>` / `<line>`，
 *     4 台设备以 2×2 卡片网格并列展示；
 *  2. 设备不再按数组下标定位（原来 `layoutSlots.slots[i]`，设备顺序一变就错位），
 *     改为固定 4 台设备的显式顺序（`config/diecast.ts`）；
 *  3. KPI 全部来自真实接口：
 *     `GET /api/ts/devices`（设备数 / 点位数 / 行数）
 *     `GET /api/quality/overview`（可分析点位数 / 规范限覆盖率 / 能力快照数）
 *  4. 接口失败时显示真实错误，不回落假数据（原 `fallbackDeviceNodes` 是反模式）。
 */
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import {
  getDevices,
  getQualityOverview,
  type QualityOverview,
  type TsDevice,
} from '@/api/diecast'
import {
  DIECAST_DEVICES,
  formatCapability,
  getCapabilityColor,
  type DiecastDeviceMeta,
} from '@/config/diecast'

const { t } = useI18n()

const loading = ref(false)
const errorText = ref('')
const devices = ref<TsDevice[]>([])
const overview = ref<QualityOverview | null>(null)

/** 每台设备的展示行：静态元数据 + 接口数据，缺失时明确显示 `—`。 */
interface DeviceRow extends DiecastDeviceMeta {
  pointCount: number | null
  rowCount: number | null
  analyzablePointCount: number | null
  specConfigured: number | null
  specCoverage: number | null
}

const deviceRows = computed<DeviceRow[]>(() => DIECAST_DEVICES.map((meta) => {
  const device = devices.value.find((item) => item.deviceId === meta.deviceId)
  const quality = overview.value?.devices?.find((item) => item.device_id === meta.deviceId)

  return {
    ...meta,
    name: device?.deviceName || meta.name,
    kindName: device?.deviceKindName || meta.kindName,
    pointCount: device?.pointCount ?? quality?.point_count ?? null,
    rowCount: device?.rowCount ?? null,
    analyzablePointCount: quality?.analyzable_point_count ?? null,
    specConfigured: quality?.spec_configured ?? null,
    specCoverage: quality?.spec_coverage ?? null,
  }
}))

/** 顶部 KPI：优先用 `/api/ts/devices` 的 summary，缺失时按设备求和。 */
const kpis = computed(() => {
  const sum = (pick: (row: DeviceRow) => number | null) =>
    deviceRows.value.reduce((acc, row) => acc + (pick(row) || 0), 0)

  return [
    { key: 'devices', label: '设备数', value: deviceRows.value.length || null, unit: '台' },
    { key: 'points', label: '采集点位', value: sum((row) => row.pointCount), unit: '个' },
    { key: 'rows', label: '非空读数', value: sum((row) => row.rowCount), unit: '条' },
    {
      key: 'analyzable',
      label: '可分析点位',
      value: overview.value?.analyzable_point_count ?? sum((row) => row.analyzablePointCount),
      unit: '个',
    },
    {
      key: 'spec',
      label: '规范限覆盖率',
      value: overview.value ? Number((overview.value.spec_coverage * 100).toFixed(2)) : null,
      unit: '%',
    },
    {
      key: 'snapshot',
      label: '能力快照',
      value: overview.value?.capability_snapshot_count ?? null,
      unit: '条',
    },
  ]
})

const formatNumber = (value: number | null | undefined) => (
  value === null || value === undefined ? '—' : value.toLocaleString()
)

const formatPercent = (value: number | null | undefined) => (
  value === null || value === undefined ? '—' : `${(value * 100).toFixed(2)}%`
)

const loadAll = async () => {
  loading.value = true
  errorText.value = ''
  const errors: string[] = []

  const [deviceResult, qualityResult] = await Promise.allSettled([
    getDevices(),
    getQualityOverview(),
  ])

  if (deviceResult.status === 'fulfilled') {
    devices.value = deviceResult.value.devices || []
  }
  else {
    devices.value = []
    errors.push('设备清单接口 /api/ts/devices 调用失败')
    console.error('[deviceOverview] /api/ts/devices 失败', deviceResult.reason)
  }

  if (qualityResult.status === 'fulfilled') {
    overview.value = qualityResult.value
  }
  else {
    overview.value = null
    errors.push('质量概览接口 /api/quality/overview 调用失败')
    console.error('[deviceOverview] /api/quality/overview 失败', qualityResult.reason)
  }

  errorText.value = errors.join('；')
  if (errors.length) ElMessage.warning(errors.join('；'))
  loading.value = false
}

onMounted(loadAll)
</script>

<template>
  <section v-loading="loading" class="device-overview">
    <!-- KPI 条 -->
    <div class="kpi-bar">
      <div v-for="item in kpis" :key="item.key" class="kpi-item">
        <span class="kpi-label">{{ item.label }}</span>
        <span class="kpi-value">
          {{ formatNumber(item.value) }}<em v-if="item.value !== null">{{ item.unit }}</em>
        </span>
      </div>
      <el-button class="kpi-refresh" :icon="Refresh" link @click="loadAll">刷新</el-button>
    </div>

    <el-alert
      v-if="errorText"
      type="error"
      :title="errorText"
      :closable="false"
      show-icon
      class="overview-error"
    />

    <!-- 4 台设备卡片，无任何连线 -->
    <div class="device-grid">
      <article
        v-for="row in deviceRows"
        :key="row.deviceId"
        class="device-card"
        :style="{ '--accent': getCapabilityColor(null) }"
      >
        <header class="card-head">
          <span class="card-order">{{ row.order }}</span>
          <div class="card-title">
            <h3>{{ row.name }}</h3>
            <span class="card-kind">{{ row.kindName }}</span>
          </div>
          <el-tag size="small" type="info">{{ row.deviceId }}</el-tag>
        </header>

        <p class="card-note">{{ row.note }}</p>

        <dl class="card-metrics">
          <div>
            <dt>点位数</dt>
            <dd>{{ formatNumber(row.pointCount) }}</dd>
          </div>
          <div>
            <dt>非空读数</dt>
            <dd>{{ formatNumber(row.rowCount) }}</dd>
          </div>
          <div>
            <dt>可分析</dt>
            <dd>{{ formatNumber(row.analyzablePointCount) }}</dd>
          </div>
          <div>
            <dt>规范限覆盖</dt>
            <dd>{{ formatPercent(row.specCoverage) }}</dd>
          </div>
        </dl>

        <footer class="card-foot">
          <span class="foot-label">已配置规范限</span>
          <span class="foot-value">
            {{ formatNumber(row.specConfigured) }} / {{ formatNumber(row.pointCount) }}
          </span>
        </footer>
      </article>
    </div>

    <p class="overview-note">
      说明：规范限覆盖率与能力快照来自 <code>/api/quality/overview</code>；
      未配置规范限的点位 CPK 显示为 “{{ formatCapability(null) }}” 而不是 0。
      设备间不绘制工艺连线，仅按设备独立展示。
    </p>
  </section>
</template>

<style scoped lang="scss">
.device-overview {
  height: 100%;
  overflow: auto;
  padding: var(--spac-base);
  box-sizing: border-box;
}

.kpi-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spac-base);
  padding: var(--spac-sm) var(--spac-base);
  margin-bottom: var(--spac-base);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-md);
  background: var(--bg-page);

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

    em {
      margin-left: 2px;
      font-size: var(--text-xs);
      font-style: normal;
      font-weight: 400;
      color: var(--text-secondary);
    }
  }

  .kpi-refresh {
    margin-left: auto;
  }
}

.overview-error {
  margin-bottom: var(--spac-base);
}

.device-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: var(--spac-base);
}

.device-card {
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
  padding: var(--spac-base);
  border: 1px solid var(--border-color);
  border-top: 3px solid var(--accent);
  border-radius: var(--rounded-md);
  background: var(--bg-page);

  .card-head {
    display: flex;
    align-items: center;
    gap: var(--spac-xs);
  }

  .card-order {
    width: 22px;
    height: 22px;
    flex: none;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 50%;
    background: var(--primary-color);
    color: #fff;
    font-size: var(--text-xs);
  }

  .card-title {
    flex: 1;
    min-width: 0;

    h3 {
      margin: 0;
      font-size: var(--text-base);
      color: var(--text-color);
      overflow: hidden;
      white-space: nowrap;
      text-overflow: ellipsis;
    }

    .card-kind {
      font-size: var(--text-xs);
      color: var(--text-secondary);
    }
  }

  .card-note {
    margin: 0;
    font-size: var(--text-xs);
    line-height: 1.6;
    color: var(--text-secondary);
  }
}

.card-metrics {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: var(--spac-xs);
  margin: 0;

  div {
    padding: var(--spac-2xs) var(--spac-xs);
    border-radius: var(--rounded-sm);
    background: var(--bg-muted);
  }

  dt {
    font-size: var(--text-xs);
    color: var(--text-secondary);
  }

  dd {
    margin: 2px 0 0;
    font-size: var(--text-base);
    font-weight: 600;
    color: var(--text-color);
  }
}

.card-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: var(--text-xs);
  color: var(--text-secondary);

  .foot-value {
    font-weight: 600;
    color: var(--text-color);
  }
}

.overview-note {
  margin: var(--spac-base) 0 0;
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--text-secondary);
}
</style>
