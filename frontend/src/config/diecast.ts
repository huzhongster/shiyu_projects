/**
 * 华翔电池包装配线（`LINE-PACK-01`）前端常量。
 *
 * 设备/工位清单**不再写死**：真实数据的工位号会随 MES 主数据变化，统一从
 * `GET /api/ts/devices` 加载到响应式数组 `DIECAST_DEVICES`。页面可以照旧
 * `v-for` / `.find`，后端新增或改名工位后无需改前端。
 *
 * 点位一律走 `GET /api/ts/devices/{id}/points` 动态获取（元数据来自
 * `core/device_map.py`）。
 */
import { reactive } from 'vue'
import { getDevices, type TsDevice } from '@/api/diecast'

export interface DiecastDeviceMeta {
  /** MES 库里的工位编码（StationCode） */
  deviceId: string
  /** 展示名（后端 deviceName 优先，此处仅作占位兜底） */
  name: string
  /** deviceKind，对应后端字典 */
  kind: string
  /** 中文设备类型 */
  kindName: string
  /** 产线总览卡片序号，1 起 */
  order: number
  /** 一句话工艺说明 */
  note: string
  /** 该设备的点位数量（来自 `/api/ts/devices`） */
  pointCount?: number
  /** 该设备在点位目录里的采集行数 */
  rowCount?: number
}

/** 真实设备目录，由 `loadDeviceCatalog()` 填充；保持数组引用不变以兼容各页面。 */
export const DIECAST_DEVICES = reactive<DiecastDeviceMeta[]>([])

let catalogPromise: Promise<DiecastDeviceMeta[]> | null = null

const toDeviceMeta = (device: TsDevice, index: number): DiecastDeviceMeta => ({
  deviceId: device.deviceId,
  name: device.deviceName || device.deviceId,
  kind: device.deviceKind || '',
  kindName: device.deviceKindName || device.deviceKind || '工位',
  order: index + 1,
  note: `${device.pointCount ?? 0} 个采集点位`,
  pointCount: device.pointCount ?? 0,
  rowCount: device.rowCount ?? 0,
})

/**
 * 拉取设备目录并原地刷新 `DIECAST_DEVICES`。
 *
 * 同一个进程内只发一次请求（`catalogPromise` 缓存）；失败时清空缓存以便
 * 下次进入页面重试。`force=true` 用于刷新场景。
 */
export const loadDeviceCatalog = (force = false): Promise<DiecastDeviceMeta[]> => {
  if (catalogPromise && !force) return catalogPromise
  catalogPromise = getDevices()
    .then((payload) => {
      const metas = (payload.devices || []).map(toDeviceMeta)
      DIECAST_DEVICES.splice(0, DIECAST_DEVICES.length, ...metas)
      return metas
    })
    .catch((error) => {
      catalogPromise = null
      throw error
    })
  return catalogPromise
}

/** 有缓存直接用，没有就加载；页面首屏调用它即可。 */
export const ensureDeviceCatalog = async (): Promise<DiecastDeviceMeta[]> => {
  if (DIECAST_DEVICES.length) return [...DIECAST_DEVICES]
  return loadDeviceCatalog()
}

/** 产线编码与展示名（后端 `/api/ts/line` 的 lineCode / lineName）。 */
export const DIECAST_LINE = {
  code: 'LINE-PACK-01',
  name: '电池包装配线',
}

/** 班次定义（后端 `line_info()` 的 shift 配置，dayAnchorHour = 8 点换班）。 */
export const DIECAST_SHIFTS = [
  { code: 'A', name: '白班', start: '08:00', end: '20:00' },
  { code: 'B', name: '夜班', start: '20:00', end: '08:00' },
]

/** 过程能力等级色带（CPK/PPK 通用阈值）。 */
export const CAPABILITY_LEVEL_MAP: Record<string, { label: string, color: string }> = {
  excellent: { label: '优秀', color: '#10b981' },
  good: { label: '良好', color: '#3b82f6' },
  marginal: { label: '临界', color: '#f59e0b' },
  poor: { label: '不足', color: '#ef4444' },
  missing: { label: '未配置', color: '#9ca3af' },
}

/** 依据 CPK 数值取等级；`null`（规范限未配置）必须返回 `missing`，不可当 0 处理。 */
export const getCapabilityLevel = (cpk: number | null | undefined): string => {
  if (cpk === null || cpk === undefined || Number.isNaN(cpk)) return 'missing'
  if (cpk >= 1.67) return 'excellent'
  if (cpk >= 1.33) return 'good'
  if (cpk >= 1.0) return 'marginal'
  return 'poor'
}

/** 能力等级徽标颜色。 */
export const getCapabilityColor = (cpk: number | null | undefined) =>
  CAPABILITY_LEVEL_MAP[getCapabilityLevel(cpk)]?.color || CAPABILITY_LEVEL_MAP.missing.color

/** 能力指数展示：null 渲染为 `—`，绝不渲染成 `0.00`。 */
export const formatCapability = (value: number | null | undefined, digits = 2) => (
  value === null || value === undefined || Number.isNaN(value)
    ? '—'
    : Number(value).toFixed(digits)
)

/** 时间范围快捷预设，`hours` 为空表示不限。 */
export const TIME_PRESETS = [
  { label: '近 2 小时', value: '2h', hours: 2 },
  { label: '近 8 小时', value: '8h', hours: 8 },
  { label: '近 1 天', value: '1d', hours: 24 },
  { label: '近 1 周', value: '1w', hours: 24 * 7 },
  { label: '近 30 天', value: '30d', hours: 24 * 30 },
]

/** 把预设值换算成 `{start, end}`（本地时区 ISO 字符串）。 */
export const resolveTimeRange = (preset: string, now = new Date()) => {
  const found = TIME_PRESETS.find((item) => item.value === preset)
  if (!found) return { start: undefined as string | undefined, end: undefined as string | undefined }
  const start = new Date(now.getTime() - found.hours * 3600 * 1000)
  return { start: toLocalIso(start), end: toLocalIso(now) }
}

/** 后端接受 `YYYY-MM-DD HH:mm:ss`，这里做本地时区格式化。 */
export const toLocalIso = (date: Date) => {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
    + `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

/** 图表类型选项（后端 `chart_type`）。 */
export const CHART_TYPE_OPTIONS = [
  { label: '单值-移动极差 (I-MR)', value: 'individual' },
  { label: '均值-极差 (X̄-R)', value: 'xbar-r' },
]

/** 能力指数类型选项（后端 `index_type`）。 */
export const CAPABILITY_INDEX_OPTIONS = [
  { label: 'CPK', value: 'CPK' },
  { label: 'PPK', value: 'PPK' },
  { label: 'CP', value: 'CP' },
  { label: 'PP', value: 'PP' },
  { label: 'CMK', value: 'CMK' },
]

/* ------------------------------------------------------------------ *
 * 数据底座（`/dataFoundation/index`）展示用标签映射
 *
 * 点位字典里 `meaning`（中文含义）恒为 null，中文实际写在源 CSV 的
 * `property_name`（前端字段 `propertyName`）里，因此页面把它当「中文含义」
 * 展示，并统一加「未人工确认」标注。这里只做**枚举值 → 中文**的映射，
 * 不推断任何业务含义。
 * ------------------------------------------------------------------ */

/** 物理量 → 中文。未收录的值原样展示，不猜。 */
export const PHYSICAL_QUANTITY_LABEL: Record<string, string> = {
  pressure: '压力',
  velocity: '速度',
  position: '位置',
  distance: '距离',
  temperature: '温度',
  flow: '流量',
  vacuum: '真空度',
  force: '力',
  torque: '扭矩',
  current: '电流',
  voltage: '电压',
  power: '功率',
  time: '时间',
  time_duration: '时长',
  percentage: '百分比',
  ratio: '比值',
  load: '负载',
  speed: '转速',
  volume: '容积',
  mass: '质量',
  count: '计数',
  frequency: '频率',
  dimensionless: '无量纲',
}

export const physicalQuantityText = (value: string | null | undefined) =>
  (value ? PHYSICAL_QUANTITY_LABEL[value] || value : '—')

/** 取值形态 → 中文（`periodic_*` 归并成「周期上报」）。 */
export const valueModeText = (mode: string | null | undefined) => {
  const text = String(mode || '').trim()
  if (!text) return '—'
  if (text.startsWith('periodic')) return '周期上报'
  if (text === 'constant_measurement') return '恒定测量'
  if (text === 'event_driven') return '事件触发'
  // 整条序列无效时「取值形态」没有意义，交给 guard 标签表达，避免两处都写「全部无效」
  if (text === 'all_invalid') return '—'
  return text
}

/** 可分析性判定 → 中文标签 + Element Plus tag 类型。 */
export const GUARD_DISPLAY: Record<string, { label: string, type: 'success' | 'info' | 'warning' | 'danger' }> = {
  ok: { label: '可统计', type: 'success' },
  constant: { label: '恒定值', type: 'info' },
  no_variation: { label: '无变异', type: 'info' },
  insufficient: { label: '样本不足', type: 'warning' },
  binary_switch: { label: '开关量', type: 'info' },
  all_invalid: { label: '全部无效', type: 'danger' },
}

/** 依据点位 guard 取展示标签；无 guard 时回退「—」。 */
export const guardDisplay = (point: { guard?: { skip?: boolean, code?: string } }) => {
  const code = point?.guard?.code
  if (code && GUARD_DISPLAY[code]) return GUARD_DISPLAY[code]
  return point?.guard?.skip
    ? { label: '已跳过', type: 'info' as const }
    : { label: '可统计', type: 'success' as const }
}

/**
 * 数据底座的时间窗预设，**以数据末端为基准倒推**。
 *
 * 不能复用 `TIME_PRESETS` / `resolveTimeRange`：它们以 `Date.now()` 为终点。
 * 采集数据往往比当前时间旧（本项目库里是 08-01～08-10，读数是历史批次倒灌的），
 * 用「当前时间」倒推会得到空窗口。`hours = 0` 表示不限（全量）。
 */
export const DATA_FOUNDATION_PRESETS = [
  { label: '全量', hours: 0 },
  { label: '近 6 小时', hours: 6 },
  { label: '近 2 小时', hours: 2 },
  { label: '近 30 分钟', hours: 0.5 },
]

/** 数据底座图表抽稀阈值：超过该点数等步长抽稀后再交给 ECharts。 */
export const TREND_MAX_POINTS = 8000

/** 前端板块（`/realtimedata` 内的 5 个入口，顺序即卡片顺序）。 */
export const REALTIMEDATA_ITEMS = [
  {
    id: 'overview',
    name: '产线总览',
    nameKey: 'realtimedata.item.q8',
    desc: '工位状态、点位规模与规范限覆盖率',
    img: 'm4.svg',
  },
  {
    id: 'equipment',
    name: '设备管理',
    nameKey: 'realtimedata.item.m2',
    desc: '设备清单、点位数与采集行数',
    img: 'm2.svg',
  },
  {
    id: 'processControl',
    name: '过程控制',
    nameKey: 'realtimedata.item.q3',
    desc: '规范限配置、SPC 控制图与过程能力（CPK/PPK）',
    img: 'q3.svg',
  },
  {
    id: 'qualityInspection',
    name: '质量检测',
    nameKey: 'realtimedata.item.q1',
    desc: '点位可分析性判定与能力计算结论',
    img: 'q1.svg',
  },
  {
    // 这张卡片展示 OEE 三要素、损失与停机来源；报警表为空时整值会带
    // 「代理/推断」标记，不能当成实测 OEE。
    id: 'oee',
    name: 'OEE 与停机',
    nameKey: 'realtimedata.item.oee',
    desc: '三要素就绪度、六大损失与停机分析（可用率 / 性能率 / 质量率）',
    img: 'oee.svg',
  },
]
