/**
 * 术语别名（F-BAS-004）前端入口。
 *
 * 后端 `/terms/dict` 返回 `map: {"work_order.code": "工单号"}` 扁平字典，
 * 页面渲染字段标签时统一走 `label()`，客户把「工单」改成「生产单」后整站生效。
 *
 * 词典是全局共享的**单次**请求（模块级缓存）：任意页面首次 `load()`
 * 之后其余页面直接复用；能力开关 `TERM_ALIAS` 关闭时后端返回 403，
 * 此处降级为「无别名」，不得阻塞页面渲染。
 */

import { computed, ref } from 'vue'

import { ApiError, onAuthReady } from '@/services/http'
import { termsApi } from '@/services/termApi'
import type { TermDict } from '@/services/termApi'

const dict = ref<TermDict | null>(null)
const loading = ref(false)
const error = ref('')
const disabled = ref(false)

let inflight: Promise<void> | null = null

function isFeatureDisabled(err: unknown): boolean {
  return err instanceof ApiError && (err.code === 40307 || err.code === 40302)
}

/* ---- 登录就绪后补拉 -------------------------------------------------
 * `App.vue` 在首屏 onMounted 就预热字典，此时可能还没拿到令牌，
 * 请求会被打回 401。若不补拉，`dict` 会一直是 null，别名与导出表头
 * 在本会话内全部静默失效。订阅「登录就绪」后补一次即可。
 * ------------------------------------------------------------------ */
let authSubscribed = false

function subscribeAuthRetry(): void {
  if (authSubscribed) return
  authSubscribed = true
  onAuthReady(() => {
    if (dict.value || disabled.value || loading.value) return
    void fetchDict()
  })
}

async function fetchDict(): Promise<void> {
  if (loading.value) return inflight ?? undefined
  loading.value = true
  error.value = ''
  inflight = (async () => {
    try {
      dict.value = await termsApi.dict()
      disabled.value = false
    } catch (err) {
      if (isFeatureDisabled(err)) {
        disabled.value = true
        dict.value = null
        return
      }
      error.value = err instanceof Error ? err.message : String(err)
    } finally {
      loading.value = false
      inflight = null
    }
  })()
  return inflight
}

export function useTerm() {
  /** 加载（幂等：已有字典且非强制刷新时直接返回）。 */
  async function load(force = false): Promise<void> {
    subscribeAuthRetry()
    if (!force && (dict.value || disabled.value)) return
    await fetchDict()
  }

  /**
   * 取字段展示名：`label('work_order', 'code', '单号')`。
   * 未定制时返回 `fallback`，因此调用方无需判断是否存在别名。
   */
  function label(entity: string, fieldKey: string, fallback: string): string {
    const value = dict.value?.map?.[`${entity}.${fieldKey}`]
    return value && value.trim() ? value : fallback
  }

  /** 按 `"entity.field"` 直接取值。 */
  function text(key: string, fallback: string): string {
    const value = dict.value?.map?.[key]
    return value && value.trim() ? value : fallback
  }

  /**
   * 菜单 / 页面标题取词：`menu('WO-01', '工单')`。
   * 后端 `menu.<pageId>` 键域与 `pageMeta.ts` 的页面 ID 对齐。
   */
  function menu(pageId: string, fallback: string): string {
    return text(`menu.${pageId}`, fallback)
  }

  /**
   * 打印占位符短名取词：`alias('wo_no', '工单号')`。
   * 短名表由后端 `TERM_ALIAS_KEYS` 下发，避免模板里写 `{{label:work_order.code}}`。
   */
  function alias(name: string, fallback: string): string {
    const value = dict.value?.alias?.[name]
    return value && value.trim() ? value : fallback
  }

  return {
    dict,
    loading: computed(() => loading.value),
    error: computed(() => error.value),
    disabled: computed(() => disabled.value),
    customizedCount: computed(() => dict.value?.customizedCount ?? 0),
    maxAliasLength: computed(() => dict.value?.maxAliasLength ?? 16),
    load,
    label,
    text,
    menu,
    alias,
  }
}

/* ------------------------------------------------------------------ *
 * 非组件上下文取词（列工厂、动作层、打印渲染器）
 *
 * 这些模块在组件作用域之外构造数据，不能用 `useTerm()` 的 computed 包装；
 * 直接读模块级 `dict` ref —— 只要调用点在模板渲染期间执行，
 * Vue 的响应式依赖收集依然生效，字典到达后表头会自动重渲染。
 * ------------------------------------------------------------------ */

/** 按 `"entity.field"` 取展示文案。 */
export function termText(key: string, fallback: string): string {
  const value = dict.value?.map?.[key]
  return value && value.trim() ? value : fallback
}

/** 菜单 / 页面标题取词（`menu.<pageId>` 键域）。 */
export function termMenu(pageId: string, fallback: string): string {
  return termText(`menu.${pageId}`, fallback)
}

/** 按对象 + 字段取展示文案。 */
export function termLabel(entity: string, fieldKey: string, fallback: string): string {
  return termText(`${entity}.${fieldKey}`, fallback)
}

/** 打印占位符短名取词。 */
export function termAlias(name: string, fallback: string): string {
  const value = dict.value?.alias?.[name]
  return value && value.trim() ? value : fallback
}

/* ------------------------------------------------------------------ *
 * 按**默认中文名**反查术语（导出表头用）
 *
 * 导出页的历史写法是硬编码中文表头数组（`['发生时间', '物料编码', …]`），
 * 改成 22 处 `label(entity, field)` 反而要逐列猜键，错键比硬编码更糟。
 * 这里换一条路：`/terms/dict` 的 `list` 携带每个键的 `defaultLabel`，
 * 用它建 `默认中文名 -> 术语键` 反向索引，命中即换成别名。
 * 未定制时别名 == 默认名，映射恒等，因此对现有页面零风险。
 * ------------------------------------------------------------------ */

let reverseSource: TermDict | null = null
let reverseMap = new Map<string, string[]>()

function reverseIndex(): Map<string, string[]> {
  const payload = dict.value
  if (payload === reverseSource) return reverseMap
  const next = new Map<string, string[]>()
  for (const item of payload?.list ?? []) {
    const label = (item.defaultLabel ?? '').trim()
    if (!label) continue
    const key = `${item.entity}.${item.fieldKey}`
    const bucket = next.get(label)
    if (bucket) {
      if (!bucket.includes(key)) bucket.push(key)
    } else {
      next.set(label, [key])
    }
  }
  reverseSource = payload
  reverseMap = next
  return next
}

/**
 * 按默认中文名取词：`termByLabel('工单号')`。
 *
 * 同名键（例如多个对象都有「数量」）只有在**别名一致**时才替换，
 * 否则原样返回 —— 宁可少替换，也不要让销售数量跟着报工数量一起改名。
 */
export function termByLabel(label: string, fallback?: string): string {
  const text = (label ?? '').trim()
  const base = fallback ?? label
  const payload = dict.value
  if (!text || !payload) return base
  const keys = reverseIndex().get(text)
  if (!keys || keys.length === 0) return base
  const aliasOf = (key: string): string => payload.map?.[key] ?? ''
  if (keys.length === 1) return aliasOf(keys[0] ?? '') || base
  const distinct = [...new Set(keys.map(aliasOf).filter((item) => item !== ''))]
  return distinct.length === 1 ? distinct[0] ?? base : base
}

/** 批量反查（导出表头数组）：`termLabels(['单号', '数量'])`。 */
export function termLabels(labels: string[]): string[] {
  if (!dict.value) return labels
  return labels.map((label) => termByLabel(label))
}

/** 与后端 `MENU_ENTITY` 对齐的页面/菜单键域前缀。 */
const MENU_ENTITY_KEY = 'menu'

const DATE_TAIL = /-\d{4}-\d{2}-\d{2}$/

/**
 * 导出文件名按**页面标题**取词：`库存收发明细-2026-10-31` → `库存流水-2026-10-31`。
 *
 * 只认 `menu.*` 键域（页面标题），不碰字段别名 —— 否则客户把「数量」改名成
 * 「件数」会把文件名叫作「件数」的报表一起改掉。日期后缀与扩展名原样保留。
 */
export function termFileName(fileName: string): string {
  const payload = dict.value
  if (!payload || !fileName) return fileName
  const dot = fileName.lastIndexOf('.')
  const ext = dot > 0 ? fileName.slice(dot) : ''
  let stem = dot > 0 ? fileName.slice(0, dot) : fileName
  const tail = DATE_TAIL.test(stem) ? DATE_TAIL.exec(stem)?.[0] ?? '' : ''
  if (tail) stem = stem.slice(0, -tail.length)
  const renamed = menuTitleAlias(stem)
  return `${renamed ?? stem}${tail}${ext}`
}

let menuSource: TermDict | null = null
let menuTitles = new Map<string, string>()

/** `页面默认标题 -> 别名`，仅在别名与默认名不同时收录；重名（歧义）直接跳过。 */
function menuTitleAlias(title: string): string | null {
  const payload = dict.value
  if (!payload) return null
  if (payload !== menuSource) {
    const next = new Map<string, string>()
    const clash = new Set<string>()
    for (const item of payload.list ?? []) {
      if (item.entity !== MENU_ENTITY_KEY) continue
      const label = (item.defaultLabel ?? '').trim()
      const alias = (payload.map?.[`${item.entity}.${item.fieldKey}`] ?? '').trim()
      if (!label || !alias || alias === label) continue
      if (next.has(label)) clash.add(label)
      else next.set(label, alias)
    }
    clash.forEach((label) => next.delete(label))
    menuSource = payload
    menuTitles = next
  }
  return menuTitles.get(title.trim()) ?? null
}

