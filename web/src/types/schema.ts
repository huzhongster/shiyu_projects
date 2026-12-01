import type { ButtonVariant, ControlSize, SelectOption, StatusTone, TableColumn } from './ui'

export type PageKind = 'L' | 'F' | 'D' | 'C' | 'B' | 'R' | 'M'
export type DeviceKind = 'web' | 'mobile' | 'pda' | 'kiosk' | 'screen'
export type FilterType = 'input' | 'select' | 'date' | 'date-range'

export interface FilterSchema {
  key: string
  label: string
  type: FilterType
  placeholder?: string
  options?: SelectOption[]
  defaultValue?: unknown
  collapsed?: boolean
}

export interface ActionSchema {
  id: string
  label: string
  scope: 'page' | 'row' | 'bulk'
  variant?: ButtonVariant
  size?: ControlSize
  icon?: 'plus' | 'search' | 'download' | 'upload' | 'settings'
  disabled?: boolean
  hidden?: boolean
  to?: string
  confirm?: {
    title: string
    content: string
    danger?: boolean
  }
}

export interface MetricSchema {
  key: string
  label: string
  value: string | number
  unit?: string
  tone?: StatusTone
}

export interface EmptySchema {
  type?: 'default' | 'filtered' | 'forbidden' | 'error'
  title?: string
  description?: string
  actionId?: string
  actionLabel?: string
}

export interface TableSchema<Row extends Record<string, unknown> = Record<string, unknown>> {
  rowKey: keyof Row & string
  columns: TableColumn<Row>[]
  selectable?: boolean
  showIndex?: boolean
  defaultPageSize?: 10 | 20 | 50 | 100
  pageSizes?: Array<10 | 20 | 50 | 100>
  rowActions?: ActionSchema[]
  alertKey?: string
}

export interface DataSourceSchema {
  key: string
  initialFilters?: Record<string, unknown>
}

export interface FieldSchema {
  key: string
  label: string
  value?: unknown
  type?: 'text' | 'input' | 'select' | 'number' | 'date'
  required?: boolean
  readonly?: boolean
  options?: SelectOption[]
  span?: 1 | 2
}

export interface SectionSchema {
  key: string
  title: string
  kind: 'fields' | 'table' | 'custom' | 'chart' | 'rail'
  fields?: FieldSchema[]
  table?: TableSchema
  collapsible?: boolean
}

interface PageSchemaBase {
  id: string
  title: string
  type: PageKind
  version: number
  device?: DeviceKind
  breadcrumbs?: string[]
  source?: DataSourceSchema
  filters?: FilterSchema[]
  actions?: ActionSchema[]
  metrics?: MetricSchema[]
  sections?: SectionSchema[]
  empty?: EmptySchema
}

export interface ListPageSchema<Row extends Record<string, unknown> = Record<string, unknown>> extends PageSchemaBase {
  type: 'L'
  table: TableSchema<Row>
}

export interface ReportPageSchema<Row extends Record<string, unknown> = Record<string, unknown>> extends PageSchemaBase {
  type: 'R'
  table: TableSchema<Row>
  chart?: SectionSchema
}

export interface FormPageSchema extends PageSchemaBase {
  type: 'F'
  sections: SectionSchema[]
}

export interface DetailPageSchema extends PageSchemaBase {
  type: 'D'
  sections: SectionSchema[]
}

export interface ConfigPageSchema extends PageSchemaBase {
  type: 'C'
  sections: SectionSchema[]
}

export interface BoardPageSchema extends PageSchemaBase {
  type: 'B'
}

export interface MobilePageSchema extends PageSchemaBase {
  type: 'M'
  device: 'mobile' | 'pda'
}

export type PageSchema<Row extends Record<string, unknown> = Record<string, unknown>> =
  | ListPageSchema<Row>
  | ReportPageSchema<Row>
  | FormPageSchema
  | DetailPageSchema
  | ConfigPageSchema
  | BoardPageSchema
  | MobilePageSchema

export type PageSchemaLoader = () => Promise<PageSchema | { default: PageSchema }>
