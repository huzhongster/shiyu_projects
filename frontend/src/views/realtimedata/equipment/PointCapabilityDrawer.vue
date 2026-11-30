<template>
  <el-drawer
    v-model="visible"
    size="72%"
    :destroy-on-close="true"
    append-to-body
    class="pcd"
  >
    <template #header>
      <div class="pcd-head">
        <div class="pcd-head__title">
          <span class="pcd-head__name">{{ point?.propertyName || point?.paramCode || '' }}</span>
          <span class="pcd-head__code">{{ point?.paramCode }}</span>
          <span v-if="deviceName" class="pcd-head__dev">· {{ deviceName }}</span>
        </div>
        <div class="pcd-head__tags">
          <el-tag v-if="limitClass === 'engineering'" type="danger" size="small" effect="dark">
            工程规范限
          </el-tag>
          <el-tag v-else-if="limitClass === 'provisional'" type="warning" size="small" effect="dark">
            试运行规范限 · 不可判合格
          </el-tag>
          <el-tag v-else type="info" size="small">未配置规范限</el-tag>
          <el-tooltip
            :disabled="isAnalyzablePoint(point)"
            :content="pointGuardReason(point) || '该点位不适合做统计分析'"
            placement="bottom"
          >
            <el-tag
              :type="isAnalyzablePoint(point) ? 'success' : 'info'"
              size="small"
              effect="plain"
            >
              {{ isAnalyzablePoint(point) ? '可统计' : '不可统计' }}
            </el-tag>
          </el-tooltip>
          <el-tag v-if="unitLabel" size="small" effect="plain">单位 {{ unitLabel }}</el-tag>
        </div>
      </div>
    </template>

    <div v-loading="loading" class="pcd-body">
      <!-- 时间窗口 -->
      <div class="pcd-window">
        <div class="pcd-window__row">
          <span class="pcd-label">时间窗口</span>
          <el-button-group size="small">
            <el-button
              v-for="preset in PRESETS"
              :key="preset.value"
              :type="activePreset === preset.value ? 'primary' : 'default'"
              @click="applyPreset(preset)"
            >{{ preset.label }}</el-button>
          </el-button-group>
          <span class="pcd-window__text">{{ rangeText }}</span>
          <div class="pcd-window__actions">
            <el-button size="small" :loading="loading" @click="reload()">刷新</el-button>
            <el-button size="small" :disabled="!hasProfile" @click="saveSnapshot">
              保存控制限
            </el-button>
            <el-button size="small" type="primary" plain @click="goConfigure">
              去配置规范限
            </el-button>
          </div>
        </div>
        <el-slider
          v-model="sliderValue"
          class="pcd-window__slider"
          range
          :min="0"
          :max="1000"
          :step="1"
          :disabled="!extent"
          :show-tooltip="false"
          @change="onSliderChange"
        />
      </div>

      <!-- 提示条 -->
      <el-alert
        v-for="(warn, index) in warnings"
        :key="index"
        class="pcd-alert"
        :type="warn.type"
        :title="warn.text"
        :closable="false"
        show-icon
      />

      <el-empty
        v-if="!loading && !hasProfile"
        :description="emptyText"
      />

      <template v-else-if="hasProfile">
        <!-- KPI -->
        <div class="pcd-kpi">
          <div v-for="item in kpiList" :key="item.key" class="pcd-kpi__item">
            <div class="pcd-kpi__label">{{ item.label }}</div>
            <div class="pcd-kpi__value" :style="{color: item.color || '#303133'}">
              {{ item.value }}
            </div>
            <div class="pcd-kpi__hint">{{ item.hint }}</div>
          </div>
        </div>

        <div class="pcd-sub">
          <span>μ <b>{{ fmt(capC?.mean, 4) }}</b></span>
          <span>σ(Cp/Cpk) <b>{{ fmt(capC?.sigma_short, 4) }}</b></span>
          <span>σ(Pp/Ppk) <b>{{ fmt(capC?.sigma_long, 4) }}</b></span>
          <span>σ方法 <b>{{ methodText(capC?.sigma_method_short) }}</b></span>
          <span>样本 n <b>{{ profile?.window?.n ?? 0 }}</b></span>
          <span>
            超规格 <b>{{ oos?.count == null ? '未配置规范限' : fmt(oos.count, 0) }}</b>
            <em v-if="typeof oos?.ratio === 'number'">
              （{{ (oos.ratio * 100).toFixed(2) }}%）
            </em>
          </span>
          <span>
            正态性
            <b>{{ typeof norm?.p_value === 'number'
              ? `p=${fmt(norm.p_value, 4)}`
              : (norm?.normal ? '未发现明显偏离' : '偏度/峰度提示偏离') }}</b>
          </span>
          <span>等级 <b :style="{color: gradeColor}">{{ gradeText }}</b></span>
        </div>

        <!-- 分布图 -->
        <section class="pcd-card">
          <header class="pcd-card__head">
            <h4>分布直方图 + 正态拟合</h4>
            <small>
              桶宽 {{ fmt(hist?.bin_width, 4) }} ·
              <template v-if="fit?.pdf?.length">拟合 μ={{ fmt(fit?.mu, 4) }}，σ={{ fmt(fit?.sigma, 4) }}</template>
              <template v-else>未拟合（样本不足 / 读数恒定）</template>
            </small>
          </header>
          <HistogramFit :custom-data="histogramData" :height="320" />
        </section>

        <!-- 时序图 -->
        <section class="pcd-card">
          <header class="pcd-card__head">
            <h4>时序曲线 + 规格限 / 控制限</h4>
            <small>{{ ctrl?.label || '控制限不可用' }}</small>
          </header>
          <SeriesWithLimits :custom-data="seriesData" :height="280" :zoom="true" />
        </section>

        <!-- 明细 -->
        <el-collapse v-model="detailOpen" class="pcd-detail">
          <el-collapse-item name="detail" title="窗口统计明细">
            <el-descriptions :column="3" border size="small">
              <el-descriptions-item
                v-for="row in detailRows"
                :key="row.label"
                :label="row.label"
              >{{ row.value }}</el-descriptions-item>
            </el-descriptions>
          </el-collapse-item>
          <el-collapse-item v-if="notes.length" name="notes" title="数据说明">
            <ul class="pcd-notes">
              <li v-for="(note, index) in notes" :key="index">{{ note }}</li>
            </ul>
          </el-collapse-item>
        </el-collapse>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
/**
 * 点位能力详情抽屉。
 *
 * 回答三个问题：
 *   1. 这个点位的 Cp/Cpk/Ppk/Cmk 是多少（**各自的 σ 口径不同**，不能混着看）；
 *   2. 它的分布是不是正态、离规格限多远（直方图 + 拟合曲线 + 超限散点）；
 *   3. 换个时间窗口还成立吗（双滑块区间 + 快捷预设）。
 *
 * 关键约束（都是后端已经定好的口径，前端只负责如实呈现）：
 *   - `null ≠ 0`：不可计算的指数一律 `—`，绝不渲染 0.00；
 *   - 试运行限（`limitClass='provisional'`）**不得用于合格判定**，
 *     所以 Cmk 的「通过/不通过」在这种限值下由后端置空，界面也不能自造；
 *   - 组内 σ 不可信时后端会回退整体 σ 并给出 `sigma_note`，要原话展示。
 *   - `window_fallback=true` 表示请求的窗口在库里没数据，已自动回落到实际
 *     可用区间 —— 此时「近 30 天」这个标题是假的，必须提示。
 */
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  getPointProfile,
  isAnalyzablePoint,
  pointGuardReason,
  unitText,
  type PointProfileParams,
  type PointProfileResult,
  type TsDevice,
  type TsPoint,
} from '@/api/diecast'
import { formatCapability, toLocalIso } from '@/config/diecast'
import { gotoRealtimeApp } from '@/store'
import HistogramFit from '@/components/charts/HistogramFit.vue'
import SeriesWithLimits from '@/components/charts/SeriesWithLimits.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  device: { type: Object as () => TsDevice | null, default: null },
  point: { type: Object as () => TsPoint | null, default: null },
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
}>()

const PRESETS = [
  { label: '2 小时', value: '2h', hours: 2 },
  { label: '8 小时', value: '8h', hours: 8 },
  { label: '1 天', value: '1d', hours: 24 },
  { label: '全部', value: 'all', hours: 0 },
]

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const loading = ref(false)
const profile = ref<PointProfileResult | null>(null)
const detailOpen = ref<string[]>([])

/** 数据在库里的真实跨度（毫秒），滑块的 0~1000 映射到这段区间。 */
const dataStartMs = ref<number | null>(null)
const dataEndMs = ref<number | null>(null)
const sliderValue = ref<[number, number]>([0, 1000])
const activePreset = ref('all')
/** 首次加载用后端默认窗口（它会自己回落），之后的请求一律显式传 start/stop。 */
const firstLoad = ref(true)
let debounceTimer: ReturnType<typeof setTimeout> | null = null

const deviceName = computed(() => props.device?.deviceName || props.device?.deviceId || '')
const unitLabel = computed(() => unitText(props.point?.unit))

const hasProfile = computed(() => !!profile.value)
const capC = computed(() => profile.value?.capability || null)
const capK = computed(() => profile.value?.capability_cmk || null)
const hist = computed(() => profile.value?.distribution?.histogram || null)
const fit = computed(() => profile.value?.distribution?.fit || null)
const ctrl = computed(() => profile.value?.control_limits || null)
const oos = computed(() => profile.value?.out_of_spec || null)
const norm = computed(() => profile.value?.distribution?.normality || null)
const stats = computed(() => profile.value?.distribution?.stats || null)
const notes = computed(() => profile.value?.notes || [])

const limitClass = computed(() => (
  (profile.value?.spec?.limit_class || props.point?.limit_class || 'none') as string
))
const lsl = computed(() => pickNum(profile.value?.spec?.lsl, props.point?.lsl))
const usl = computed(() => pickNum(profile.value?.spec?.usl, props.point?.usl))
const target = computed(() => pickNum(profile.value?.spec?.target, props.point?.target))

function pickNum(...vals: any[]): number | null {
  for (const v of vals) {
    if (v === null || v === undefined || v === '') continue
    const n = Number(v)
    if (Number.isFinite(n)) return n
  }
  return null
}

const fmt = (value: any, digits = 2) => formatCapability(
  value === null || value === undefined || value === '' ? null : Number(value),
  digits,
)

// ---------------- 时间窗口 ----------------

const extent = computed<[number, number] | null>(() => {
  const a = dataStartMs.value
  const b = dataEndMs.value
  if (a === null || b === null || !(b > a)) return null
  return [a, b]
})

const sliderToMs = (value: number) => {
  const e = extent.value
  if (!e) return 0
  return Math.round(e[0] + ((e[1] - e[0]) * value) / 1000)
}

/** 选中区间（毫秒）。 */
const pickedRange = computed<[number, number]>(() => {
  if (!extent.value) return [0, 0]
  return [sliderToMs(sliderValue.value[0]), sliderToMs(sliderValue.value[1])]
})

const rangeText = computed(() => {
  if (!extent.value) return '—'
  const [a, b] = pickedRange.value
  const spanH = (b - a) / 3600000
  return `${toLocalIso(new Date(a))} ~ ${toLocalIso(new Date(b))}（${spanH.toFixed(2)} h）`
})

/**
 * 最小可选跨度：窗口太窄时 Cp/Cpk 只是噪声。
 * 取「30 分钟」与「50 个采样间隔」的较大者。
 */
const minSpanMs = computed(() => {
  const p50 = Number((props.point?.stats as any)?.intervalP50Ms || 3000)
  return Math.max(30 * 60 * 1000, 50 * p50)
})

// ---------------- 加载 ----------------

const applyExtent = (res: PointProfileResult) => {
  const s = res.point?.stats as any
  let a = pickNum(s?.firstTsMs)
  let b = pickNum(s?.lastTsMs)
  if (a === null || b === null) {
    const series = res.series || []
    if (series.length) {
      a = Number(series[0].t)
      b = Number(series[series.length - 1].t)
    }
  }
  if (a === null || b === null) {
    // 最后兜底：用后端算出来的窗口边界
    const ws = res.window?.start ? Date.parse(String(res.window.start).replace(/-/g, '/')) : NaN
    const we = res.window?.end ? Date.parse(String(res.window.end).replace(/-/g, '/')) : NaN
    a = Number.isFinite(ws) ? ws : null
    b = Number.isFinite(we) ? we : null
  }
  dataStartMs.value = a
  dataEndMs.value = b
  sliderValue.value = [0, 1000]
  activePreset.value = 'all'
}

const load = async (options: { persist?: boolean } = {}) => {
  const deviceId = props.device?.deviceId
  const param = props.point?.paramCode
  if (!deviceId || !param) return
  loading.value = true
  try {
    const params: PointProfileParams = {
      with_series: true,
      series_limit: 2000,
      index_types: 'CPK,CMK',
    }
    if (options.persist) params.persist = true
    if (!firstLoad.value && extent.value) {
      const [a, b] = pickedRange.value
      params.start = toLocalIso(new Date(a))
      params.stop = toLocalIso(new Date(b))
    }
    const res = await getPointProfile(deviceId, param, params)
    profile.value = res
    if (firstLoad.value) {
      firstLoad.value = false
      applyExtent(res)
    }
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || '点位画像加载失败')
    profile.value = null
  }
  finally {
    loading.value = false
  }
}

const reload = () => load()

const saveSnapshot = async () => {
  const deviceId = props.device?.deviceId
  const param = props.point?.paramCode
  if (!deviceId || !param) return
  try {
    await getPointProfile(deviceId, param, {
      with_series: false,
      index_types: 'CPK,CMK',
      persist: true,
      ...(extent.value
        ? {
            start: toLocalIso(new Date(pickedRange.value[0])),
            stop: toLocalIso(new Date(pickedRange.value[1])),
          }
        : {}),
    })
    ElMessage.success('控制限快照已保存（spc_limits）；Cpk/CMK 能力快照请在过程能力页重算')
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || '快照保存失败')
  }
}

const applyPreset = (preset: typeof PRESETS[number]) => {
  const e = extent.value
  if (!e) return
  activePreset.value = preset.value
  if (preset.hours <= 0) {
    sliderValue.value = [0, 1000]
  }
  else {
    const startMs = Math.max(e[0], e[1] - preset.hours * 3600 * 1000)
    const ratio = (startMs - e[0]) / (e[1] - e[0])
    sliderValue.value = [Math.round(ratio * 1000), 1000]
  }
  const [a, b] = pickedRange.value
  if (b - a < minSpanMs.value) {
    ElMessage.warning(
      `窗口太窄（不足 ${(minSpanMs.value / 3600000).toFixed(1)} h），样本量不够算能力指数，请拉宽区间`,
    )
    return
  }
  scheduleLoad()
}

const onSliderChange = () => {
  activePreset.value = ''
  const [a, b] = pickedRange.value
  if (b - a < minSpanMs.value) {
    ElMessage.warning(
      `窗口太窄（不足 ${(minSpanMs.value / 3600000).toFixed(1)} h），样本量不够算能力指数，请拉宽区间`,
    )
    return
  }
  scheduleLoad()
}

/** 拖动结束后 300ms 再发请求，避免滑动过程中连续打接口。 */
const scheduleLoad = () => {
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => {
    debounceTimer = null
    load()
  }, 300)
}

// ---------------- 呈现 ----------------

const gradeText = computed(() => {
  const c = capC.value
  if (!c || !c.level || c.level === 'unknown') return '—'
  return c.level_label || c.level
})

const gradeColor = computed(() => {
  const lvl = capC.value?.level
  if (!lvl) return '#909399'
  if (lvl === 'excellent') return '#10b981'
  if (lvl === 'good') return '#3b82f6'
  if (lvl === 'marginal') return '#f59e0b'
  if (lvl === 'poor') return '#ef4444'
  return '#909399'
})

const methodText = (method: string | null | undefined) => {
  if (!method) return '—'
  const map: Record<string, string> = {
    within_subgroup_range: '子组极差 r̄/d2',
    moving_range: '移动极差 MR/d2',
    overall: '整体 σ（组内不可信）',
  }
  return map[method] || method
}

const kpiList = computed(() => {
  const c = capC.value
  const k = capK.value
  return [
    { key: 'cp', label: 'Cp', value: fmt(c?.cp), hint: '组内 σ', color: '' },
    { key: 'cpk', label: 'Cpk', value: fmt(c?.cpk), hint: '组内 σ · 看这个', color: '' },
    { key: 'pp', label: 'Pp', value: fmt(c?.pp), hint: '整体 σ', color: '' },
    { key: 'ppk', label: 'Ppk', value: fmt(c?.ppk), hint: '整体 σ · 长期', color: '' },
    { key: 'cm', label: 'Cm', value: fmt(k?.cm), hint: '短时组内 σ', color: '' },
    { key: 'cmk', label: 'Cmk', value: fmt(k?.cmk), hint: '短时组内 σ', color: '' },
    { key: 'cpm', label: 'Cpm', value: fmt(c?.cpm), hint: '含目标值偏离', color: '' },
    {
      key: 'verdict',
      label: 'Cmk 判定',
      value: k?.cmk_verdict || (k?.verdict_allowed === false ? '不可判定' : '—'),
      // 未配置规范限 / 试运行限都不能出合格结论，但原因不同，别写成同一句
      hint: k?.verdict_allowed === false
        ? (limitClass.value === 'provisional' ? '试运行限不判合格' : '未配置规范限，不可判合格')
        : `门槛 ≥ ${k?.cmk_acceptance ?? 1.67}`,
      color: k?.cmk_verdict === '通过' ? '#10b981' : (k?.cmk_verdict ? '#ef4444' : '#909399'),
    },
  ]
})

const histogramData = computed(() => ({
  bins: hist.value || { edges: [], counts: [], centers: [], bin_width: 0 },
  fit: fit.value || { mu: 0, sigma: 0, pdf: [] },
  lsl: lsl.value,
  usl: usl.value,
  target: target.value,
  mean: capC.value?.mean ?? null,
  unit: unitLabel.value,
  limitClass: limitClass.value,
}))

const seriesData = computed(() => ({
  points: profile.value?.series || [],
  lsl: lsl.value,
  usl: usl.value,
  target: target.value,
  cl: ctrl.value?.cl ?? null,
  ucl: ctrl.value?.ucl ?? null,
  lcl: ctrl.value?.lcl ?? null,
  unit: unitLabel.value,
  limitClass: limitClass.value,
}))

const detailRows = computed(() => {
  const s = stats.value || {}
  const c = capC.value
  const k = capK.value
  const rows = [
    { label: '样本量 n', value: `${profile.value?.window?.n ?? 0}` },
    { label: '窗口起', value: profile.value?.window?.start || '—' },
    { label: '窗口止', value: profile.value?.window?.end || '—' },
    { label: '均值 μ', value: fmt(s.mean, 4) },
    { label: '中位数', value: fmt(s.median, 4) },
    { label: '整体 σ', value: fmt(s.std, 4) },
    { label: '最小值', value: fmt(s.min, 4) },
    { label: '最大值', value: fmt(s.max, 4) },
    { label: 'P1', value: fmt(s.p1, 4) },
    { label: 'P99', value: fmt(s.p99, 4) },
    { label: 'IQR', value: fmt(s.iqr, 4) },
    { label: 'CPU', value: fmt(c?.cpu) },
    { label: 'CPL', value: fmt(c?.cpl) },
    { label: 'PPU', value: fmt(c?.ppu) },
    { label: 'PPL', value: fmt(c?.ppl) },
    { label: 'σ 方法（Cpk）', value: methodText(c?.sigma_method_short) },
    { label: 'σ 方法（Cmk）', value: methodText(k?.sigma_method_short) },
    {
      label: '子组',
      value: c?.subgroup_size
        ? `n=${c.subgroup_size} × ${c.n_subgroups} 组`
        : '—',
    },
    {
      label: '控制限',
      value: ctrl.value?.ucl !== null && ctrl.value?.ucl !== undefined
        ? `UCL ${fmt(ctrl.value?.ucl, 3)} / CL ${fmt(ctrl.value?.cl, 3)} / LCL ${fmt(ctrl.value?.lcl, 3)}`
        : '—',
    },
    {
      label: '正态性检验',
      value: typeof norm.value?.p_value === 'number'
        ? `${norm.value.method || ''} p=${fmt(norm.value.p_value, 4)} → ${
            norm.value.normal ? '未拒绝正态' : '拒绝正态'}`
        : `${norm.value?.method || '正态性'} · ${
            norm.value?.normal ? '未发现明显偏离' : '偏度/峰度提示偏离'}（未做显著性检验）`,
    },
    {
      label: '规格限',
      value: lsl.value === null && usl.value === null
        ? '未配置'
        : `LSL ${fmt(lsl.value, 4)} / USL ${fmt(usl.value, 4)} / T ${fmt(target.value, 4)}`,
    },
  ]
  return rows
})

const emptyText = computed(() => {
  const st = profile.value?.status
  if (st === 'spec_missing') return '该点位未配置规范限，算不出 Cp/Cpk；可先看分布与控制线'
  if (st === 'insufficient_samples') return '该窗口内样本量不足，拉宽时间区间试试'
  if (st === 'not_analyzable') return '该点位本身不适合做能力分析（恒定值 / 开关量）'
  return '暂无数据'
})

const warnings = computed(() => {
  const list: { type: 'warning' | 'info' | 'error', text: string }[] = []
  const p = profile.value
  if (!p) return list

  if (limitClass.value === 'provisional') {
    list.push({
      type: 'warning',
      // el-alert 的 title 是纯文本，别在这里写 markdown —— 星号会原样显示出来
      text: '当前为「试运行规范限」：由历史基准反推并冻结，仅用于观察相对基准的漂移，不可用于合格判定。拿到图纸/客户规范后请用 sourceType=drawing 覆盖。',
    })
  }
  else if (limitClass.value === 'none') {
    list.push({
      type: 'info',
      text: '该点位尚未配置 LSL/USL，Cp/Cmk 全部不可计算，只能看分布与控制线。可用过程能力页的「一键生成试运行规范限」。',
    })
  }
  if (p.window?.window_fallback) {
    list.push({
      type: 'info',
      text: `请求的窗口在库里没有数据，已自动回落到实际可用区间（${p.window.start || '—'} ~ ${p.window.end || '—'}）。`,
    })
  }
  if (p.window?.sampled) {
    list.push({
      type: 'warning',
      text: `当前只取了 ${p.window.n} 条样本（点位全量 ${p.window.totalCount} 条，覆盖 ${((p.window.sampleCoverage || 0) * 100).toFixed(1)}%）；Cp/Cpk/分布都基于样本，不是全窗口。`,
    })
  }
  if (capC.value?.sigma_degraded && capC.value?.sigma_note) {
    list.push({ type: 'info', text: `组内 σ 已回退：${capC.value.sigma_note}` })
  }
  if (fit.value && !fit.value.pdf?.length) {
    list.push({
      type: 'info',
      text: '样本量不足或读数全部相同，本次没有拟合正态曲线（直方图与规格限仍可参考）。',
    })
  }
  // null < 0.05 在 JS 里恒为 true（null 转成 0），样本不足时 p_value 就是 null
  if (norm.value && typeof norm.value.p_value === 'number' && norm.value.p_value < 0.05) {
    list.push({
      type: 'warning',
      text: `分布未通过正态性检验（p=${fmt(norm.value.p_value, 4)}）：Cp/Cpk 的「正态假设」不成立，指数只能当参考，请优先看直方图形状与超限点。`,
    })
  }
  if (p.status && p.status !== 'ok') {
    list.push({ type: 'error', text: `统计状态：${p.status}（${emptyText.value}）` })
  }
  return list
})

const goConfigure = () => {
  const deviceId = props.device?.deviceId
  const param = props.point?.paramCode
  visible.value = false
  if (!deviceId || !param) return
  gotoRealtimeApp('processControl', { deviceId, param })
}

// ---------------- 生命周期 ----------------

watch(
  () => [props.modelValue, props.point?.paramCode, props.device?.deviceId],
  ([open]) => {
    if (!open) return
    profile.value = null
    firstLoad.value = true
    dataStartMs.value = null
    dataEndMs.value = null
    sliderValue.value = [0, 1000]
    activePreset.value = 'all'
    load()
  },
  { immediate: true },
)
</script>

<style scoped lang="scss">
.pcd-head {
  display: flex;
  flex-direction: column;
  gap: 6px;

  &__title {
    display: flex;
    align-items: baseline;
    gap: 8px;
    font-size: 16px;
    font-weight: 600;
    color: #303133;
  }

  &__code {
    font-size: 13px;
    font-weight: 400;
    color: #909399;
  }

  &__dev {
    font-size: 13px;
    font-weight: 400;
    color: #606266;
  }

  &__tags {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
  }
}

.pcd-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
}

.pcd-window {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 12px;
  background: #fafafa;
  border-radius: 6px;

  &__row {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }

  &__text {
    font-size: 12px;
    color: #606266;
  }

  &__actions {
    margin-left: auto;
    display: flex;
    gap: 6px;
  }

  &__slider {
    padding: 0 8px;
  }
}

.pcd-label {
  font-size: 12px;
  color: #909399;
}

.pcd-alert {
  margin: 0;
}

.pcd-kpi {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 8px;

  &__item {
    padding: 8px 10px;
    border: 1px solid #ebeef5;
    border-radius: 6px;
    background: #fff;
  }

  &__label {
    font-size: 12px;
    color: #909399;
  }

  &__value {
    font-size: 20px;
    font-weight: 600;
    line-height: 1.4;
  }

  &__hint {
    font-size: 11px;
    color: #c0c4cc;
  }
}

.pcd-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 12px;
  color: #606266;

  b {
    color: #303133;
  }

  em {
    font-style: normal;
    color: #909399;
  }
}

.pcd-card {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 8px 12px 12px;

  &__head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    margin-bottom: 4px;

    h4 {
      margin: 0;
      font-size: 13px;
      font-weight: 600;
      color: #303133;
    }

    small {
      font-size: 11px;
      color: #909399;
    }
  }
}

.pcd-detail {
  margin-top: 4px;
}

.pcd-notes {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
  color: #606266;
}
</style>
