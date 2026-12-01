/**
 * CFG 模块共用的枚举与文案常量。
 *
 * `ENTITY` 与后端 `custom_fields.entity` / `layouts.entity` / `validate_rules.entity`
 * 等字段的取值保持一致（下划线小写）。
 */

import type { SelectOption } from '@/types/ui'
import type { EntityCatalogItem } from '@/services/metaApi'
import type { CfgIconName } from './components/icons'

export interface EntityGroup {
  label: string
  options: SelectOption[]
}

/**
 * 可配置业务实体分组（**兜底清单**）。
 *
 * 真实清单以 `GET /api/v1/meta/entities`（后端 `cf_registry.ENTITY_MODELS`）为准，
 * 这里的取值必须与之保持一致：`work_order_task`（不是 `task`）、`sys_user`（不是 `user`）。
 * 仅当目录接口失败/未返回时用它撑住界面。
 */
export const ENTITY_GROUPS: EntityGroup[] = [
  {
    label: '产品与物料',
    options: [
      { label: '产品', value: 'product' },
      { label: '客户', value: 'customer' },
      { label: '供应商', value: 'supplier' },
    ],
  },
  {
    label: '生产',
    options: [
      { label: '生产工单', value: 'work_order' },
      { label: '工序任务', value: 'work_order_task' },
      { label: '报工记录', value: 'work_report' },
    ],
  },
  {
    label: '单据',
    options: [
      { label: '库存单据', value: 'stock_order' },
      { label: '采购订单', value: 'purchase_order' },
      { label: '销售订单', value: 'sales_order' },
    ],
  },
  {
    label: '人员',
    options: [{ label: '用户', value: 'sys_user' }],
  },
]

/**
 * 把后端实体目录合并进固定分组。
 *
 * 目录决定「有哪些实体、中文名叫什么」，常量只决定分栏顺序与标题；目录里多出来的
 * 实体落到「其他实体」，目录里没有的自动隐去（避免下拉出现后端不支持的编码）。
 */
export function groupEntities(catalog: EntityCatalogItem[]): EntityGroup[] {
  if (catalog.length === 0) return ENTITY_GROUPS
  const labels = new Map(catalog.map((item) => [item.entity, item.label]))
  const used = new Set<string>()
  const groups = ENTITY_GROUPS.map((group) => ({
    label: group.label,
    options: group.options
      .filter((option) => labels.has(String(option.value)))
      .map((option) => {
        used.add(String(option.value))
        return { value: option.value, label: labels.get(String(option.value)) ?? option.label }
      }),
  })).filter((group) => group.options.length > 0)
  const extra = catalog
    .filter((item) => !used.has(item.entity))
    .map((item) => ({ value: item.entity, label: item.label }))
  if (extra.length > 0) groups.push({ label: '其他实体', options: extra })
  return groups
}

export const ENTITY_OPTIONS: SelectOption[] = ENTITY_GROUPS.flatMap((group) => group.options)

const ENTITY_LABELS: Record<string, string> = ENTITY_OPTIONS.reduce<Record<string, string>>((acc, option) => {
  acc[String(option.value)] = option.label
  return acc
}, {})

/** 把 `work_order` 显示成「生产工单」。 */
export function entityLabel(value: unknown): string {
  const key = String(value ?? '')
  return ENTITY_LABELS[key] ?? key ?? '-'
}

/** 业务实体 → 列表图标，用于配置中心左栏的图标方块。 */
export const ENTITY_ICON_MAP: Record<string, CfgIconName> = {
  product: 'box',
  customer: 'user',
  supplier: 'truck',
  work_order: 'factory',
  task: 'clipboard',
  work_report: 'file',
  stock_order: 'inbox',
  purchase_order: 'inbox',
  sales_order: 'tag',
  user: 'user',
}

/** 取实体对应图标，未收录时回退到通用盒子图标。 */
export function entityIcon(value: unknown): CfgIconName {
  return ENTITY_ICON_MAP[String(value ?? '')] ?? 'box'
}

export const FIELD_TYPE_OPTIONS: SelectOption[] = [
  { label: '单行文本', value: 'TEXT' },
  { label: '数字', value: 'NUMBER' },
  { label: '日期', value: 'DATE' },
  { label: '单选', value: 'SELECT' },
  { label: '多选', value: 'MULTI' },
  { label: '开关', value: 'BOOL' },
]

const FIELD_TYPE_LABELS: Record<string, string> = FIELD_TYPE_OPTIONS.reduce<Record<string, string>>((acc, option) => {
  acc[String(option.value)] = option.label
  return acc
}, {})

export function fieldTypeLabel(value: unknown): string {
  const key = String(value ?? '')
  return FIELD_TYPE_LABELS[key] ?? key ?? '-'
}

/** 需要维护 options 的字段类型。 */
export function needsOptions(fieldType: string): boolean {
  return fieldType === 'SELECT' || fieldType === 'MULTI'
}

export const LAYOUT_SCENE_OPTIONS: SelectOption[] = [
  { label: '表单', value: 'FORM' },
  { label: '详情', value: 'DETAIL' },
  { label: '列表', value: 'LIST' },
]

export const DATE_PATTERN_OPTIONS: SelectOption[] = [
  { label: '无日期段', value: '' },
  { label: 'yyyyMMdd（20261028）', value: 'yyyyMMdd' },
  { label: 'yyyyMM（202610）', value: 'yyyyMM' },
  { label: 'yyyy（2026）', value: 'yyyy' },
  { label: 'yyMMdd（261028）', value: 'yyMMdd' },
]

export const RESET_CYCLE_OPTIONS: SelectOption[] = [
  { label: '按天重置', value: 'DAY' },
  { label: '按月重置', value: 'MONTH' },
  { label: '按年重置', value: 'YEAR' },
  { label: '不重置', value: 'NONE' },
]

export const TRIGGER_OPTIONS: SelectOption[] = [
  { label: '保存时', value: 'SAVE' },
  { label: '提交时', value: 'SUBMIT' },
  { label: '审核时', value: 'APPROVE' },
]

export const RULE_LEVEL_OPTIONS: SelectOption[] = [
  { label: '阻断（ERROR）', value: 'ERROR' },
  { label: '警告（WARN）', value: 'WARN' },
]

export const PAPER_OPTIONS: SelectOption[] = [
  { label: 'A4', value: 'A4' },
  { label: 'A5', value: 'A5' },
  { label: '标签 40×30', value: '40x30' },
  { label: '标签 60×40', value: '60x40' },
]

/** 打印模板绑定的单据类型（后端 entity 为自由文本，此处给常用值）。 */
export const PRINT_ENTITY_OPTIONS: SelectOption[] = [
  { label: '工单流转卡', value: 'work_order_card' },
  { label: '工单标签', value: 'work_order_label' },
  { label: '报工单', value: 'work_report' },
  { label: '库存单据', value: 'stock_order' },
  { label: '销售订单', value: 'sales_order' },
]

export const EVENT_NAME_OPTIONS: SelectOption[] = [
  { label: '创建工单', value: 'work_order.created' },
  { label: '工单完工', value: 'work_order.finished' },
  { label: '报工提交', value: 'work_report.created' },
  { label: '质检不合格', value: 'inspection.rejected' },
  { label: '库存预警', value: 'stock.low' },
]

export const EVENT_ACTION_OPTIONS: SelectOption[] = [
  { label: '调用 Webhook', value: 'WEBHOOK' },
  { label: '发送通知', value: 'SEND_NOTIFICATION' },
  { label: '生成库存单据', value: 'CREATE_STOCK_ORDER' },
  { label: '生成工单', value: 'CREATE_WORK_ORDER' },
  { label: '更新字段', value: 'UPDATE_FIELD' },
  { label: '登记不良品', value: 'CREATE_DEFECT' },
]

const EVENT_ACTION_LABELS: Record<string, string> = EVENT_ACTION_OPTIONS.reduce<Record<string, string>>(
  (acc, option) => {
    acc[String(option.value)] = option.label
    return acc
  },
  {},
)

export function eventActionLabel(value: unknown): string {
  const key = String(value ?? '')
  return EVENT_ACTION_LABELS[key] ?? key ?? '-'
}

export const EVENT_RESULT_OPTIONS: SelectOption[] = [
  { label: 'QUEUED', value: 'QUEUED' },
  { label: 'SUCCESS', value: 'SUCCESS' },
  { label: 'FAILED', value: 'FAILED' },
  { label: 'SKIPPED', value: 'SKIPPED' },
]

/** 移动端首页卡片类型（后端 `fields` 数组元素）。 */
export const MOBILE_CARD_OPTIONS: SelectOption[] = [
  { label: '待报工', value: 'TO_REPORT' },
  { label: '今日可用', value: 'AVAILABLE' },
  { label: '我今日的活', value: 'MY_TODAY' },
  { label: '我的工资', value: 'MY_WAGE' },
  { label: '公告', value: 'NOTICE' },
  { label: '作业指导书', value: 'SOP' },
]

const MOBILE_CARD_LABELS: Record<string, string> = MOBILE_CARD_OPTIONS.reduce<Record<string, string>>((acc, option) => {
  acc[String(option.value)] = option.label
  return acc
}, {})

export function mobileCardLabel(value: unknown): string {
  const key = String(value ?? '')
  return MOBILE_CARD_LABELS[key] ?? key ?? '-'
}

export const VIEW_SORT_ORDER_OPTIONS: SelectOption[] = [
  { label: '升序', value: 'asc' },
  { label: '降序', value: 'desc' },
]

export const COLUMN_TYPE_OPTIONS: SelectOption[] = [
  { label: '文本', value: 'text' },
  { label: '数字', value: 'number' },
  { label: '日期', value: 'date' },
  { label: '状态', value: 'status' },
]

/** 是否启用 → 中文标签。 */
export function enabledLabel(value: unknown): string {
  return value === false ? '已停用' : '已启用'
}
