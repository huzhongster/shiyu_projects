<script setup lang="ts">
/**
 * RS-11 数据大屏·设计态。
 *
 * 1920×1080 逻辑画布 + 8px 吸附 + 对齐辅助线 + 撤销栈（50 步），
 * 保存走 `PUT /dashboards/{id}/canvas`，发布走 `POST /dashboards/{id}/publish`
 * 并生成免登录播放链接（SCR-01 消费）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppButton from '@/components/ui/AppButton.vue'
import { useAppStore } from '@/app/store'
import { dashboardsApi, reportApi } from '@/services/reportApi'
import type { Dashboard, ReportCatalogItem } from '@/services/reportTypes'

type WidgetType = 'KPI' | 'RANK' | 'BAR' | 'LINE' | 'PIE' | 'LIST' | 'IMAGE' | 'CLOCK' | 'VIDEO'

interface WidgetData {
  code?: string
  metric?: string
  params?: Record<string, unknown>
}

interface WidgetStyle {
  theme?: 'dark' | 'light'
  color?: string
  fontSize?: number
  background?: 'transparent' | 'translucent' | 'solid'
}

interface WidgetInteraction {
  drill?: boolean
  target?: string
  carousel?: boolean
}

interface Widget {
  key: string
  widgetType: WidgetType
  title: string
  x: number
  y: number
  w: number
  h: number
  z: number
  locked: boolean
  visible: boolean
  dataSource: WidgetData
  style: WidgetStyle
  interaction: WidgetInteraction
  refreshInterval?: number
  numberFormat?: string
}

const CANVAS_W = 1920
const CANVAS_H = 1080
const SNAP = 8
const MIN_W = 80
const MIN_H = 48
const MAX_WIDGETS = 20
const MAX_UNDO = 50
const COLORS = ['#F2681F', '#00C3E9', '#FA8C16', '#FF2D2D', '#722ED1', '#EB2F96', '#13C2C2']

const LIBRARY: { type: WidgetType; name: string; icon: string; w: number; h: number }[] = [
  { type: 'KPI', name: '数字卡', icon: '123', w: 320, h: 160 },
  { type: 'RANK', name: '进度条排行', icon: '▤', w: 480, h: 320 },
  { type: 'BAR', name: '柱状图', icon: '▮▮', w: 560, h: 320 },
  { type: 'LINE', name: '折线图', icon: '⤴', w: 560, h: 320 },
  { type: 'PIE', name: '饼图', icon: '◕', w: 400, h: 320 },
  { type: 'LIST', name: '滚动列表', icon: '☰', w: 480, h: 400 },
  { type: 'IMAGE', name: '图片 / Logo', icon: '🖼', w: 240, h: 80 },
  { type: 'CLOCK', name: '时钟天气', icon: '🕐', w: 320, h: 80 },
  { type: 'VIDEO', name: '视频流占位', icon: '▶', w: 640, h: 360 },
]

const DATA_TYPES: WidgetType[] = ['KPI', 'RANK', 'BAR', 'LINE', 'PIE', 'LIST']
const ZOOMS = [25, 50, 75, 80, 100]
const REFRESH_OPTIONS = [
  { value: 10, label: '10s' },
  { value: 30, label: '30s' },
  { value: 60, label: '1min' },
  { value: 300, label: '5min' },
  { value: 600, label: '10min' },
  { value: 1800, label: '30min' },
]
const FORMATS = ['整数', '1 位小数', '2 位小数', '百分比']
const PROPS_TABS = ['基础', '数据', '样式', '交互'] as const

const router = useRouter()
const app = useAppStore()

const loading = ref(true)
const saving = ref(false)
const boards = ref<Dashboard[]>([])
const board = ref<Dashboard | null>(null)
const name = ref('未命名方案')
const widgets = ref<Widget[]>([])
const selectedKeys = ref<string[]>([])
const zoom = ref(80)
const grid = ref(24)
const propTab = ref<(typeof PROPS_TABS)[number]>('基础')
const dirty = ref(false)
const savedAt = ref('')
const catalog = ref<ReportCatalogItem[]>([])

const undoStack = ref<string[]>([])
const redoStack = ref<string[]>([])
const previewOpen = ref(false)
const previewScale = ref(0.5)
const publishOpen = ref(false)
const revokeConfirmOpen = ref(false)
const publishing = ref(false)
const publishedUrl = ref('')
const accessMode = ref<'token' | 'login'>('token')
const expireDays = ref(30)
const carousel = ref(false)
const carouselInterval = ref(30)

const canvasWrap = ref<HTMLElement | null>(null)
const guides = reactive<{ x: number[]; y: number[] }>({ x: [], y: [] })
const spacingHint = ref('')

let uid = 0

function newKey(): string {
  uid += 1
  return `w${Date.now().toString(36)}${uid}`
}

function snap(value: number): number {
  return Math.round(value / SNAP) * SNAP
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

function num(value: unknown, fallback = 0): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

const selected = computed<Widget[]>(() =>
  widgets.value.filter((item) => selectedKeys.value.includes(item.key)),
)
const active = computed<Widget | null>(() => selected.value[0] ?? null)
const isDataWidget = computed(() => (active.value ? DATA_TYPES.includes(active.value.widgetType) : false))
const outOfBounds = computed(() =>
  widgets.value.filter((item) => item.x + item.w > CANVAS_W || item.y + item.h > CANVAS_H).length,
)
const missingSource = computed(() =>
  widgets.value.filter(
    (item) => DATA_TYPES.includes(item.widgetType) && !item.dataSource?.code,
  ).length,
)
const canPublish = computed(() => widgets.value.length > 0 && missingSource.value === 0)

// --------------------------------------------------------------- 快照 / 撤销
function snapshot(): string {
  return JSON.stringify(widgets.value)
}

function pushUndo(): void {
  undoStack.value.push(snapshot())
  if (undoStack.value.length > MAX_UNDO) undoStack.value.shift()
  redoStack.value = []
  dirty.value = true
}

function applySnapshot(text: string): void {
  try {
    const parsed = JSON.parse(text) as Widget[]
    if (Array.isArray(parsed)) {
      widgets.value = parsed
      selectedKeys.value = selectedKeys.value.filter((key) =>
        parsed.some((item) => item.key === key),
      )
    }
  } catch {
    /* 快照损坏时忽略 */
  }
}

function undo(): void {
  const previous = undoStack.value.pop()
  if (!previous) return
  redoStack.value.push(snapshot())
  applySnapshot(previous)
  dirty.value = true
}

function redo(): void {
  const next = redoStack.value.pop()
  if (!next) return
  undoStack.value.push(snapshot())
  applySnapshot(next)
  dirty.value = true
}

// --------------------------------------------------------------- 组件增删
function makeWidget(type: WidgetType, x: number, y: number): Widget {
  const preset = LIBRARY.find((item) => item.type === type)
  const size = { w: preset?.w ?? 320, h: preset?.h ?? 160 }
  const index = widgets.value.length
  return {
    key: newKey(),
    widgetType: type,
    title: preset?.name ?? '组件',
    x: clamp(snap(x), 0, CANVAS_W - size.w),
    y: clamp(snap(y), 0, CANVAS_H - size.h),
    w: size.w,
    h: size.h,
    z: index + 1,
    locked: false,
    visible: true,
    dataSource: {},
    style: { theme: 'dark', color: COLORS[0], fontSize: 40, background: 'translucent' },
    interaction: { drill: true, carousel: false },
    refreshInterval: 30,
    numberFormat: '整数',
  }
}

function addWidget(type: WidgetType, x = 64, y = 64): void {
  if (widgets.value.length >= MAX_WIDGETS) {
    app.notify('单屏最多 20 个组件', 'warning')
    return
  }
  pushUndo()
  const item = makeWidget(type, x, y)
  item.z = widgets.value.length + 1
  widgets.value.push(item)
  selectedKeys.value = [item.key]
}

function removeSelected(): void {
  if (!selectedKeys.value.length) return
  pushUndo()
  widgets.value = widgets.value.filter((item) => !selectedKeys.value.includes(item.key))
  selectedKeys.value = []
}

let clipboard: string | null = null

function copySelected(): void {
  if (!selected.value.length) return
  clipboard = JSON.stringify(selected.value)
  app.notify(`已复制 ${selected.value.length} 个组件`, 'info')
}

function pasteClipboard(): void {
  if (!clipboard) return
  try {
    const items = JSON.parse(clipboard) as Widget[]
    if (widgets.value.length + items.length > MAX_WIDGETS) {
      app.notify('单屏最多 20 个组件', 'warning')
      return
    }
    pushUndo()
    const created: string[] = []
    for (const item of items) {
      const clone: Widget = {
        ...item,
        key: newKey(),
        dataSource: { ...item.dataSource },
        style: { ...item.style },
        interaction: { ...item.interaction },
        x: clamp(snap(item.x + 16), 0, CANVAS_W - item.w),
        y: clamp(snap(item.y + 16), 0, CANVAS_H - item.h),
      }
      widgets.value.push(clone)
      created.push(clone.key)
    }
    selectedKeys.value = created
  } catch {
    /* 忽略非法剪贴板 */
  }
}

function duplicateSelected(): void {
  copySelected()
  pasteClipboard()
}

// --------------------------------------------------------------- 层级 / 锁定
function moveLayer(mode: 'top' | 'bottom' | 'up' | 'down'): void {
  const target = active.value
  if (!target) return
  pushUndo()
  const sorted = [...widgets.value].sort((a, b) => a.z - b.z)
  const index = sorted.findIndex((item) => item.key === target.key)
  if (mode === 'top') {
    target.z = (sorted[sorted.length - 1]?.z ?? 0) + 1
  } else if (mode === 'bottom') {
    target.z = (sorted[0]?.z ?? 1) - 1
  } else if (mode === 'up' && index < sorted.length - 1) {
    const above = sorted[index + 1]
    if (above) {
      const tmp = target.z
      target.z = above.z
      above.z = tmp
    }
  } else if (mode === 'down' && index > 0) {
    const below = sorted[index - 1]
    if (below) {
      const tmp = target.z
      target.z = below.z
      below.z = tmp
    }
  }
  widgets.value = [...widgets.value].sort((a, b) => a.z - b.z)
}

// --------------------------------------------------------------- 画布拖拽
interface DragState {
  mode: 'move' | 'resize'
  handle: string
  startX: number
  startY: number
  origin: { key: string; x: number; y: number; w: number; h: number }[]
}

const drag = ref<DragState | null>(null)

function canvasRect(): DOMRect | null {
  return canvasWrap.value?.querySelector<HTMLElement>('.rsd__canvas')?.getBoundingClientRect() ?? null
}

function toLogical(clientX: number, clientY: number): { x: number; y: number } {
  const rect = canvasRect()
  if (!rect) return { x: 0, y: 0 }
  return {
    x: (clientX - rect.left) / (zoom.value / 100),
    y: (clientY - rect.top) / (zoom.value / 100),
  }
}

function startDrag(event: PointerEvent, item: Widget): void {
  if ((event.target as HTMLElement).classList.contains('rsd__handle')) return
  event.preventDefault()
  if (item.locked) {
    selectedKeys.value = [item.key]
    return
  }
  if (event.shiftKey) {
    selectedKeys.value = selectedKeys.value.includes(item.key)
      ? selectedKeys.value.filter((key) => key !== item.key)
      : [...selectedKeys.value, item.key]
  } else if (!selectedKeys.value.includes(item.key)) {
    selectedKeys.value = [item.key]
  }
  pushUndo()
  drag.value = {
    mode: 'move',
    handle: '',
    startX: event.clientX,
    startY: event.clientY,
    origin: selected.value.map((entry) => ({
      key: entry.key,
      x: entry.x,
      y: entry.y,
      w: entry.w,
      h: entry.h,
    })),
  }
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
}

function startResize(event: PointerEvent, item: Widget, handle: string): void {
  if (item.locked) return
  event.preventDefault()
  event.stopPropagation()
  selectedKeys.value = [item.key]
  pushUndo()
  drag.value = {
    mode: 'resize',
    handle,
    startX: event.clientX,
    startY: event.clientY,
    origin: [{ key: item.key, x: item.x, y: item.y, w: item.w, h: item.h }],
  }
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
}

function onPointerMove(event: PointerEvent): void {
  const state = drag.value
  if (!state) return
  const scale = zoom.value / 100
  const dx = (event.clientX - state.startX) / scale
  const dy = (event.clientY - state.startY) / scale
  guides.x = []
  guides.y = []

  if (state.mode === 'move') {
    const first = state.origin[0]
    if (!first) return
    let targetX = first.x + dx
    let targetY = first.y + dy

    // 吸附到其他组件边缘 / 中线，以及画布中线
    const others = widgets.value.filter(
      (item) => !state.origin.some((entry) => entry.key === item.key),
    )
    const xCandidates: number[] = [0, CANVAS_W / 2 - first.w / 2, CANVAS_W - first.w]
    const yCandidates: number[] = [0, CANVAS_H / 2 - first.h / 2, CANVAS_H - first.h]
    for (const item of others) {
      xCandidates.push(item.x, item.x + item.w / 2 - first.w / 2, item.x + item.w)
      yCandidates.push(item.y, item.y + item.h / 2 - first.h / 2, item.y + item.h)
    }
    let hitX: number | null = null
    let hitY: number | null = null
    for (const candidate of xCandidates) {
      if (Math.abs(candidate - targetX) <= 8) {
        targetX = candidate
        hitX = candidate
        break
      }
    }
    for (const candidate of yCandidates) {
      if (Math.abs(candidate - targetY) <= 8) {
        targetY = candidate
        hitY = candidate
        break
      }
    }
    if (hitX !== null) guides.x.push(hitX + first.w / 2)
    if (hitY !== null) guides.y.push(hitY + first.h / 2)

    const baseX = first.x
    const baseY = first.y
    for (const entry of state.origin) {
      const item = widgets.value.find((row) => row.key === entry.key)
      if (!item) continue
      item.x = clamp(snap(targetX + (entry.x - baseX)), 0, CANVAS_W - item.w)
      item.y = clamp(snap(targetY + (entry.y - baseY)), 0, CANVAS_H - item.h)
    }
    spacingHint.value = `X ${Math.round(targetX)}  Y ${Math.round(targetY)}`
  } else {
    const entry = state.origin[0]
    const item = entry ? widgets.value.find((row) => row.key === entry.key) : undefined
    if (!entry || !item) return
    const handle = state.handle
    let x = entry.x
    let y = entry.y
    let w = entry.w
    let h = entry.h
    if (handle.includes('e')) w = entry.w + dx
    if (handle.includes('s')) h = entry.h + dy
    if (handle.includes('w')) {
      w = entry.w - dx
      x = entry.x + dx
    }
    if (handle.includes('n')) {
      h = entry.h - dy
      y = entry.y + dy
    }
    w = clamp(snap(w), MIN_W, CANVAS_W)
    h = clamp(snap(h), MIN_H, CANVAS_H)
    if (handle.includes('w')) x = clamp(snap(x), 0, entry.x + entry.w - MIN_W)
    if (handle.includes('n')) y = clamp(snap(y), 0, entry.y + entry.h - MIN_H)
    item.x = x
    item.y = y
    item.w = w
    item.h = h
    spacingHint.value = `${item.w} × ${item.h}`
  }
}

function onPointerUp(): void {
  if (drag.value) {
    drag.value = null
    window.setTimeout(() => {
      guides.x = []
      guides.y = []
      spacingHint.value = ''
    }, 1000)
  }
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
}

// --------------------------------------------------------------- 组件库拖入
function onLibraryDragStart(event: DragEvent, type: WidgetType): void {
  event.dataTransfer?.setData('text/x-screen-widget', type)
  if (event.dataTransfer) event.dataTransfer.effectAllowed = 'copy'
}

function onCanvasDrop(event: DragEvent): void {
  event.preventDefault()
  const type = event.dataTransfer?.getData('text/x-screen-widget') as WidgetType | ''
  if (!type || !LIBRARY.some((item) => item.type === type)) return
  const point = toLogical(event.clientX, event.clientY)
  addWidget(type, point.x, point.y)
}

// --------------------------------------------------------------- 画布级属性
function switchGrid(value: number): void {
  if (grid.value === value) return
  const ratio = value / grid.value
  pushUndo()
  grid.value = value
  for (const item of widgets.value) {
    item.x = clamp(snap(item.x * ratio), 0, CANVAS_W - item.w)
    item.y = clamp(snap(item.y), 0, CANVAS_H - item.h)
  }
  if (outOfBounds.value) {
    app.notify(`${outOfBounds.value} 个组件超出画布，请手动调整`, 'warning')
  }
}

function setZoom(value: number | 'fit'): void {
  if (value === 'fit') {
    const box = canvasWrap.value?.getBoundingClientRect()
    if (!box) return
    const ratio = Math.min((box.width - 96) / CANVAS_W, (box.height - 96) / CANVAS_H) * 100
    const nearest = ZOOMS.reduce(
      (best, item) => (Math.abs(item - ratio) < Math.abs(best - ratio) ? item : best),
      25,
    )
    zoom.value = Math.max(50, Number.isFinite(nearest) ? nearest : 25)
    return
  }
  zoom.value = value
}

// --------------------------------------------------------------- 数据源
async function loadCatalog(): Promise<void> {
  try {
    const data = await reportApi.engineCatalog()
    catalog.value = data.list ?? []
  } catch {
    catalog.value = []
  }
}

function sourceCode(widget: Widget): string {
  return widget.dataSource?.code ?? ''
}

function setSource(code: string): void {
  const target = active.value
  if (!target) return
  pushUndo()
  target.dataSource = { ...target.dataSource, code }
  const item = catalog.value.find((row) => row.code === code)
  if (item && !target.title) target.title = item.name
}

// --------------------------------------------------------------- 方案读写
function toPayload(): Record<string, unknown> {
  return {
    name: name.value.trim() || '未命名方案',
    canvasW: CANVAS_W,
    canvasH: CANVAS_H,
    grid: grid.value,
    theme: 'dark',
    refreshInterval: 30,
    widgets: widgets.value.map((item, index) => ({
      widgetType: item.widgetType,
      title: item.title,
      dataSource: item.dataSource,
      style: item.style,
      interaction: item.interaction,
      x: item.x,
      y: item.y,
      w: item.w,
      h: item.h,
      z: index + 1,
      locked: item.locked,
      visible: item.visible,
      refreshInterval: item.refreshInterval,
      numberFormat: item.numberFormat,
    })),
  }
}

function fromBoard(data: Dashboard): void {
  board.value = data
  name.value = data.name || '未命名方案'
  grid.value = num(data.grid, 24)
  widgets.value = (data.widgets ?? []).map((item, index) => ({
    key: newKey(),
    widgetType: (item.widgetType as WidgetType) || 'KPI',
    title: item.title || '组件',
    x: num(item.x),
    y: num(item.y),
    w: num(item.w, 320),
    h: num(item.h, 160),
    z: num(item.z, index + 1),
    locked: Boolean(item.locked),
    visible: item.visible !== false,
    dataSource: (item.dataSource ?? {}) as WidgetData,
    style: (item.style ?? {}) as WidgetStyle,
    interaction: (item.interaction ?? {}) as WidgetInteraction,
    refreshInterval: 30,
    numberFormat: '整数',
  }))
  selectedKeys.value = []
  undoStack.value = []
  redoStack.value = []
  dirty.value = false
  savedAt.value = data.updatedAt ? String(data.updatedAt).slice(11, 16) : ''
}

async function loadBoards(selectFirst = true): Promise<void> {
  loading.value = true
  try {
    const data = await dashboardsApi.list({ pageSize: 50 })
    boards.value = data.list ?? []
    if (selectFirst && boards.value.length) {
      const first = boards.value[0]
      if (first) await openBoard(first.id)
    }
  } catch (error) {
    app.notify(error instanceof Error ? error.message : '方案列表加载失败', 'error')
  } finally {
    loading.value = false
  }
}

async function openBoard(id: number): Promise<void> {
  try {
    const detail = await dashboardsApi.detail(id)
    fromBoard(detail)
  } catch (error) {
    app.notify(error instanceof Error ? error.message : '方案加载失败', 'error')
  }
}

async function createBoard(): Promise<Dashboard | null> {
  try {
    const created = await dashboardsApi.create({
      code: `SCREEN-${Date.now().toString(36).toUpperCase()}`,
      name: name.value.trim() || '未命名方案',
      kind: 'SCREEN',
      canvasW: CANVAS_W,
      canvasH: CANVAS_H,
      grid: grid.value,
      theme: 'dark',
      status: 'DRAFT',
    })
    boards.value = [created, ...boards.value]
    return created
  } catch (error) {
    app.notify(error instanceof Error ? error.message : '新建方案失败', 'error')
    return null
  }
}

/** 新建空白方案：清空画布并切换到新方案 */
async function createBlankBoard(): Promise<void> {
  if (dirty.value && !window.confirm('当前方案有未保存的修改，确认新建？')) return
  const created = await createBoard()
  if (!created) return
  fromBoard(created)
  app.notify('已创建大屏方案', 'success')
}

/** 确保当前编辑内容有落库载体，且不重置画布 */
async function ensureBoard(): Promise<Dashboard | null> {
  if (board.value) return board.value
  const created = await createBoard()
  if (created) board.value = created
  return created
}

async function save(): Promise<boolean> {
  if (!name.value.trim()) {
    app.notify('请填写方案名称', 'warning')
    return false
  }
  if (!widgets.value.length) {
    app.notify('请先拖入至少 1 个组件', 'warning')
    return false
  }
  if (!board.value) {
    await ensureBoard()
  }
  const current = board.value
  if (!current) return false
  saving.value = true
  try {
    const result = await dashboardsApi.saveCanvas(current.id, toPayload())
    dirty.value = false
    savedAt.value = (result.savedAt ?? '').slice(11, 16)
    app.notify('方案已保存', 'success')
    return true
  } catch (error) {
    app.notify(`保存失败：${error instanceof Error ? error.message : '请重试'}`, 'error')
    return false
  } finally {
    saving.value = false
  }
}

// --------------------------------------------------------------- 预览 / 发布
function openPreview(): void {
  if (!widgets.value.length) {
    app.notify('请先拖入组件再预览', 'warning')
    return
  }
  if (missingSource.value) {
    app.notify(`有 ${missingSource.value} 个组件未配置数据源`, 'warning')
  }
  previewScale.value = Math.min(window.innerWidth / CANVAS_W, window.innerHeight / CANVAS_H)
  previewOpen.value = true
}

function openPublish(): void {
  if (!canPublish.value) {
    app.notify(`请先为所有组件配置数据源`, 'warning')
    return
  }
  publishedUrl.value = publishedUrl.value || ''
  publishOpen.value = true
}

async function doPublish(): Promise<void> {
  if (!canPublish.value) return
  const saved = await save()
  if (!saved) return
  const target = board.value
  if (!target) return
  publishing.value = true
  try {
    const result = await dashboardsApi.publish(target.id)
    const token = result.token ?? ''
    publishedUrl.value = `${window.location.origin}/screen/SCR-01?token=${token}&access=${accessMode.value}&days=${expireDays.value}`
    app.notify('发布成功，链接已生成', 'success')
  } catch (error) {
    app.notify(`发布失败：${error instanceof Error ? error.message : '请重试'}`, 'error')
  } finally {
    publishing.value = false
  }
}

async function copyLink(): Promise<void> {
  if (!publishedUrl.value) return
  try {
    await navigator.clipboard.writeText(publishedUrl.value)
    app.notify('链接已复制，有效期已生成', 'success')
  } catch {
    app.notify('请手动复制链接', 'warning')
  }
}

async function revokeLink(): Promise<void> {
  const current = board.value
  if (!current) return
  try {
    await dashboardsApi.offline(current.id)
    publishedUrl.value = ''
    revokeConfirmOpen.value = false
    app.notify('访问链接已吊销', 'success')
  } catch (error) {
    app.notify(error instanceof Error ? error.message : '吊销失败', 'error')
  }
}

// --------------------------------------------------------------- 键盘
function isEditable(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  const tag = element.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || element.isContentEditable
}

function onKeydown(event: KeyboardEvent): void {
  if (previewOpen.value) {
    if (event.key === 'Escape') previewOpen.value = false
    return
  }
  if (event.key === 'Escape') {
    if (revokeConfirmOpen.value) {
      revokeConfirmOpen.value = false
      return
    }
    if (publishOpen.value) {
      publishOpen.value = false
      return
    }
  }
  if (isEditable(event.target)) return
  const meta = event.ctrlKey || event.metaKey
  if (meta && event.key.toLowerCase() === 'z') {
    event.preventDefault()
    if (event.shiftKey) redo()
    else undo()
    return
  }
  if (meta && event.key.toLowerCase() === 'y') {
    event.preventDefault()
    redo()
    return
  }
  if (meta && event.key.toLowerCase() === 'c') {
    event.preventDefault()
    copySelected()
    return
  }
  if (meta && event.key.toLowerCase() === 'v') {
    event.preventDefault()
    pasteClipboard()
    return
  }
  if (meta && event.key.toLowerCase() === 'd') {
    event.preventDefault()
    duplicateSelected()
    return
  }
  if (event.key === 'Delete' || event.key === 'Backspace') {
    event.preventDefault()
    removeSelected()
  }
  if (event.key === 'Escape') selectedKeys.value = []
}

function goBack(): void {
  if (dirty.value && !window.confirm('有未保存的修改，确认离开？')) return
  void router.push('/rs/RS-10')
}

watch(
  () => widgets.value.map((item) => item.key).join(','),
  () => {
    if (selectedKeys.value.length && !widgets.value.some((item) => item.key === selectedKeys.value[0])) {
      selectedKeys.value = []
    }
  },
)

onMounted(async () => {
  window.addEventListener('keydown', onKeydown)
  await Promise.all([loadBoards(), loadCatalog()])
  await nextTick()
  setZoom('fit')
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  onPointerUp()
})
</script>

<template>
  <div class="rsd">
    <!-- ① 顶部工具条 -->
    <header class="rsd__top">
      <div class="rsd__top-left">
        <button type="button" class="rsd__icon" title="返回" @click="goBack">‹</button>
        <input
          v-model="name"
          class="rsd__name"
          maxlength="40"
          placeholder="未命名方案"
          @input="dirty = true"
        />
        <select
          v-if="boards.length"
          class="rsd__board"
          :value="board?.id"
          @change="openBoard(Number(($event.target as HTMLSelectElement).value))"
        >
          <option v-for="item in boards" :key="item.id" :value="item.id">{{ item.name }}</option>
        </select>
        <AppButton size="sm" variant="text" @click="createBlankBoard">新建方案</AppButton>
      </div>
      <div class="rsd__top-mid">
        <button
          type="button"
          class="rsd__icon"
          :disabled="!undoStack.length"
          :title="undoStack.length ? '撤销' : '没有可撤销的操作'"
          @click="undo"
        >
          ↶
        </button>
        <button
          type="button"
          class="rsd__icon"
          :disabled="!redoStack.length"
          title="重做"
          @click="redo"
        >
          ↷
        </button>
        <select class="rsd__zoom" :value="zoom" @change="setZoom(Number(($event.target as HTMLSelectElement).value))">
          <option v-for="item in ZOOMS" :key="item" :value="item">{{ item }}%</option>
          <option value="fit">适应窗口</option>
        </select>
      </div>
      <div class="rsd__top-right">
        <AppButton size="sm" @click="openPreview">预览</AppButton>
        <AppButton size="sm" :loading="saving" @click="save">保存方案</AppButton>
        <AppButton size="sm" variant="primary" :disabled="!canPublish" @click="openPublish">发布</AppButton>
      </div>
    </header>

    <div class="rsd__body">
      <!-- ② 左侧组件库 -->
      <aside class="rsd__library">
        <div class="rsd__library-title">组件库</div>
        <div class="rsd__library-grid">
          <div
            v-for="item in LIBRARY"
            :key="item.type"
            class="rsd__lib-item"
            draggable="true"
            @dragstart="onLibraryDragStart($event, item.type)"
            @dblclick="addWidget(item.type)"
          >
            <span class="rsd__lib-icon">{{ item.icon }}</span>
            <span class="rsd__lib-name">{{ item.name }}</span>
          </div>
        </div>
        <p class="rsd__hint">拖拽到画布，或双击快速添加</p>
      </aside>

      <!-- ③ 画布 -->
      <section ref="canvasWrap" class="rsd__workspace">
        <div class="rsd__stage" :style="{ width: `${(CANVAS_W * zoom) / 100}px` }">
          <div class="rsd__ruler-x">
            <span v-for="tick in [0, 240, 480, 720, 960, 1200, 1440, 1680, 1920]" :key="tick" :style="{ left: `${(tick * zoom) / 100}px` }">
              {{ tick }}
            </span>
          </div>
          <div
            class="rsd__canvas"
            :class="{ 'is-dragover': false }"
            :style="{ width: `${(CANVAS_W * zoom) / 100}px`, height: `${(CANVAS_H * zoom) / 100}px` }"
            @dragover.prevent
            @drop="onCanvasDrop"
            @pointerdown.self="selectedKeys = []"
          >
            <div class="rsd__canvas-inner" :style="{ transform: `scale(${zoom / 100})`, width: `${CANVAS_W}px`, height: `${CANVAS_H}px` }">
              <div
                v-for="item in widgets"
                v-show="item.visible"
                :key="item.key"
                class="rsd__widget"
                :class="{
                  'is-selected': selectedKeys.includes(item.key),
                  'is-locked': item.locked,
                  'is-overflow': item.x + item.w > CANVAS_W || item.y + item.h > CANVAS_H,
                }"
                :style="{
                  left: `${item.x}px`,
                  top: `${item.y}px`,
                  width: `${item.w}px`,
                  height: `${item.h}px`,
                  zIndex: item.z,
                  '--w-color': item.style.color ?? '#F2681F',
                }"
                @pointerdown="startDrag($event, item)"
                @contextmenu.prevent="selectedKeys = [item.key]; removeSelected()"
              >
                <div class="rsd__widget-head">
                  <span class="rsd__widget-title">{{ item.title }}</span>
                  <span class="rsd__widget-type">{{ item.widgetType }}</span>
                </div>
                <div class="rsd__widget-body">
                  <template v-if="DATA_TYPES.includes(item.widgetType)">
                    <span v-if="!sourceCode(item)" class="rsd__widget-empty">请选择数据源</span>
                    <span v-else class="rsd__widget-source">
                      {{ catalog.find((row) => row.code === sourceCode(item))?.name ?? sourceCode(item) }}
                    </span>
                  </template>
                  <span v-else-if="item.widgetType === 'CLOCK'" class="rsd__widget-clock">
                    {{ new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) }}
                  </span>
                  <span v-else class="rsd__widget-empty">{{ item.widgetType === 'VIDEO' ? '视频流占位' : '图片占位' }}</span>
                </div>
                <template v-if="selectedKeys.includes(item.key) && !item.locked">
                  <span
                    v-for="handle in ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w']"
                    :key="handle"
                    class="rsd__handle"
                    :class="`rsd__handle--${handle}`"
                    @pointerdown="startResize($event, item, handle)"
                  />
                  <span class="rsd__bubble">{{ item.w }} × {{ item.h }}</span>
                </template>
              </div>
              <div v-for="(line, index) in guides.x" :key="`gx${index}`" class="rsd__guide rsd__guide--v" :style="{ left: `${line}px` }" />
              <div v-for="(line, index) in guides.y" :key="`gy${index}`" class="rsd__guide rsd__guide--h" :style="{ top: `${line}px` }" />
              <p v-if="!widgets.length" class="rsd__canvas-empty">从左侧拖入组件开始编排</p>
            </div>
            <span class="rsd__canvas-size">1920 × 1080</span>
            <span v-if="spacingHint" class="rsd__spacing">{{ spacingHint }}</span>
          </div>
        </div>
      </section>

      <!-- ④ 右侧属性面板 -->
      <aside class="rsd__props">
        <div class="rsd__prop-tabs">
          <button
            v-for="tab in PROPS_TABS"
            :key="tab"
            type="button"
            class="rsd__prop-tab"
            :class="{ 'is-active': propTab === tab }"
            :disabled="!active && tab !== '样式'"
            @click="propTab = tab"
          >
            {{ tab }}
          </button>
        </div>

        <div v-if="loading" class="rsd__prop-empty">加载中…</div>
        <div v-else-if="!active" class="rsd__prop-body">
          <p v-if="propTab !== '样式'" class="rsd__prop-empty">未选中组件</p>
          <template v-else>
            <div class="rsd__field"><span>画布尺寸</span><b>1920 × 1080</b></div>
            <div class="rsd__field">
              <span>栅格</span>
              <div class="rsd__seg">
                <button type="button" :class="{ 'is-active': grid === 12 }" @click="switchGrid(12)">12 栅格</button>
                <button type="button" :class="{ 'is-active': grid === 24 }" @click="switchGrid(24)">24 栅格</button>
              </div>
            </div>
            <div class="rsd__field">
              <span>底色</span>
              <div class="rsd__swatch-row">
                <span class="rsd__swatch is-active" style="background: #1A1008" title="#1A1008" />
              </div>
            </div>
            <div class="rsd__field"><span>组件数</span><b>{{ widgets.length }} / 20</b></div>
          </template>
        </div>

        <div v-else class="rsd__prop-body">
          <template v-if="propTab === '基础'">
            <div class="rsd__grid2">
              <label class="rsd__field"><span>X</span><input v-model.number="active.x" type="number" @focus="pushUndo" /></label>
              <label class="rsd__field"><span>Y</span><input v-model.number="active.y" type="number" @focus="pushUndo" /></label>
              <label class="rsd__field"><span>W</span><input v-model.number="active.w" type="number" min="80" @focus="pushUndo" /></label>
              <label class="rsd__field"><span>H</span><input v-model.number="active.h" type="number" min="48" @focus="pushUndo" /></label>
            </div>
            <div class="rsd__field">
              <span>层级</span>
              <div class="rsd__layer-btns">
                <button type="button" @click="moveLayer('top')">置顶</button>
                <button type="button" @click="moveLayer('bottom')">置底</button>
                <button type="button" @click="moveLayer('up')">上移</button>
                <button type="button" @click="moveLayer('down')">下移</button>
              </div>
            </div>
            <label class="rsd__switch-row">
              <span>锁定</span>
              <input v-model="active.locked" type="checkbox" @change="dirty = true" />
            </label>
            <label class="rsd__switch-row">
              <span>可见</span>
              <input v-model="active.visible" type="checkbox" @change="dirty = true" />
            </label>
          </template>

          <template v-else-if="propTab === '数据'">
            <label class="rsd__field rsd__field--block">
              <span>数据源</span>
              <select :value="sourceCode(active)" @change="setSource(($event.target as HTMLSelectElement).value)">
                <option value="">请选择数据源</option>
                <option v-for="item in catalog" :key="item.code" :value="item.code">{{ item.name }}</option>
              </select>
            </label>
            <label class="rsd__field rsd__field--block">
              <span>刷新间隔</span>
              <select v-model.number="active.refreshInterval" @change="dirty = true">
                <option v-for="item in REFRESH_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </label>
            <label class="rsd__field rsd__field--block">
              <span>数值格式</span>
              <select v-model="active.numberFormat" @change="dirty = true">
                <option v-for="item in FORMATS" :key="item" :value="item">{{ item }}</option>
              </select>
            </label>
            <label class="rsd__field rsd__field--block">
              <span>标题</span>
              <input v-model="active.title" maxlength="40" @input="dirty = true" />
            </label>
            <p v-if="isDataWidget && !sourceCode(active)" class="rsd__warn">未配置数据源，发布前需补齐</p>
          </template>

          <template v-else-if="propTab === '样式'">
            <div class="rsd__field">
              <span>主题</span>
              <div class="rsd__seg">
                <button type="button" :class="{ 'is-active': active.style.theme === 'dark' }" @click="active.style.theme = 'dark'; dirty = true">深色</button>
                <button type="button" :class="{ 'is-active': active.style.theme === 'light' }" @click="active.style.theme = 'light'; dirty = true">浅色</button>
              </div>
            </div>
            <div class="rsd__field rsd__field--block">
              <span>主色</span>
              <div class="rsd__swatch-row">
                <button
                  v-for="color in COLORS"
                  :key="color"
                  type="button"
                  class="rsd__swatch"
                  :class="{ 'is-active': active.style.color === color }"
                  :style="{ background: color }"
                  @click="active.style.color = color; dirty = true"
                />
              </div>
            </div>
            <label class="rsd__field rsd__field--block">
              <span>字号</span>
              <select v-model.number="active.style.fontSize" @change="dirty = true">
                <option v-for="size in [24, 32, 40, 56]" :key="size" :value="size">{{ size }}</option>
              </select>
            </label>
            <label class="rsd__field rsd__field--block">
              <span>背景</span>
              <select v-model="active.style.background" @change="dirty = true">
                <option value="transparent">透明</option>
                <option value="translucent">半透明</option>
                <option value="solid">实底</option>
              </select>
            </label>
          </template>

          <template v-else>
            <label class="rsd__switch-row">
              <span>点击下钻</span>
              <input v-model="active.interaction.drill" type="checkbox" @change="dirty = true" />
            </label>
            <label class="rsd__field rsd__field--block">
              <span>目标报表</span>
              <select v-model="active.interaction.target" :disabled="!active.interaction.drill" @change="dirty = true">
                <option value="">请选择报表</option>
                <option v-for="item in catalog" :key="item.code" :value="item.code">{{ item.name }}</option>
              </select>
            </label>
            <label class="rsd__switch-row">
              <span>轮播参与</span>
              <input v-model="active.interaction.carousel" type="checkbox" @change="dirty = true" />
            </label>
          </template>

          <div class="rsd__prop-actions">
            <AppButton size="sm" variant="danger" @click="removeSelected">删除组件</AppButton>
          </div>
        </div>
      </aside>
    </div>

    <!-- ⑤ 底部状态条 -->
    <footer class="rsd__status">
      <span>1920×1080 · {{ grid }} 栅格 · 缩放 {{ zoom }}% · 组件 {{ widgets.length }}</span>
      <span class="rsd__status-right">
        <template v-if="outOfBounds"><i class="rsd__danger">{{ outOfBounds }} 个组件超出画布</i> · </template>
        <template v-if="dirty">
          <i class="rsd__warn-text">有未保存的修改</i>
          <button type="button" class="rsd__save-link" :disabled="saving" @click="save">
            {{ saving ? '保存中' : '保存' }}
          </button>
        </template>
        <template v-else>已保存 {{ savedAt || '—' }}</template>
      </span>
    </footer>

    <!-- 预览浮层 -->
    <div v-if="previewOpen" class="rsd__preview">
      <div class="rsd__preview-stage">
        <div class="rsd__preview-canvas" :style="{ transform: `scale(${previewScale})` }">
          <div
            v-for="item in widgets"
            v-show="item.visible"
            :key="item.key"
            class="rsd__widget is-preview"
            :style="{
              left: `${item.x}px`,
              top: `${item.y}px`,
              width: `${item.w}px`,
              height: `${item.h}px`,
              zIndex: item.z,
              '--w-color': item.style.color ?? '#F2681F',
            }"
          >
            <div class="rsd__widget-head">
              <span class="rsd__widget-title">{{ item.title }}</span>
            </div>
            <div class="rsd__widget-body">
              <span v-if="!sourceCode(item)" class="rsd__widget-empty">请选择数据源</span>
              <span v-else class="rsd__widget-source">
                {{ catalog.find((row) => row.code === sourceCode(item))?.name ?? sourceCode(item) }}
              </span>
            </div>
          </div>
        </div>
      </div>
      <button type="button" class="rsd__preview-exit" @click="previewOpen = false">退出预览</button>
    </div>

    <!-- 发布弹窗 -->
    <div v-if="publishOpen" class="rsd__mask">
      <div class="rsd__dialog">
        <h3 class="rsd__dialog-title">发布大屏方案</h3>
        <div class="rsd__dialog-body">
          <div class="rsd__field rsd__field--block"><span>方案名称</span><b>{{ name }}</b></div>
          <div class="rsd__field rsd__field--block">
            <span>访问方式</span>
            <label class="rsd__radio"><input v-model="accessMode" type="radio" value="token" />免登录链接（凭 token 访问）</label>
            <label class="rsd__radio"><input v-model="accessMode" type="radio" value="login" />需登录访问</label>
          </div>
          <label class="rsd__field rsd__field--block">
            <span>有效期</span>
            <select v-model.number="expireDays">
              <option :value="1">1 天</option>
              <option :value="7">7 天</option>
              <option :value="30">30 天</option>
              <option :value="0">永久</option>
            </select>
          </label>
          <div class="rsd__field rsd__field--block">
            <span>发布后生成链接</span>
            <div class="rsd__link-row">
              <input :value="publishedUrl || '发布后生成链接'" readonly :disabled="!publishedUrl" />
              <AppButton size="sm" :disabled="!publishedUrl" @click="copyLink">复制</AppButton>
            </div>
          </div>
          <label class="rsd__switch-row">
            <span>多页轮播</span>
            <input v-model="carousel" type="checkbox" />
          </label>
          <label v-if="carousel" class="rsd__field rsd__field--block">
            <span>轮播间隔</span>
            <select v-model.number="carouselInterval">
              <option :value="15">15s</option>
              <option :value="30">30s</option>
              <option :value="60">60s</option>
            </select>
          </label>
        </div>
        <div class="rsd__dialog-foot">
          <button type="button" class="rsd__revoke" @click="revokeConfirmOpen = true">吊销链接</button>
          <div class="rsd__dialog-actions">
            <AppButton size="sm" @click="publishOpen = false">取消</AppButton>
            <AppButton size="sm" variant="primary" :loading="publishing" @click="doPublish">发布</AppButton>
          </div>
        </div>
      </div>
    </div>

    <!-- 吊销确认 -->
    <div v-if="revokeConfirmOpen" class="rsd__mask">
      <div class="rsd__dialog rsd__dialog--sm">
        <h3 class="rsd__dialog-title">吊销访问链接</h3>
        <p class="rsd__dialog-text">吊销后已投放的屏幕将无法继续加载数据，需重新发布并替换链接。</p>
        <div class="rsd__dialog-foot">
          <div class="rsd__dialog-actions">
            <AppButton size="sm" @click="revokeConfirmOpen = false">取消</AppButton>
            <AppButton size="sm" variant="danger" @click="revokeLink">确认吊销</AppButton>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.rsd {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 48px);
  background: var(--canvas);
  overflow: hidden;
}

/* ① 工具条 */
.rsd__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  height: 56px;
  flex: none;
  padding: 0 16px;
  background: var(--surface);
  border-bottom: 1px solid var(--line-strong);
}

.rsd__top-left,
.rsd__top-mid,
.rsd__top-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.rsd__icon {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: var(--r-xs);
  background: none;
  font-size: 16px;
  color: var(--text-2);
  cursor: pointer;
}

.rsd__icon:hover:not(:disabled) {
  color: var(--brand-500);
}

.rsd__icon:disabled {
  color: var(--text-3);
  cursor: not-allowed;
}

.rsd__name {
  width: 240px;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-xs);
  font-size: 13px;
  color: var(--text-1);
}

.rsd__board,
.rsd__zoom {
  height: 28px;
  padding: 0 6px;
  border: 1px solid var(--border-control);
  border-radius: var(--r-xs);
  background: var(--surface);
  font-size: 12px;
  color: var(--text-1);
}

.rsd__zoom {
  width: 96px;
}

/* ② 组件库 */
.rsd__body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.rsd__library {
  width: 240px;
  flex: none;
  padding: 16px;
  background: var(--surface);
  border-right: 1px solid var(--line-strong);
  overflow: auto;
}

.rsd__library-title {
  height: 32px;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-1);
}

.rsd__library-grid {
  display: grid;
  grid-template-columns: repeat(2, 96px);
  gap: 8px;
}

.rsd__lib-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 96px;
  height: 72px;
  border: 1px dashed transparent;
  border-radius: var(--r-xs);
  cursor: grab;
}

.rsd__lib-item:hover {
  background: var(--brand-50);
  border-color: var(--brand-500);
  color: var(--brand-500);
}

.rsd__lib-icon {
  font-size: 20px;
  color: var(--text-2);
}

.rsd__lib-name {
  font-size: 12px;
  color: var(--text-2);
}

.rsd__hint {
  margin-top: 12px;
  font-size: 12px;
  color: var(--text-3);
}

/* ③ 画布 */
.rsd__workspace {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  overflow: auto;
  background: var(--canvas);
}

.rsd__stage {
  position: relative;
  margin-top: 24px;
}

.rsd__ruler-x {
  position: absolute;
  top: -22px;
  left: 0;
  right: 0;
  height: 22px;
  font-size: 12px;
  color: var(--text-3);
}

.rsd__ruler-x span {
  position: absolute;
  transform: translateX(-50%);
}

.rsd__canvas {
  position: relative;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-xs);
  background: #140D07;
  box-shadow: var(--shadow-1);
  overflow: hidden;
}

.rsd__canvas-inner {
  position: relative;
  transform-origin: top left;
  background:
    linear-gradient(to right, rgba(255, 255, 255, 0.04) 1px, transparent 1px) 0 0 / 62px 100%,
    linear-gradient(to bottom, rgba(255, 255, 255, 0.04) 1px, transparent 1px) 0 0 / 100% 62px;
}

.rsd__canvas-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.45);
  pointer-events: none;
}

.rsd__canvas-size,
.rsd__spacing {
  position: absolute;
  top: 8px;
  font-size: 12px;
  color: var(--text-3);
}

.rsd__canvas-size {
  right: 12px;
}

.rsd__spacing {
  left: 12px;
  padding: 2px 6px;
  border-radius: var(--r-xs);
  background: #0086ff;
  color: #fff;
}

.rsd__widget {
  position: absolute;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: var(--r-xs);
  background: rgba(255, 255, 255, 0.06);
  color: #fff;
  cursor: move;
  user-select: none;
  overflow: hidden;
}

.rsd__widget.is-selected {
  border-color: #0086ff;
  box-shadow: 0 0 0 1px #0086ff inset;
}

.rsd__widget.is-locked {
  border-style: dashed;
  border-color: var(--line-strong);
  cursor: not-allowed;
}

.rsd__widget.is-overflow {
  border-color: var(--danger);
}

.rsd__widget-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.7);
}

.rsd__widget-type {
  font-size: 10px;
  letter-spacing: 0.5px;
  opacity: 0.6;
}

.rsd__widget-body {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 0;
  font-size: 14px;
  color: var(--w-color, #F2681F);
}

.rsd__widget-empty {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
}

.rsd__widget-source {
  font-size: 13px;
  opacity: 0.85;
}

.rsd__widget-clock {
  font-size: 20px;
  font-variant-numeric: tabular-nums;
}

.rsd__handle {
  position: absolute;
  width: 6px;
  height: 6px;
  background: #fff;
  border: 1px solid #0086ff;
  border-radius: 1px;
}

.rsd__handle:hover {
  width: 8px;
  height: 8px;
}

.rsd__handle--nw { left: -3px; top: -3px; cursor: nwse-resize; }
.rsd__handle--n { left: calc(50% - 3px); top: -3px; cursor: ns-resize; }
.rsd__handle--ne { right: -3px; top: -3px; cursor: nesw-resize; }
.rsd__handle--e { right: -3px; top: calc(50% - 3px); cursor: ew-resize; }
.rsd__handle--se { right: -3px; bottom: -3px; cursor: nwse-resize; }
.rsd__handle--s { left: calc(50% - 3px); bottom: -3px; cursor: ns-resize; }
.rsd__handle--sw { left: -3px; bottom: -3px; cursor: nesw-resize; }
.rsd__handle--w { left: -3px; top: calc(50% - 3px); cursor: ew-resize; }

.rsd__bubble {
  position: absolute;
  top: -24px;
  left: 50%;
  transform: translateX(-50%);
  height: 20px;
  padding: 0 6px;
  line-height: 20px;
  border-radius: var(--r-xs);
  background: #0086ff;
  color: #fff;
  font-size: 12px;
  white-space: nowrap;
}

.rsd__guide {
  position: absolute;
  background: transparent;
  border-color: #ff433a;
  border-style: dashed;
  border-width: 0;
  pointer-events: none;
  z-index: 9999;
}

.rsd__guide--v {
  top: 0;
  bottom: 0;
  border-left-width: 1px;
}

.rsd__guide--h {
  left: 0;
  right: 0;
  border-top-width: 1px;
}

/* ④ 属性面板 */
.rsd__props {
  width: 280px;
  flex: none;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border-left: 1px solid var(--line-strong);
  overflow: auto;
}

.rsd__prop-tabs {
  display: flex;
  height: 40px;
  flex: none;
  border-bottom: 1px solid var(--line-strong);
}

.rsd__prop-tab {
  flex: 1;
  border: none;
  background: none;
  font-size: 13px;
  color: var(--text-2);
  cursor: pointer;
  position: relative;
}

.rsd__prop-tab.is-active {
  color: var(--brand-500);
}

.rsd__prop-tab.is-active::after {
  content: '';
  position: absolute;
  left: 12px;
  right: 12px;
  bottom: -1px;
  height: 2px;
  background: var(--brand-500);
}

.rsd__prop-tab:disabled {
  color: var(--text-3);
  cursor: not-allowed;
}

.rsd__prop-body {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.rsd__prop-empty {
  padding: 40px 0;
  text-align: center;
  font-size: 13px;
  color: var(--text-3);
}

.rsd__field {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--text-2);
}

.rsd__field--block {
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
}

.rsd__field input,
.rsd__field select {
  width: 100%;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--border-control);
  border-radius: var(--r-xs);
  font-size: 13px;
  color: var(--text-1);
}

.rsd__field--block input,
.rsd__field--block select {
  width: 280px;
  max-width: 100%;
}

.rsd__grid2 {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}

.rsd__grid2 .rsd__field {
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
}

.rsd__layer-btns {
  display: flex;
  gap: 8px;
}

.rsd__layer-btns button {
  border: none;
  background: none;
  padding: 0;
  font-size: 12px;
  color: var(--brand-500);
  cursor: pointer;
}

.rsd__switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-2);
}

.rsd__seg {
  display: flex;
  gap: 4px;
  padding: 2px;
  background: var(--fill-2);
  border-radius: var(--r-xs);
}

.rsd__seg button {
  border: none;
  background: none;
  padding: 2px 8px;
  font-size: 12px;
  color: var(--text-2);
  border-radius: var(--r-xs);
  cursor: pointer;
}

.rsd__seg button.is-active {
  background: var(--surface);
  color: var(--text-1);
  box-shadow: var(--shadow-1);
}

.rsd__swatch-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.rsd__swatch {
  width: 20px;
  height: 20px;
  padding: 0;
  border-radius: var(--r-xs);
  border: 2px solid transparent;
  cursor: pointer;
}

.rsd__swatch.is-active {
  border-color: var(--text-1);
}

.rsd__warn {
  font-size: 12px;
  color: var(--warn);
}

.rsd__danger {
  font-style: normal;
  color: var(--danger);
}

.rsd__warn-text {
  font-style: normal;
  color: var(--warn);
}

.rsd__prop-actions {
  margin-top: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}

/* ⑤ 状态条 */
.rsd__status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 32px;
  flex: none;
  padding: 0 20px;
  font-size: 12px;
  color: var(--text-3);
  background: var(--canvas);
  border-top: 1px solid var(--line-strong);
}

.rsd__status-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.rsd__save-link {
  border: none;
  background: none;
  padding: 0;
  font-size: 12px;
  color: var(--brand-500);
  cursor: pointer;
}

/* 预览浮层 */
.rsd__preview {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #0F0A06;
}

.rsd__preview-stage {
  width: min(100vw, calc(100vh * 16 / 9));
  aspect-ratio: 16 / 9;
}

.rsd__preview-canvas {
  position: relative;
  width: 1920px;
  height: 1080px;
  transform-origin: top left;
  background: #0F0A06;
}

.rsd__widget.is-preview {
  cursor: default;
  border-color: rgba(255, 255, 255, 0.12);
}

.rsd__preview-exit {
  position: absolute;
  right: 40px;
  bottom: 40px;
  height: 40px;
  padding: 0 16px;
  border: none;
  border-radius: var(--r-xs);
  background: rgba(0, 0, 0, 0.45);
  color: #fff;
  font-size: 12px;
  cursor: pointer;
}

/* 弹窗 */
.rsd__mask {
  position: fixed;
  inset: 0;
  z-index: 4000;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.45);
}

.rsd__dialog {
  width: 560px;
  padding: 20px 24px;
  background: var(--surface);
  border-radius: var(--r-sm);
  box-shadow: var(--shadow-2);
}

.rsd__dialog--sm {
  width: 480px;
}

.rsd__dialog-title {
  margin: 0 0 16px;
  font-size: 16px;
  font-weight: 600;
  color: var(--text-1);
}

.rsd__dialog-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.rsd__dialog-text {
  margin: 0 0 20px;
  font-size: 13px;
  color: var(--text-2);
  line-height: 1.6;
}

.rsd__radio {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-1);
}

.rsd__link-row {
  display: flex;
  gap: 8px;
  align-items: center;
}

.rsd__link-row input {
  flex: 1;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--border-control);
  border-radius: var(--r-xs);
  font-size: 12px;
  color: var(--text-2);
}

.rsd__dialog-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 20px;
}

.rsd__dialog-actions {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

.rsd__revoke {
  border: none;
  background: none;
  padding: 0;
  font-size: 13px;
  color: var(--danger);
  cursor: pointer;
}
</style>
