<template>
  <div class="df-trend">
    <header class="df-trend__head">
      <div class="df-trend__identity">
        <el-button text @click="emit('back')">‹ 返回点位网格</el-button>
        <h3>
          {{ point.propertyName || '—' }}<i class="df-trend__star" title="中文含义取自源 CSV 的 property_name，尚未人工确认">*</i>
        </h3>
        <span class="df-trend__code">{{ point.paramCode }}</span>
        <span class="df-trend__device">{{ section.deviceName }} · {{ section.deviceId }}</span>
      </div>
      <div class="df-trend__nav">
        <el-button size="small" :disabled="!prevPoint" @click="prevPoint && emit('select', prevPoint)">
          上一个点位
        </el-button>
        <span class="df-trend__pos">{{ positionText }}</span>
        <el-button size="small" :disabled="!nextPoint" @click="nextPoint && emit('select', nextPoint)">
          下一个点位
        </el-button>
      </div>
    </header>

    <div class="df-trend__facts">
      <el-tag size="small" effect="plain" type="info">{{ physicalQuantityText(point.physicalQuantity) }}</el-tag>
      <el-tag size="small" effect="plain" type="info">{{ valueModeText(point.valueMode) }}</el-tag>
      <el-tag size="small" :type="guardDisplay(point).type">{{ guardDisplay(point).label }}</el-tag>
      <el-tag size="small" effect="plain" type="info">单位 {{ unitLabel }}</el-tag>
      <el-tag size="small" effect="plain" :type="specTag.type">{{ specTag.label }}</el-tag>
      <el-tag size="small" effect="plain" type="info">平均采样间隔 {{ intervalText }}</el-tag>
    </div>

    <div v-for="(item, idx) in caveats" :key="idx" class="df-trend__alert">
      <el-alert :type="item.type" :title="item.text" :closable="false" show-icon />
    </div>

    <section class="df-trend__panel">
      <div class="df-trend__panel-head">
        <span class="df-trend__label">取数窗口</span>
        <div class="df-trend__presets">
          <el-button
            v-for="preset in DATA_FOUNDATION_PRESETS"
            :key="preset.label"
            size="small"
            :type="activePreset === preset.label ? 'primary' : 'default'"
            :disabled="!extent"
            @click="applyPreset(preset)"
          >
            {{ preset.label }}
          </el-button>
        </div>
        <el-date-picker
          v-model="pickerModel"
          class="df-trend__picker"
          type="datetimerange"
          :disabled="!extent"
          range-separator="~"
          start-placeholder="起始时间"
          end-placeholder="结束时间"
          :clearable="false"
        />
      </div>

      <el-slider
        v-model="sliderValue"
        range
        :min="0"
        :max="1000"
        :step="1"
        :disabled="!extent"
        :show-tooltip="false"
      />

      <div class="df-trend__range">
        <span class="df-trend__range-main">{{ rangeText }}</span>
        <span class="df-trend__range-extent">{{ extentText }}</span>
      </div>
    </section>

    <section class="df-trend__kpis">
      <div v-for="kpi in kpis" :key="kpi.label" class="df-kpi">
        <span class="df-kpi__label">{{ kpi.label }}</span>
        <span class="df-kpi__value">{{ kpi.value }}</span>
        <span v-if="kpi.hint" class="df-kpi__hint">{{ kpi.hint }}</span>
      </div>
    </section>

    <section class="df-trend__chart">
      <div class="df-trend__chart-head">
        <h4>时序曲线（时序库原始读数）</h4>
        <span class="df-trend__chart-hint">{{ chartHint }}</span>
      </div>
      <el-alert
        v-if="loadError"
        type="error"
        :title="loadError"
        :description="`点位 ${point.paramCode} 在当前窗口内取数失败，未做任何补数或插值。`"
        :closable="false"
        show-icon
      />
      <el-empty v-else-if="!extent" description="该点位在时序库中没有读数（stats 缺首末时间）" />
      <div v-else v-loading="loading" class="df-trend__chart-body">
        <SeriesWithLimits :custom-data="chartData" :height="420" :zoom="true" />
      </div>
    </section>

    <p class="df-trend__footnote">
      滑块 / 时间输入 = 改变<strong>取数窗口</strong>（重新查询时序库）；图内滚动与底部缩略条 = 仅缩放当前曲线，不重新查询。
      时序库查询区间左闭右开，末端自动 +1 s，保证恰好落在结束时刻的读数不被漏掉。
      中文含义取自源 CSV 的 <code>property_name</code>，点位字典的 <code>meaning</code> 仍为空。
      时间轴基准是点位在库内的实测首末读数（页面用 <code>points?live=true</code> 现查，
      不是建库时那份 CSV 剖面）；预设按钮从「数据末端」倒推，避免拉到尚未入库的未来窗口。
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { getDeviceSamples, unitRaw, unitText, type TsPoint } from '@/api/diecast'
import {
  DATA_FOUNDATION_PRESETS,
  TREND_MAX_POINTS,
  guardDisplay,
  physicalQuantityText,
  toLocalIso,
  valueModeText,
} from '@/config/diecast'
import SeriesWithLimits from '@/components/charts/SeriesWithLimits.vue'
import { describeError, formatNumber, statsNumber, type DeviceSection } from './shared'

/**
 * 第二级视图：单点位的**原始**时序曲线。
 *
 * 取数走 `/api/ts/devices/{id}/samples?profile=raw`：
 *   - `raw` 不做冻结裁剪 / 长读数剔除 / 重复压并，返回库里原样的读数，
 *     54 个恒定值点位和 3 个 all_invalid 点位都不会因此报错；
 *   - 不用 `point-profile`：那条链路会跑能力计算，恒定点位有失败风险，
 *     而这里要看的是「库里有哪些坐标」，不是能力指数。
 *
 * 时间轴的基准是**数据自身的首末时间**（`point.stats.firstTsMs/lastTsMs`），
 * 不是 `Date.now()`。这两个值必须来自 `points?live=true` 的现查结果：
 * 字典里那份 `stats` 是灌库当时那份 CSV 的剖面（08-01 一天），拿它当末端
 * 会把 `clampRange()` 死死夹在那一天，后面倒灌的历史数据永远拉不到。
 */

const props = defineProps<{
  section: DeviceSection
  point: TsPoint
}>()

const emit = defineEmits<{
  (event: 'back'): void
  (event: 'select', point: TsPoint): void
}>()

/** 窗口最小跨度：滑块 1 格 ≈ 全量跨度/1000，这里再兜一个 2 分钟的底。 */
const MIN_SPAN_MS = 120_000
/** 时序库查询区间左闭右开；末端 +1s 后作为 stop 传给后端（见 reload）。 */
const END_PAD_MS = 1000

// ---------------------------------------------------------------- 文案
const unitLabel = computed(() => {
  const text = unitText(props.point.unit) || props.point.unitCandidate || ''
  if (!text) return '—'
  const base = text.replace(/\*$/, '')
  const confirmed = typeof props.point.unit === 'object' && props.point.unit?.confirmed === true
  return confirmed ? base : `${base}*`
})

const specTag = computed(() => {
  const cls = props.point.limit_class || 'none'
  if (cls === 'engineering') return { label: '工程规格限', type: 'danger' as const }
  if (cls === 'provisional') return { label: '试运行限（需复核）', type: 'warning' as const }
  return { label: '未配置规格限', type: 'info' as const }
})

/** 后端 stats 的整表分组平均间隔；不是单点位 P50，标签必须写「平均」。 */
const intervalText = computed(() => {
  const ms = statsNumber(props.point, 'intervalP50Ms')
  return ms === null ? '—' : `${formatNumber(ms)} ms`
})

// ---------------------------------------------------------------- 时间窗
const extent = computed<[number, number] | null>(() => {
  const first = statsNumber(props.point, 'firstTsMs')
  const last = statsNumber(props.point, 'lastTsMs')
  if (first === null || last === null || !(last > first)) return null
  return [first, last]
})

const sliderValue = ref<number[]>([0, 1000])
const activePreset = ref('全量')

/** 归一化后的滑块双端值（保证 a <= b 且落在 0~1000）。 */
const sliderBounds = computed<[number, number]>(() => {
  const value = sliderValue.value || []
  const a = Number(value[0])
  const b = Number(value[1])
  if (!Number.isFinite(a) || !Number.isFinite(b)) return [0, 1000]
  return [Math.min(a, b), Math.max(a, b)]
})

const sliderToMs = (value: number): number => {
  const ext = extent.value
  if (!ext) return 0
  return Math.round(ext[0] + ((ext[1] - ext[0]) * value) / 1000)
}

const msToSlider = (ms: number): number => {
  const ext = extent.value
  if (!ext) return 0
  const span = ext[1] - ext[0]
  if (span <= 0) return 0
  const raw = Math.round(((ms - ext[0]) / span) * 1000)
  return Math.min(1000, Math.max(0, raw))
}

/** 把任意区间夹到数据区间内，并保证最小跨度。 */
const clampRange = (a: number, b: number): [number, number] | null => {
  const ext = extent.value
  if (!ext) return null
  const [lo, hi] = ext
  let start = Math.min(a, b)
  let end = Math.max(a, b)
  start = Math.min(Math.max(start, lo), hi)
  end = Math.min(Math.max(end, lo), hi)
  if (end - start < MIN_SPAN_MS) {
    end = Math.min(hi, start + MIN_SPAN_MS)
    start = Math.max(lo, end - MIN_SPAN_MS)
  }
  return [start, end]
}

const pickedRange = computed<[number, number]>(() => {
  if (!extent.value) return [0, 0]
  const [a, b] = sliderBounds.value
  return [sliderToMs(a), sliderToMs(b)]
})

const rangeText = computed(() => {
  if (!extent.value) return '—'
  const [a, b] = pickedRange.value
  const spanHours = (b - a) / 3_600_000
  return `${toLocalIso(new Date(a))} ~ ${toLocalIso(new Date(b))}（${spanHours.toFixed(2)} h）`
})

const extentText = computed(() => {
  const ext = extent.value
  if (!ext) return ''
  const spanHours = (ext[1] - ext[0]) / 3_600_000
  return `数据区间 ${toLocalIso(new Date(ext[0]))} ~ ${toLocalIso(new Date(ext[1]))}（${spanHours.toFixed(2)} h）`
})

const toMs = (value: unknown): number | null => {
  if (value instanceof Date) {
    const ms = value.getTime()
    return Number.isFinite(ms) ? ms : null
  }
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'string' && value) {
    const parsed = new Date(value.replace(/-/g, '/')).getTime()
    return Number.isFinite(parsed) ? parsed : null
  }
  return null
}

const pickerValue = computed<[Date, Date] | null>(() => {
  if (!extent.value) return null
  const [a, b] = pickedRange.value
  if (!(b > a)) return null
  return [new Date(a), new Date(b)]
})

const applyPreset = (preset: { label: string, hours: number }) => {
  const ext = extent.value
  if (!ext) return
  if (!preset.hours) {
    sliderValue.value = [0, 1000]
  } else {
    const startMs = Math.max(ext[0], ext[1] - preset.hours * 3_600_000)
    sliderValue.value = [msToSlider(startMs), 1000]
  }
  activePreset.value = preset.label
}

const onPickerChange = (value: unknown) => {
  const ext = extent.value
  if (!ext) return
  const list = Array.isArray(value) ? value : []
  const a = toMs(list[0])
  const b = toMs(list[1])
  if (a === null || b === null) return
  const clamped = clampRange(a, b)
  if (!clamped) return
  sliderValue.value = [msToSlider(clamped[0]), msToSlider(clamped[1])]
  activePreset.value = '自定义'
}

/** 日期区间选择器的可写代理：读 = 当前窗口，写 = 夹到数据区间后移动滑块。 */
const pickerModel = computed({
  get: () => pickerValue.value,
  set: (value: unknown) => { onPickerChange(value) },
})

// ---------------------------------------------------------------- 取数
const samples = ref<Array<{ ts: number, v: number }>>([])
const loading = ref(false)
const loadError = ref('')
let requestSeq = 0
let timer: ReturnType<typeof setTimeout> | null = null

const reload = async () => {
  const ext = extent.value
  if (!ext) {
    samples.value = []
    return
  }
  const [startMs, endMs] = pickedRange.value
  if (!(endMs > startMs)) {
    samples.value = []
    return
  }
  const seq = ++requestSeq
  loading.value = true
  loadError.value = ''
  try {
    const body = await getDeviceSamples(props.section.deviceId, {
      param: props.point.paramCode,
      start: toLocalIso(new Date(startMs)),
      // 时序库查询区间是左闭右开，末端 +1s，避免掐掉恰好落在结束时刻的读数
      end: toLocalIso(new Date(endMs + END_PAD_MS)),
      profile: 'raw',
      with_values: true,
    })
    if (seq !== requestSeq) return
    const list: any[] = Array.isArray(body?.samples) ? body.samples : []
    samples.value = list
      .map((row) => ({ ts: Number(row?.ts_ms), v: Number(row?.value) }))
      .filter((row) => Number.isFinite(row.ts) && Number.isFinite(row.v))
  } catch (error) {
    if (seq !== requestSeq) return
    loadError.value = describeError(error)
    samples.value = []
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

const scheduleReload = () => {
  loading.value = true
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => {
    timer = null
    void reload()
  }, 220)
}

// 点位或窗口变化 → 重新取数（防抖，避免拖滑块时打满后端）
// 用字符串做 key：滑块被重新赋成同一区间时不重复查询（数组身份每次都变）
watch(
  () => `${props.point.paramCode}|${pickedRange.value[0]}|${pickedRange.value[1]}`,
  () => { scheduleReload() },
  { immediate: true },
)

// 切换点位：窗口回到全量
watch(
  () => props.point.paramCode,
  () => {
    sliderValue.value = [0, 1000]
    activePreset.value = '全量'
  },
  { immediate: true },
)

onUnmounted(() => {
  if (timer) clearTimeout(timer)
})

// ---------------------------------------------------------------- 统计与绘图
const windowStats = computed(() => {
  const values = samples.value.map((item) => item.v)
  const n = values.length
  if (!n) return null
  const sorted = [...values].sort((x, y) => x - y)
  const sum = values.reduce((acc, value) => acc + value, 0)
  const mean = sum / n
  const variance = values.reduce((acc, value) => acc + (value - mean) ** 2, 0) / n
  const sd = Math.sqrt(variance)
  const quantile = (q: number) => sorted[Math.min(n - 1, Math.max(0, Math.round(q * (n - 1))))]
  return {
    n,
    min: sorted[0],
    max: sorted[n - 1],
    mean,
    sd,
    p50: quantile(0.5),
    cv: mean === 0 ? null : sd / Math.abs(mean),
  }
})

const kpis = computed(() => {
  const stats = windowStats.value
  const total = statsNumber(props.point, 'count')
  if (!stats) {
    // 还没拿到本窗口数据：加载中显省略号，避免把「正在取数」误读成「没有读数」
    const pending = loading.value
    return [{
      label: '样本读数',
      value: loadError.value ? '—' : (pending ? '…' : '0'),
      hint: loadError.value ? '取数失败，不显示 0' : (pending ? '正在取数…' : `点位总读数 ${formatNumber(total)}`),
    }]
  }
  return [
    { label: '样本读数', value: formatNumber(stats.n), hint: `点位总读数 ${formatNumber(total)}；曲线/统计基于返回样本` },
    { label: '样本最小', value: formatNumber(stats.min, 4), hint: '' },
    { label: '样本最大', value: formatNumber(stats.max, 4), hint: '' },
    { label: '样本均值', value: formatNumber(stats.mean, 4), hint: '' },
    { label: '中位数 P50', value: formatNumber(stats.p50, 4), hint: '' },
    { label: '标准差 σ', value: formatNumber(stats.sd, 4), hint: '' },
    {
      label: '变异系数 CV',
      value: stats.cv === null ? '—' : formatNumber(stats.cv, 4),
      hint: 'σ / |μ|',
    },
  ]
})

/** 超阈值时的等步长抽稀步长（1 表示不抽稀）。 */
const decimationStep = computed(() => (
  samples.value.length > TREND_MAX_POINTS
    ? Math.ceil(samples.value.length / TREND_MAX_POINTS)
    : 1
))

const chartPoints = computed(() => {
  const all = samples.value
  const step = decimationStep.value
  if (step <= 1) return all.map((item) => ({ t: item.ts, v: item.v }))
  const out: Array<{ t: number, v: number }> = []
  for (let i = 0; i < all.length; i += step) out.push({ t: all[i].ts, v: all[i].v })
  const last = all[all.length - 1]
  if (last && out[out.length - 1]?.t !== last.ts) out.push({ t: last.ts, v: last.v })
  return out
})

const chartData = computed(() => ({
  points: chartPoints.value,
  lsl: props.point.lsl ?? null,
  usl: props.point.usl ?? null,
  target: props.point.target ?? null,
  cl: null,
  ucl: null,
  lcl: null,
  unit: unitRaw(props.point.unit) || props.point.unitCandidate || '',
  limitClass: props.point.limit_class || 'none',
}))

const chartHint = computed(() => {
  if (decimationStep.value > 1) {
    return `返回 ${formatNumber(samples.value.length)} 个样本，曲线每 ${decimationStep.value} 个取 1 点绘制；统计基于这些样本`
  }
  if (samples.value.length) return `返回 ${formatNumber(samples.value.length)} 个样本，全部绘制`
  return loading.value ? '正在取数…' : '当前窗口内没有读数'
})

// ---------------------------------------------------------------- 警示
const caveats = computed(() => {
  const out: Array<{ type: 'info' | 'warning' | 'error', text: string }> = []
  const guard = props.point.guard
  if (guard?.code === 'all_invalid') {
    out.push({
      type: 'error',
      text: '该点位在时序库中全部是无效哨兵值（-1e7），曲线不代表真实测量结果。',
    })
  } else if (props.point.valueMode === 'constant_measurement' || guard?.code === 'constant') {
    out.push({
      type: 'info',
      text: '该点位为恒定测量值，曲线呈水平直线属数据特性，不是异常，也不能据此判过程波动。',
    })
  }
  if (guard?.skip && guard.code !== 'all_invalid') {
    out.push({
      type: 'warning',
      text: `不可用于统计：${guard.reason || guard.hint || guard.code}（判定来自后端 guard，前端不重算）。`,
    })
  }
  const unit = unitLabel.value
  if (unit !== '—' && unit.endsWith('*')) {
    out.push({
      type: 'info',
      text: `单位未经现场确认（点位字典 unit 为空，候选单位 ${unit.replace(/\*$/, '')}），不作结算依据。`,
    })
  }
  return out
})

// ---------------------------------------------------------------- 上一个 / 下一个
const pointIndex = computed(() => (
  props.section.points.findIndex((item) => item.paramCode === props.point.paramCode)
))

const positionText = computed(() => {
  const total = props.section.points.length
  const index = pointIndex.value
  return index >= 0 ? `${index + 1} / ${total}` : `— / ${total}`
})

const prevPoint = computed<TsPoint | null>(() => (
  pointIndex.value > 0 ? props.section.points[pointIndex.value - 1] : null
))

const nextPoint = computed<TsPoint | null>(() => {
  const index = pointIndex.value
  const total = props.section.points.length
  return index >= 0 && index < total - 1 ? props.section.points[index + 1] : null
})
</script>

<style scoped lang="scss">
.df-trend {
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);

  &__head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: var(--spac-sm);
    flex-wrap: wrap;
    padding: var(--spac-sm) var(--spac-base);
    background: var(--bg-white);
    border: 1px solid var(--border-color);
    border-radius: var(--rounded-sm);
  }

  &__identity {
    display: flex;
    align-items: center;
    gap: var(--spac-xs);
    flex-wrap: wrap;
    min-width: 0;

    h3 {
      margin: 0;
      color: var(--text-title);
      font-size: var(--text-md);
      font-weight: 600;
    }
  }

  &__star {
    color: var(--orange-color);
    font-style: normal;
    font-weight: 400;
  }

  &__code {
    color: var(--text-secondary);
    font-family: var(--font-family-mono);
    font-size: var(--text-sm);
  }

  &__device {
    color: var(--text-grey);
    font-size: var(--text-sm);
  }

  &__nav {
    display: flex;
    align-items: center;
    gap: var(--spac-xs);
    flex: 0 0 auto;
  }

  &__pos {
    color: var(--text-secondary);
    font-size: var(--text-sm);
  }

  &__facts {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
    padding: 0 var(--spac-base);
  }

  &__alert {
    padding: 0 var(--spac-base);
  }

  &__panel {
    padding: var(--spac-sm) var(--spac-base);
    background: var(--bg-white);
    border: 1px solid var(--border-color);
    border-radius: var(--rounded-sm);
  }

  &__panel-head {
    display: flex;
    align-items: center;
    gap: var(--spac-sm);
    flex-wrap: wrap;
    margin-bottom: var(--spac-xs);
  }

  &__label {
    color: var(--text-title);
    font-size: var(--text-sm);
    font-weight: 600;
  }

  &__presets {
    display: flex;
    gap: 0.35rem;
    flex-wrap: wrap;
  }

  &__picker {
    margin-left: auto;
    max-width: 100%;
    width: 25rem;
  }

  &__range {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: var(--spac-sm);
    flex-wrap: wrap;
    color: var(--text-secondary);
    font-size: var(--text-xs);
  }

  &__range-main {
    color: var(--text-title);
    font-family: var(--font-family-mono);
  }

  &__range-extent {
    color: var(--text-grey);
  }

  &__kpis {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(8.5rem, 1fr));
    gap: var(--spac-sm);
  }

  &__chart {
    padding: var(--spac-sm) var(--spac-base);
    background: var(--bg-white);
    border: 1px solid var(--border-color);
    border-radius: var(--rounded-sm);
  }

  &__chart-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: var(--spac-sm);
    flex-wrap: wrap;
    margin-bottom: var(--spac-xs);

    h4 {
      margin: 0;
      color: var(--text-title);
      font-size: var(--text-sm);
      font-weight: 600;
    }
  }

  &__chart-hint {
    color: var(--text-grey);
    font-size: var(--text-2xs);
  }

  &__chart-body {
    min-height: 420px;
  }

  &__footnote {
    margin: 0;
    padding: 0 var(--spac-base) var(--spac-sm);
    color: var(--text-grey);
    font-size: var(--text-2xs);
    line-height: 1.6;

    code {
      font-family: var(--font-family-mono);
    }
  }
}

.df-kpi {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
  padding: var(--spac-xs) var(--spac-sm);
  background: var(--bg-white);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);

  &__label {
    color: var(--text-secondary);
    font-size: var(--text-2xs);
  }

  &__value {
    color: var(--text-title);
    font-family: var(--font-family-mono);
    font-size: var(--text-base);
    font-weight: 600;
  }

  &__hint {
    color: var(--text-grey);
    font-size: var(--text-2xs);
  }
}
</style>
