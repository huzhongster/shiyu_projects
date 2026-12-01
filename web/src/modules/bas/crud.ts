/**
 * 标准 CRUD 基础数据页的配置描述。
 *
 * BAS-04 / BAS-06 / BAS-10 / BAS-11 这四个页面长得一模一样：KPI 条 + 关键字筛选 +
 * 表格 + 抽屉表单，差别只在「有哪些列、表单有哪些字段」。与其复制四份 500 行的
 * SFC，不如把「长什么样」写成配置，由 `BasCrudPage.vue` 统一渲染。
 *
 * 刻意保持得很窄：只有输入控件的种类（文本框 / 数字 / 下拉 / 多行 / 勾选 / 日期），
 * 没有表达式和联动 DSL。出现联动的字段用 `visible` 这种纯函数表达，出现特殊渲染
 * 就用 `text` / `tag` 回调，写不出来就说明那个页面该单独手写（BAS-07 / BAS-08
 * 就是这种情况，所以它们没有走这套配置）。
 */
import type { BasStatItem } from './types'

export type CrudFieldType = 'text' | 'number' | 'date' | 'select' | 'textarea' | 'checkbox'

export interface CrudOption {
  value: string | number | null
  label: string
}

/** 表单字段描述。 */
export interface CrudField {
  key: string
  label: string
  type?: CrudFieldType
  required?: boolean
  hint?: string
  placeholder?: string
  /** 占满整行（备注、地址这类长文本） */
  full?: boolean
  min?: number
  step?: number | string
  /** 数字框后面的单位后缀，纯文案 */
  suffix?: string
  options?: CrudOption[]
  /** 新建时的初始值 */
  initial?: string | number | boolean
  /** 条件显示：不满足时既不渲染，也不进提交载荷 */
  visible?: (values: Record<string, string | boolean>) => boolean
}

/** 表格列描述。 */
export interface CrudColumn<TRow> {
  key: string
  label: string
  width?: number
  align?: 'left' | 'center' | 'right'
  /** 自定义单元格文本，默认取 `row[key]` */
  text?: (row: TRow) => string
  /** 该列用状态标签渲染，返回枚举码 */
  tag?: (row: TRow) => string | null
  /** 等宽字体（编码列） */
  mono?: boolean
  strong?: boolean
}

/** 页面级配置，由各页面组装后交给 `BasCrudPage`。 */
export interface CrudPageConfig<TRow> {
  pageId: string
  title: string
  subtitle: string
  /** 量词：`工序` / `客户` …，用于抽屉标题与提示文案 */
  noun: string
  searchPlaceholder: string
  emptyText: string
  columns: CrudColumn<TRow>[]
  fields: CrudField[]
  stats?: (rows: TRow[], total: number) => BasStatItem[]
  /** 删除确认抽屉里的补充说明 */
  deleteHint?: string
  /** 被引用无法删除时，给一条跳去业务单据的链接 */
  refLink?: { label: string; path: (row: TRow) => string }
  formWidth?: 400 | 480 | 640
}
