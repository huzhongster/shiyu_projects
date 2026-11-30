import service from '@/utils/request'
import { unwrapData, unwrapList, unwrapPage, type PageResult } from '@/utils/payload'

/**
 * 长城压铸后端唯一的数据接口层。
 *
 * 所有路径逐条对照 openapi.json（64 个 operation）中真实存在的 operation：
 *   `/api/ts/*`      时序数据（13 个）
 *   `/api/quality/*` 过程能力 / 规范限 / SPC（23 个）
 *
 * 已删除、后端**不存在**的历史接口：
 *   `/api/seat/topology/devices`、`/api/seat/line/stats`、
 *   `/api/quality/report/{dev}/{metric}`、`/api/quality/summary`、
 *   `/api/quality/anomalies`、`/api/thresholds*`。
 *
 * `service` 的 baseURL 已是 `API_BASE`，这里只写路径。
 */

// ==================== 类型 ====================

/** `GET /api/ts/devices` 的 device 条目字段（后端 DEVICE_FIELDS）。 */
export interface TsDevice {
  deviceId: string
  deviceName?: string
  deviceKind?: string
  deviceKindName?: string
  vendor?: string
  workstationCode?: string
  lineCode?: string
  workshop?: string
  pointCount?: number
  rowCount?: number
  tsdbSeries?: string | null
  note?: string | null
}

/** 单位对象：后端从字典推断而未现场确认时 `confirmed=false`，界面要带星标。 */
export interface TsUnit {
  value: string | null
  candidate: string | null
  basis?: string | null
  source?: string | null
  confirmed: boolean
  display?: string | null
}

/**
 * 单位文案。`unit` 可能是字符串（规范限里就这样存）也可能是字典对象，
 * 直接 `{{ point.unit }}` 会渲染成 `[object Object]`。
 * 未确认的单位后面加 `*`，提示「这是猜的」。
 */
export const unitText = (unit: TsUnit | string | null | undefined): string => {
  if (!unit) return ''
  if (typeof unit === 'string') return unit
  const v = unit.value || unit.candidate || ''
  if (!v) return ''
  return unit.confirmed === false ? `${v}*` : v
}

/** 同上，但不带 `*` —— 写回表单/接口时用，星标只属于展示层。 */
export const unitRaw = (unit: TsUnit | string | null | undefined): string => {
  if (!unit) return ''
  if (typeof unit === 'string') return unit
  return unit.value || unit.candidate || ''
}

/**
 * 该点位能不能做统计（Cp/Cpk/Cmk 有没有意义）。
 *
 * ⚠️ 用 `guard.skip` 判定，**不要**用 `usableForStatistics` ——
 * 后者只看数据质量（`dataQuality=good`），恒定值点位的 `valueMode`
 * 是 `constant_measurement` 时它依然是 `true`，等于把「全天一个数」
 * 的点位标成可统计。`point_profile` 返回的 `not_analyzable` 才是一致的口径。
 */
export const isAnalyzablePoint = (point: any): boolean => {
  const guard = point?.guard
  if (guard && typeof guard.skip === 'boolean') return !guard.skip
  return point?.usableForStatistics !== false
}

/** 不可统计的原因（中文原话，来自后端 guard），没有则返回空串。 */
export const pointGuardReason = (point: any): string => {
  const guard = point?.guard
  if (!guard || !guard.skip) return ''
  return guard.reason || guard.hint || ''
}

/** 规范限性质：工程限 / 试运行限 / 未配置。决定能不能判合格。 */
export type LimitClass = 'engineering' | 'provisional' | 'none'

/** `GET /api/ts/devices/{id}/points` 的 point 条目字段（后端 POINT_FIELDS）。 */
export interface TsPoint {
  deviceId: string
  deviceName?: string
  paramCode: string
  propertyName?: string
  category?: string
  physicalQuantity?: string
  dataType?: string
  valueMode?: string
  semantics?: string
  aggregation?: string
  decimals?: number
  /** 可能是字符串，也可能是 `{value, candidate, confirmed}` 对象。 */
  unit?: TsUnit | string | null
  unitCandidate?: string | null
  unitSource?: string | null
  /** 规范限：未配置的点位仍为 null，null ≠ 0，不可当 0 用。 */
  lsl: number | null
  usl: number | null
  target: number | null
  limitSource?: string
  meaning?: string | null
  meaningSource?: string | null
  meaningConfirmed?: boolean
  dataQuality?: string
  usableForStatistics?: boolean
  needsLongerWindow?: boolean
  stats?: Record<string, any> | null
  // ---- 规范限性质（后端把 cc_specs 的解析结果一并带出）----
  /** 是否两侧都有限。`lsl===usl` 之类的矛盾配置会被判 false。 */
  has_spec?: boolean
  has_both_limits?: boolean
  has_target?: boolean
  limit_class?: LimitClass
  limit_class_label?: string
  /** 试运行限必须人工复核。 */
  requires_review?: boolean
  /** **只能用它决定能不能判合格**：试运行限恒为 false。 */
  acceptance_allowed?: boolean
  spec_source?: string
  spec_source_label?: string
  /** 统计可用性闸门（恒定值 / 开关量会被 skip）。 */
  guard?: {skip: boolean, code: string, reason: string, hint: string, samples?: number}
  limits?: {
    lsl: number | null
    usl: number | null
    target: number | null
    source: string
    has_spec: boolean
    has_both_limits: boolean
    has_target: boolean
  }
  spec?: Record<string, any> | null
}

export interface TsPointSummary {
  device_id?: string
  deviceId?: string
  param_count?: number
  analyzable_count?: number
  row_count?: number
  [key: string]: any
}

export interface TsDevicesResponse {
  devices: TsDevice[]
  summary: {
    device_count: number
    point_count: number
    row_count: number
  }
}

/** `GET /api/quality/overview` 返回。 */
export interface QualityOverviewDevice {
  device_id: string
  device_name: string
  kind: string
  point_count: number
  analyzable_point_count: number
  spec_configured: number
  spec_coverage: number
}

export interface QualityOverview {
  success: boolean
  line: Record<string, any>
  device_count: number
  point_count: number
  analyzable_point_count: number
  spec_configured: number
  /** 0~1；当前全库为 0（78/78 点位未配置规范限）。 */
  spec_coverage: number
  devices: QualityOverviewDevice[]
  capability_snapshot_count: number
  note?: string
}

/** 规范限记录。 */
export interface SpecRecord {
  device_id: string
  metric_field: string
  lsl?: number | null
  usl?: number | null
  target?: number | null
  enabled?: boolean
  [key: string]: any
}

/**
 * 能力指数结果（`/api/quality/capability/*`）。
 *
 * ⚠️ 后端字段带 `_value` 后缀（`cpk_value`），和 `point_profile` 里的
 * `cpk` 不是同一套命名 —— 两处都用，别混。
 *
 * ⚠️ `null ≠ 0`：不可计算时全部是 null，界面必须渲染 `—`。
 */
export interface CapabilityResult {
  success?: boolean
  device_id?: string
  param?: string
  index_type?: string
  phase?: string
  status?: string
  cp_value?: number | null
  cpk_value?: number | null
  cpu_value?: number | null
  cpl_value?: number | null
  pp_value?: number | null
  ppk_value?: number | null
  cpm_value?: number | null
  cm_value?: number | null
  cmk_value?: number | null
  mean_value?: number | null
  sigma_value?: number | null
  sigma_short?: number | null
  sigma_long?: number | null
  sigma_method?: string | null
  lsl?: number | null
  usl?: number | null
  target?: number | null
  spec_source?: string
  spec_has_spec?: boolean
  limit_class?: LimitClass
  limit_class_label?: string
  /** 试运行限恒为 false：此时任何「合格/不合格」结论都无效。 */
  acceptance_allowed?: boolean
  capability_level?: string
  sample_size?: number
  window_start?: string
  window_end?: string
  reference_only?: boolean
  suggested_limits?: Record<string, any> | null
  caveats?: string[]
  note?: string
  pipeline_info?: Record<string, any>
  /** -30d 之类的窗口在库内没数据时，后端自动回落到实际可用区间。 */
  window_fallback?: boolean
  [key: string]: any
}

/** `GET /api/quality/capability/point-profile/{dev}/{metric}` 的入参。 */
export interface PointProfileParams {
  /** 相对窗口，如 `-2h`/`-1d`/`-30d`；给了 start+stop 时以后者为准。 */
  window?: string
  start?: string
  stop?: string
  /** 直方图分箱数 2~200；不传由 Freedman-Diaconis 自动定。 */
  bins?: number
  with_series?: boolean
  series_limit?: number
  /** 逗号分隔，如 `CPK,CMK`。 */
  index_types?: string
  persist?: boolean
}

/** 点位画像里「一组指数」的块（CPK 与 CMK 各一份，σ 口径不同）。 */
export interface PointCapabilityBlock {
  cp: number | null
  cpk: number | null
  cpu: number | null
  cpl: number | null
  pp: number | null
  ppk: number | null
  ppu?: number | null
  ppl?: number | null
  cpm: number | null
  cm?: number | null
  cmk?: number | null
  mean: number | null
  sigma_short: number | null
  sigma_long: number | null
  sigma_method_short: string | null
  sigma_method_long: string | null
  /** true 表示组内 σ 不可信、已退回整体 σ（此时 Cp≈Pp、Cpk≈Ppk）。 */
  sigma_degraded: boolean
  /** `sigma_degraded` 为 true 时的中文说明，要原样展示。 */
  sigma_note: string | null
  subgroup_size?: number | null
  n_subgroups?: number | null
  n: number
  level: string
  level_label: string
  grade: string | null
  computable?: boolean | null
  caveats: string[]
  checks?: Record<string, any>
  confidence?: string | null
  /** CMK 块专有：短时窗口信息。 */
  short_term?: Record<string, any>
  status?: string
  cmk_acceptance?: number | null
  cmk_verdict?: string | null
  /** false 表示规范限不可用于判定，`cmk_verdict` 恒为 null。 */
  verdict_allowed?: boolean
}

/** 点位画像（能力 + 分布 + 控制限 + 序列），抽屉的主数据源。 */
export interface PointProfileResult {
  success?: boolean
  device_id: string
  param: string
  metric_field: string
  point?: TsPoint | null
  window: {
    start: string | null
    end: string | null
    n: number
    /** true = 请求的窗口在库内没数据，已回落到实际可用区间。 */
    window_fallback: boolean
    totalCount?: number | null
    sampled?: boolean
    sampleCoverage?: number | null
    requested?: Record<string, any>
    pipeline_info?: Record<string, any>
  }
  spec?: Record<string, any> | null
  status: string
  capability: PointCapabilityBlock | null
  capability_cmk: PointCapabilityBlock | null
  distribution?: {
    histogram: {edges: number[], counts: number[], centers: number[], bin_width: number}
    fit: {mu: number, sigma: number, pdf: number[][]}
    normality: {normal: boolean, p_value?: number, statistic?: number, method?: string}
    stats: Record<string, number | null>
  }
  control_limits?: {
    cl: number | null
    ucl: number | null
    lcl: number | null
    sigma: number | null
    kind: string | null
    label: string | null
    chart_kind: string | null
  }
  out_of_spec?: {
    count: number
    above: number
    below: number
    ratio: number | null
    lsl: number | null
    usl: number | null
  }
  suggested_limits?: Record<string, any> | null
  series?: Array<{t: number, v: number}> | null
  series_stride?: number
  notes?: string[]
}

/** 规范限覆盖率（回答「78 个点位里到底几个能算 Cp/Cpk」）。 */
export interface SpecCoverageTotals {
  point_count: number
  analyzable_count: number
  engineering_count: number
  provisional_count: number
  missing_count: number
  has_spec_count: number
  /** 0~1 */
  coverage: number
}

export interface SpecCoverageDevice extends SpecCoverageTotals {
  device_id: string
  device_name?: string
  kind?: string
}

export interface SpecCoverageResult {
  success: boolean
  devices: SpecCoverageDevice[]
  totals: SpecCoverageTotals
}

/** 「一键生成试运行规范限」预览里的一行。 */
export interface SpecBootstrapItem {
  device_id: string
  param: string
  param_name?: string
  unit: string | null
  decimals?: number
  n: number
  center: number
  /** 稳健 σ（MAD），用于派生限值。 */
  sigma: number
  sigma_method: string
  /** 经典样本标准差，仅作对比；两者差很多说明数据有尖峰/离群。 */
  sigma_classic: number
  level_shift?: boolean
  k: number
  target_cpk: number
  lsl: number | null
  usl: number | null
  target: number | null
  /** `two` / `upper` / `lower` */
  sided: string
  step?: number | null
  clamped_lsl?: number | null
  clamped_usl?: number | null
  bounds_source?: string | null
  baseline_start?: string
  baseline_end?: string
  baseline_out_ratio?: number | null
  baseline_out_above?: number
  baseline_out_below?: number
  baseline_cpk?: number | null
  baseline_cp?: number | null
  baseline_grade?: string | null
  modality?: Record<string, any> | null
  /** `multimodal` / `high_out_ratio` / `level_shift` / `physically_clamped` / `one_sided` */
  flags?: string[]
  /** 中文复核提示，要把原话展示给用户。 */
  review_hint?: string
  pipeline_info?: Record<string, any>
}

export interface SpecBootstrapPlan {
  generated_at: string
  k: number
  target_cpk: number
  min_n: number
  clamp: boolean
  window: {start: string, end: string, source: string}
  bounds_source?: string
  total: number
  analyzable: number
  items: SpecBootstrapItem[]
  skipped?: Array<Record<string, any>>
}

// ==================== 时序数据 /api/ts ====================

/** 设备清单（KPI 条、设备卡片的唯一数据源）。 */
export const getDevices = async (params: { keyword?: string, kind?: string } = {}) =>
  unwrapData<TsDevicesResponse>(await service.get<any, any>('/api/ts/devices', { params }))

/** 单设备详情：`{status, data, points, summary}`。 */
export const getDeviceDetail = (deviceId: string, live = false) =>
  service.get<any, any>(`/api/ts/devices/${encodeURIComponent(deviceId)}`, { params: { live } })

/** 设备点位清单。
 *
 * `live: true` 会用**库内实测**覆盖字典里的 `stats`。不带这个参数时 `stats` 来自
 * `dict/point_dictionary.json` —— 那是**灌库当时那份 CSV 的剖面**（本项目 = 08-01
 * 一天），拿它当时间轴末端就只能拉到那一天。
 */
export const getDevicePoints = async (
  deviceId: string,
  params: { keyword?: string, usable_only?: boolean, live?: boolean } = {},
) => {
  const body = await service.get<any, any>(
    `/api/ts/devices/${encodeURIComponent(deviceId)}/points`,
    { params },
  )
  return {
    points: unwrapList<TsPoint>(body, 'points'),
    summary: (body?.summary || {}) as TsPointSummary,
  }
}

/** 点位元信息。 */
export const getDevicePointMeta = (deviceId: string, param: string) =>
  service.get<any, any>(
    `/api/ts/devices/${encodeURIComponent(deviceId)}/points/${encodeURIComponent(param)}`,
  )

/** 原始读数。 */
export const getDeviceData = (
  deviceId: string,
  params: { start?: string, end?: string, params?: string, limit?: number } = {},
) => service.get<any, any>(`/api/ts/devices/${encodeURIComponent(deviceId)}/data`, { params })

/** 各点位最新读数。 */
export const getDeviceLatest = (
  deviceId: string,
  params: { params?: string, start?: string, end?: string } = {},
) => service.get<any, any>(`/api/ts/devices/${encodeURIComponent(deviceId)}/latest`, { params })

/** 按窗口聚合。 */
export const getDeviceAggregate = (
  deviceId: string,
  params: { start?: string, end?: string, window?: string, fn?: string, params?: string } = {},
) => service.get<any, any>(
  `/api/ts/devices/${encodeURIComponent(deviceId)}/aggregate`,
  { params },
)

/** 描述统计。 */
export const getDeviceStats = (
  deviceId: string,
  params: { start?: string, end?: string, params?: string } = {},
) => service.get<any, any>(`/api/ts/devices/${encodeURIComponent(deviceId)}/stats`, { params })

/** 样本序列（SPC 绘图用）。`profile='spc'` 时后端做冻结裁剪 + 长读数剔除。 */
export const getDeviceSamples = (
  deviceId: string,
  params: {
    param: string
    start?: string
    end?: string
    profile?: 'raw' | 'spc'
    with_values?: boolean
  },
) => service.get<any, any>(`/api/ts/devices/${encodeURIComponent(deviceId)}/samples`, { params })

/** 点位可分析性判定（guard 结论：ok / constant / all_invalid）。 */
export const getDeviceReadiness = (
  deviceId: string,
  params: { param: string, start?: string, end?: string },
) => service.get<any, any>(
  `/api/ts/devices/${encodeURIComponent(deviceId)}/readiness`,
  { params },
)

/** 产线主数据。 */
export const getLineInfo = (live = false) =>
  service.get<any, any>('/api/ts/line', { params: { live } })

/** 库内数据真实时间范围。 */
export const getDataRange = () => service.get<any, any>('/api/ts/range')

/** 时序底座配置（脱敏）。 */
export const getTsConfig = () => service.get<any, any>('/api/ts/config')

// ==================== 质量 /api/quality ====================

/** 整线质量概览（规范限覆盖率 + 能力快照）。 */
export const getQualityOverview = async () =>
  (await service.get<any, any>('/api/quality/overview')) as QualityOverview

/** 质量数据落库概况。 */
export const getQualityStorage = () => service.get<any, any>('/api/quality/storage')

/** 规范限分页列表（响应键为 `items`）。 */
export const getSpecifications = async (params: {
  device?: string
  param?: string
  enabled_only?: boolean
  keyword?: string
  page?: number
  page_size?: number
} = {}): Promise<PageResult<SpecRecord>> =>
  unwrapPage<SpecRecord>(await service.get<any, any>('/api/quality/specifications', { params }))

/** 单点位规范限（含字典回落）。 */
export const getSpecification = (deviceId: string, metricField: string, raw = false) =>
  service.get<any, any>(
    `/api/quality/specifications/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
    { params: { raw } },
  )

/** 新建规范限。 */
export const createSpecification = (data: Partial<SpecRecord>) =>
  service.post<any, any>('/api/quality/specifications', data)

/** 局部更新规范限。 */
export const updateSpecification = (
  deviceId: string,
  metricField: string,
  data: Partial<SpecRecord>,
) => service.put<any, any>(
  `/api/quality/specifications/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  data,
)

/** 删除规范限（幂等）。 */
export const deleteSpecification = (deviceId: string, metricField: string) =>
  service.delete<any, any>(
    `/api/quality/specifications/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  )

/** 规范限覆盖率：工程限 / 试运行限 / 未配置 各几个点位。 */
export const getSpecCoverage = async (device?: string): Promise<SpecCoverageResult> =>
  (await service.get<any, any>('/api/quality/specifications/coverage', {
    params: device ? {device} : {},
  })) as SpecCoverageResult

/**
 * 由实测基准派生一批**试运行**规范限。
 *
 * 默认 `dry_run=true`，只返回预览不写库；确认后传 `dry_run: false`。
 * 写出来的限值 `limitClass="provisional"`、`acceptance_allowed=false`，
 * **不得用于合格判定** —— 它只是「相对历史基准漂了多少」的尺子。
 */
export const previewSpecBootstrap = (body: {
  device_id?: string
  params?: string[]
  start?: string
  stop?: string
  k?: number
  target_cpk?: number
  min_n?: number
  clamp?: boolean
} = {}) => service.post<any, any>('/api/quality/specifications/bootstrap',
  {...body, dry_run: true})

/** 确认应用派生限（`keys` 为空则全部应用）。 */
export const applySpecBootstrap = (body: {
  device_id?: string
  params?: string[]
  start?: string
  stop?: string
  k?: number
  target_cpk?: number
  min_n?: number
  clamp?: boolean
  keys?: string[]
  actor?: string
  /** 已存在的试运行限是否覆盖（工程限永远不碰）。 */
  force?: boolean
} = {}) => service.post<any, any>('/api/quality/specifications/bootstrap',
  {...body, dry_run: false})

/** 判异规则清单（WE1-WE8 + 两级业务预警 9-12）。 */
export const getSpcRules = () => service.get<any, any>('/api/quality/spc/rules')

/** SPC 控制限（`source` 决定用历史限还是现算限）。 */
export const getSpcControlLimits = (
  deviceId: string,
  metricField: string,
  params: {
    source?: string
    chart_type?: string
    k?: number
    start?: string
    end?: string
    save?: boolean
    with_violations?: boolean
  } = {},
) => service.get<any, any>(
  `/api/quality/spc/control-limits/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  { params },
)

/** SPC 控制图数据。 */
export const getSpcChartData = (
  deviceId: string,
  metricField: string,
  params: { chart_type?: string, k?: number, start?: string, end?: string } = {},
) => service.get<any, any>(
  `/api/quality/spc/chart-data/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  { params },
)

/**
 * 现算 SPC。
 * ⚠️ 该 operation **没有请求体**，参数必须走 query（`data` 会被静默忽略）。
 */
export const calculateSpc = (
  deviceId: string,
  metricField: string,
  params: {
    chart_type?: string
    k?: number
    start?: string
    end?: string
    save?: boolean
  } = {},
) => service.post<any, any>(
  `/api/quality/spc/calculate/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  undefined,
  { params },
)

/** 控制限快照历史（响应键为 `items`）。 */
export const getSpcHistory = async (
  deviceId: string,
  metricField: string,
  params: { chart_type?: string, limit?: number } = {},
) => {
  const body = await service.get<any, any>(
    `/api/quality/spc/history/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
    { params },
  )
  return unwrapList<any>(body, 'items')
}

/** SPC 描述统计。 */
export const getSpcDescribe = (
  deviceId: string,
  metricField: string,
  params: { start?: string, end?: string } = {},
) => service.get<any, any>(
  `/api/quality/spc/describe/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  { params },
)

/** 能力指数（CPK/PPK/CMK/CM…）。`calculate=true` 时现算。 */
export const getCapabilityIndex = (
  deviceId: string,
  metricField: string,
  params: {
    index_type?: string
    phase?: string
    calculate?: boolean
    persist?: boolean
    window?: string
    start?: string
    end?: string
  } = {},
) => service.get<any, any>(
  `/api/quality/capability/index/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  { params },
)

/** 能力指数趋势。 */
export const getCapabilityTrend = (
  deviceId: string,
  metricField: string,
  params: { index_type?: string, phase?: string, start?: string, end?: string, limit?: number } = {},
) => service.get<any, any>(
  `/api/quality/capability/trend/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  { params },
)

/** 能力分布直方图。`index_type` 决定 `capability` 块回填哪个指数。 */
export const getCapabilityDistribution = (
  deviceId: string,
  metricField: string,
  params: {
    window?: string
    bins?: number
    start?: string
    end?: string
    index_type?: string
  } = {},
) => service.get<any, any>(
  `/api/quality/capability/distribution/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  { params },
)

/** 现算单点位能力指数（无请求体，参数走 query）。 */
export const calculateCapability = (
  deviceId: string,
  metricField: string,
  params: {
    index_type?: string
    phase?: string
    window?: string
    start?: string
    end?: string
    persist?: boolean
    material_batch?: string
    operator_id?: string
  } = {},
) => service.post<any, any>(
  `/api/quality/capability/calculate/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
  undefined,
  { params },
)

/** 批量计算（只针对已配置规范限的点位 —— 当前库内为 0 个）。 */
export const calculateAllCapability = (params: {
  device?: string
  index_type?: string
  phase?: string
  window?: string
  persist?: boolean
  only_configured?: boolean
  limit?: number
} = {}) => service.post<any, any>('/api/quality/capability/calculate-all', undefined, { params })

/** 能力看板（快照 + 待算清单）。 */
export const getCapabilityDashboard = (params: {
  device?: string
  index_type?: string
  phase?: string
  include_missing?: boolean
} = {}) => service.get<any, any>('/api/quality/capability/dashboard', { params })

/**
 * 点位画像：一次拿齐「指数 + 分布 + 控制限 + 序列」。
 *
 * 为什么要一次拿：Cp/Cpk、直方图、时序曲线必须用**同一批样本**算，
 * 分三次请求一旦窗口边界跨了分钟，图上的 μ 和 KPI 里的 μ 就对不上。
 */
export const getPointProfile = async (
  deviceId: string,
  metricField: string,
  params: PointProfileParams = {},
): Promise<PointProfileResult> =>
  (await service.get<any, any>(
    `/api/quality/capability/point-profile/${encodeURIComponent(deviceId)}/${encodeURIComponent(metricField)}`,
    { params },
  )) as PointProfileResult
