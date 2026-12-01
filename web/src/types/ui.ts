export type ControlSize = 'sm' | 'md' | 'lg'
export type ButtonVariant = 'primary' | 'secondary' | 'text' | 'danger'
export type StatusTone = 'running' | 'idle' | 'done' | 'delay' | 'warning' | 'neutral'
export type SelectValue = string | number

export interface SelectOption<T extends SelectValue = SelectValue> {
  label: string
  value: T
  disabled?: boolean
}

export interface TabItem<T extends string = string> {
  key: T
  label: string
  count?: number
  disabled?: boolean
}

export type TableCellType = 'text' | 'number' | 'status' | 'tag' | 'process' | 'actions'
export type TableAlign = 'left' | 'center' | 'right'

export interface TableColumn<Row extends Record<string, unknown> = Record<string, unknown>> {
  key: string
  title: string
  type?: TableCellType
  width?: number | string
  minWidth?: number
  align?: TableAlign
  fixed?: 'left' | 'right'
  sortable?: boolean
  primary?: boolean
  emptyValue?: string
  format?: (value: unknown, row: Row) => string
}

export interface PageResult<Row> {
  rows: Row[]
  total: number
}

export interface PageQuery {
  page: number
  pageSize: number
  filters: Record<string, unknown>
  sort?: {
    key: string
    order: 'asc' | 'desc'
  }
}
