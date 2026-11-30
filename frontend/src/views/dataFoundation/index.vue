<template>
  <div class="data-foundation">
    <section v-if="!selected" class="df-hero">
      <div class="df-hero__text">
        <h2>数据底座</h2>
        <p>
          电池包装配线（<code>LINE-PACK-01</code>）· 数据来自 MES 库 <code>HSMES_FengMei_SH_MP</code>
          的 <code>Pack_*</code> 生产表。点击任意方块查看该点位在库里的原始曲线。
        </p>
        <p class="df-hero__note">
          非空读数合计 = 当前 {{ totalPoints }} 个点位各自的非空读数条数之和；同一物理行可能被多个点位各计一次。
          它现查对应的 <code>Pack_*</code> 表，不是建库时那份 CSV 剖面，因此不能当作物理行数。
        </p>
      </div>
      <div class="df-hero__stats">
        <div class="df-hero__stat">
          <span>设备</span>
          <b>{{ loading ? '—' : sections.length }}</b>
        </div>
        <div class="df-hero__stat">
          <span>点位</span>
          <b>{{ loading ? '—' : totalPoints }}</b>
        </div>
        <div class="df-hero__stat">
          <span>可统计</span>
          <b>{{ loading ? '—' : totalAnalyzable }}</b>
        </div>
        <div class="df-hero__stat">
          <span>读数合计</span>
          <b>{{ loading ? '—' : formatNumber(totalRows) }}</b>
        </div>
      </div>
    </section>

    <el-alert
      v-if="loadError"
      type="error"
      :title="`设备清单加载失败：${loadError}`"
      :closable="false"
      show-icon
    />

    <div class="df-body">
      <PointTrend
        v-if="selected"
        :section="selected.device"
        :point="selected.point"
        @back="closeTrend"
        @select="selectSibling"
      />
      <PointGrid
        v-else
        :sections="sections"
        :loading="loading"
        @select="openTrend"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { getDevicePoints, getDevices, isAnalyzablePoint, type TsPoint } from '@/api/diecast'
import type { DiecastDeviceMeta } from '@/config/diecast'
import PointGrid from './PointGrid.vue'
import PointTrend from './PointTrend.vue'
import { describeError, formatNumber, statsNumber, type DeviceSection, type PointSelection } from './shared'

/**
 * 数据底座：`/api/ts/devices/{id}/points` + `/api/ts/devices/{id}/samples` 的只读浏览页。
 *
 * 两级视图由页面内部状态切换（不新增路由、不写 store）：
 *   1. 网格：`/api/ts/devices` 返回的真实设备 + 各自点位；
 *   2. 趋势：单个点位的原始曲线 + 可拉动的时间窗。
 *
 * 请求只有三类，**没有新增后端 operation**（`tests/test_api_smoke.py` 的对账仍是 74 = 74）：
 *   - `getDevices()` 一次，设备清单完全由后端 `device_point_map.json` 决定；
 *   - `Promise.allSettled(getDevicePoints(..., { live: true }))`，进入页面时一次；
 *   - `getDeviceSamples(..., profile:'raw')`，切换窗口/点位时按需。
 *
 * `live: true` 是必需的：不带它时点位 `stats` 来自 `dict/point_dictionary.json`，
 * 那是**灌库当时那份 CSV 的剖面**（08-01 一天）。前端把 `stats.lastTsMs` 当作
 * 时间轴末端，于是库里明明有 08-01～08-10，页面却只能拉到 08-01。
 *
 * 单台设备失败只在它自己的分节里显示错误，不清空其它设备（`Promise.allSettled`）。
 */

const sections = ref<DeviceSection[]>([])
const loading = ref(true)
const loadError = ref('')
const selected = ref<PointSelection | null>(null)

const load = async () => {
  loading.value = true
  loadError.value = ''

  let metas: DiecastDeviceMeta[] = []
  try {
    const catalog = await getDevices()
    metas = (catalog.devices || []).map((device, index) => ({
      deviceId: device.deviceId,
      name: device.deviceName || device.deviceId,
      kind: device.deviceKind || '',
      kindName: device.deviceKindName || device.deviceKind || '工位',
      order: index + 1,
      note: `${device.pointCount ?? 0} 个采集点位`,
    }))
  } catch (error) {
    sections.value = []
    loadError.value = describeError(error)
    loading.value = false
    return
  }

  const results = await Promise.allSettled(
    metas.map((meta) => getDevicePoints(meta.deviceId, { live: true })),
  )
  sections.value = results.map((result, index) => {
    const meta = metas[index]
    const base: DeviceSection = {
      meta,
      deviceId: meta.deviceId,
      deviceName: meta.name,
      pointCount: 0,
      rowCount: 0,
      analyzable: 0,
      points: [],
      error: '',
    }
    if (result.status === 'rejected') {
      return { ...base, error: describeError(result.reason) }
    }
    const points = result.value.points || []
    const rowCount = points.reduce((sum, point) => sum + (statsNumber(point, 'count') || 0), 0)
    return {
      ...base,
      deviceName: points[0]?.deviceName || meta.name,
      points,
      pointCount: points.length,
      analyzable: points.filter((point) => isAnalyzablePoint(point)).length,
      rowCount,
    }
  })
  loading.value = false
}

onMounted(() => {
  void load()
})

const totalPoints = computed(() =>
  sections.value.reduce((sum, section) => sum + section.points.length, 0),
)

const totalAnalyzable = computed(() =>
  sections.value.reduce((sum, section) => sum + section.analyzable, 0),
)

const totalRows = computed(() =>
  sections.value.reduce((sum, section) => sum + section.rowCount, 0),
)

const openTrend = (section: DeviceSection, point: TsPoint) => {
  selected.value = { device: section, point }
}

const closeTrend = () => {
  selected.value = null
}

/** 趋势页的「上一个 / 下一个点位」：仍在本设备内切换，不跨设备。 */
const selectSibling = (point: TsPoint) => {
  if (!selected.value) return
  selected.value = { ...selected.value, point }
}
</script>

<style scoped lang="scss">
.data-foundation {
  display: flex;
  flex-direction: column;
  gap: var(--spac-base);
  height: 100%;
  min-height: 0;
  padding: var(--spac-base);
  overflow: hidden;
  box-sizing: border-box;
}

.df-hero {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--spac-md);
  flex-wrap: wrap;
  padding: var(--spac-base);
  background: var(--bg-white);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  flex: 0 0 auto;

  &__text {
    min-width: 0;

    h2 {
      margin: 0 0 0.25rem;
      color: var(--text-title);
      font-size: var(--text-lg);
      font-weight: 600;
    }

    p {
      margin: 0;
      max-width: 52rem;
      color: var(--text-secondary);
      font-size: var(--text-sm);
      line-height: 1.6;
    }

    p.df-hero__note {
      margin-top: 0.35rem;
      color: var(--text-secondary);
      font-size: var(--text-2xs);
      opacity: 0.85;
    }

    code {
      padding: 0 0.25rem;
      background: var(--bg-muted);
      border-radius: var(--rounded-xs);
      font-family: var(--font-family-mono);
      font-size: var(--text-2xs);
    }
  }

  &__stats {
    display: flex;
    gap: var(--spac-base);
    flex: 0 0 auto;
  }

  &__stat {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 0.15rem;

    span {
      color: var(--text-secondary);
      font-size: var(--text-2xs);
    }

    b {
      color: var(--primary-color);
      font-family: var(--font-family-mono);
      font-size: var(--text-xl);
      font-weight: 600;
    }
  }
}

.df-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
</style>
