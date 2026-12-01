/**
 * `/api/v1/meta/*` —— 实体元数据（系统字段 + 自定义字段 + 布局）的唯一客户端。
 *
 * 页面不再自己猜「这个实体有哪些字段」：表单渲染、列表动态列、必填校验
 * 全部以 `EntityMeta.fields` 为准。元数据随字段定义变化，因此带**内存缓存**
 * 并在字段定义变更后调用 `invalidateMeta()` 主动失效。
 */

import { http } from './http'

/** 自定义字段类型，与后端 `cf_registry.FIELD_TYPES` 一一对应。 */
export type MetaFieldType = 'TEXT' | 'NUMBER' | 'MONEY' | 'DATE' | 'SELECT' | 'MULTI' | 'BOOL'

export type MetaFieldSource = 'system' | 'custom'

export interface MetaFieldOption {
  value: string | number
  label?: string
}

export interface MetaField {
  /** 前端使用的数据键：系统字段是 camelCase，自定义字段是原始 `field_key`。 */
  key: string
  /** 系统字段对应的物理列；自定义字段为 `null`。 */
  column?: string | null
  /** 仅自定义字段：原始 `field_key`（等于 `key`，便于后端回写）。 */
  fieldKey?: string
  label: string
  type: MetaFieldType
  source: MetaFieldSource
  required: boolean
  readOnly: boolean
  hidden: boolean
  options?: MetaFieldOption[] | null
  defaultValue?: unknown
  sortNo?: number
  reportable?: boolean
  searchable?: boolean
  layer?: string | null
  layerLabel?: string | null
}

export interface EntityMeta {
  entity: string
  label: string
  /** 主键列名，列表/详情用它定位记录，默认 `id`。 */
  keyColumn: string
  fields: MetaField[]
  /** 可提交的自定义字段键（原始 `field_key` 列表）。 */
  customFieldKeys: string[]
  /** 表单布局分组（`form_layout` 行），无配置时为空数组。 */
  groups: unknown[]
  /** 版本指纹：`字段数-布局数-hash`，用于判断是否需要重新拉取。 */
  version: string
}

export interface EntityCatalogItem {
  entity: string
  label: string
  /** 该实体支持的字段类型（后端 `cf_registry.FIELD_TYPES` 的子集）。 */
  fields: MetaFieldType[]
}

const cache = new Map<string, Promise<EntityMeta>>()

/** 取某实体的元数据（带缓存）；失败不写缓存，下次调用会重试。 */
export function getEntityMeta(entity: string, options: { force?: boolean } = {}): Promise<EntityMeta> {
  const key = String(entity ?? '').trim()
  if (!key) return Promise.reject(new Error('缺少实体标识'))
  const cached = cache.get(key)
  if (cached && !options.force) return cached
  const task = http
    .get<EntityMeta>(`/meta/${encodeURIComponent(key)}`)
    .catch((error) => {
      cache.delete(key)
      throw error
    })
  cache.set(key, task)
  return task
}

/** 清空元数据缓存：字段定义增删改之后必须调用，否则前端继续按旧字段渲染。 */
export function invalidateMeta(entity?: string): void {
  if (entity) cache.delete(String(entity))
  else cache.clear()
}

/** 可扩展实体目录（建字段时选「业务对象」用）。 */
export async function getEntities(): Promise<EntityCatalogItem[]> {
  const data = await http.get<{ list: EntityCatalogItem[] }>('/meta/entities')
  return data.list ?? []
}

let catalogTask: Promise<EntityCatalogItem[]> | null = null

/** 带缓存的实体目录；失败不缓存，下次调用重试。 */
export function entityCatalog(): Promise<EntityCatalogItem[]> {
  if (!catalogTask) {
    catalogTask = getEntities().catch((error) => {
      catalogTask = null
      throw error
    })
  }
  return catalogTask
}

/** 清空实体目录缓存（新建实体后调用）。 */
export function invalidateCatalog(): void {
  catalogTask = null
}

/**
 * 把接口路径风格的资源名（`work-orders` / `products`）归一成实体名候选。
 *
 * 不猜业务含义，只做 kebab→snake + 去复数：命中不了实体目录就返回 null，
 * 调用方回退到原来的列驱动表单。
 */
function entityCandidates(resource: string): string[] {
  const snake = String(resource ?? '')
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, '_')
  if (!snake) return []
  const out = [snake]
  if (snake.endsWith('ies')) out.push(`${snake.slice(0, -3)}y`)
  if (snake.endsWith('ses')) out.push(snake.slice(0, -2))
  if (snake.endsWith('s')) out.push(snake.slice(0, -1))
  return out
}

/**
 * 资源名 → 可扩展实体名（如 `work-orders` → `work_order`）。
 * 命中不了就返回 null。
 */
export async function resolveEntity(resource: string): Promise<string | null> {
  const candidates = entityCandidates(resource)
  if (candidates.length === 0) return null
  try {
    const catalog = await entityCatalog()
    const known = new Set(catalog.map((item) => item.entity))
    return candidates.find((name) => known.has(name)) ?? null
  } catch {
    return null
  }
}

/** 自定义字段（已按 sortNo 排序，过滤掉隐藏字段）。 */
export function customFieldsOf(meta: EntityMeta | null | undefined): MetaField[] {
  if (!meta) return []
  return meta.fields
    .filter((field) => field.source === 'custom' && !field.hidden)
    .sort((a, b) => (a.sortNo ?? 0) - (b.sortNo ?? 0))
}

/** 可作为列表列 / 报表列的自定义字段。 */
export function reportableFieldsOf(meta: EntityMeta | null | undefined): MetaField[] {
  return customFieldsOf(meta).filter((field) => field.reportable !== false)
}

/** 列表动态列的键前缀：避免与系统字段同名（如自定义字段 `priority`）。 */
export const CUSTOM_COLUMN_PREFIX = 'cf_'

/** 自定义字段名 → 列表列键。 */
export function customColumnKey(fieldKey: string): string {
  return `${CUSTOM_COLUMN_PREFIX}${fieldKey}`
}

function boolText(value: unknown): string {
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'number') return value !== 0 ? '是' : '否'
  const text = String(value ?? '').trim().toLowerCase()
  return ['1', 'true', 'yes', '是', 'y', 't'].includes(text) ? '是' : '否'
}

/**
 * 把一个自定义字段值格式化成可展示/可导出的纯文本。
 *
 * 空值统一返回空串（由调用方决定显示 `-` 还是隐藏），列表、CSV、只读详情共用一份规则，
 * 避免各页面各写一套（以前 `SELECT` 有人显示 value 有人显示 label）。
 */
export function formatMetaValue(field: MetaField | null | undefined, value: unknown): string {
  if (!field || value === null || value === undefined || value === '') return ''
  if (field.type === 'BOOL') return boolText(value)
  if (field.type === 'MULTI') {
    return (Array.isArray(value) ? value : [value]).map((item) => String(item)).join('、')
  }
  if (field.type === 'DATE') return String(value).slice(0, 10)
  if (field.type === 'SELECT') {
    const text = String(value)
    const hit = (field.options ?? []).find((option) => String(option.value) === text)
    return String(hit?.label ?? text)
  }
  return String(value)
}

export const metaApi = {
  getEntityMeta,
  getEntities,
  entityCatalog,
  invalidateCatalog,
  resolveEntity,
  invalidateMeta,
  customFieldsOf,
  reportableFieldsOf,
  customColumnKey,
  formatMetaValue,
}
