import { registerColumns } from '@/services/columns'
import { pageTermKeys } from '@/services/pageTermKeys'
import type {
  ActionSchema,
  DeviceKind,
  FieldSchema,
  FilterSchema,
  PageKind,
  PageSchema,
  SectionSchema,
} from '@/types/schema'

export interface PageDefinition {
  id: string
  title: string
  kind: PageKind
  module: string
  moduleLabel: string
  breadcrumbs: string[]
  device?: DeviceKind
  /** 自定义页面（非 schema 列表）需要保留左右内边距时置 true。 */
  padded?: boolean
  /** false 时隐藏内容区顶部标题（页面已经自带标题）。 */
  contentHeader?: boolean
}

const LIST_FILTERS: FilterSchema[] = [
  { key: 'keyword', label: '关键字', type: 'input', placeholder: '编号 / 名称 / 负责人' },
  {
    key: 'status', label: '状态', type: 'select', placeholder: '全部', collapsed: true,
    options: [
      { label: '草稿', value: '草稿' },
      { label: '待处理', value: '待处理' },
      { label: '执行中', value: '执行中' },
      { label: '已完成', value: '已完成' },
      { label: '已关闭', value: '已关闭' },
    ],
  },
  { key: 'createdAt', label: '创建时间', type: 'date-range', collapsed: true },
]

const REPORT_FILTERS: FilterSchema[] = [
  { key: 'date', label: '统计日期', type: 'date' },
  { key: 'keyword', label: '关键字', type: 'input', placeholder: '编号 / 名称', collapsed: true },
]

function listActions(): ActionSchema[] {
  return [
    { id: 'create', label: '新建', scope: 'page', variant: 'primary' },
    { id: 'export', label: '导出', scope: 'page', variant: 'secondary' },
    { id: 'import', label: '导入', scope: 'page', variant: 'secondary' },
    { id: 'columns', label: '列配置', scope: 'page', variant: 'secondary' },
  ]
}

function reportActions(): ActionSchema[] {
  return [
    { id: 'export', label: '导出', scope: 'page', variant: 'primary' },
    { id: 'refresh', label: '刷新', scope: 'page', variant: 'secondary' },
  ]
}

function rowActions(): ActionSchema[] {
  return [
    { id: 'view', label: '查看', scope: 'row', variant: 'text' },
    { id: 'edit', label: '编辑', scope: 'row', variant: 'text' },
    {
      id: 'delete', label: '删除', scope: 'row', variant: 'text',
      confirm: { title: '确认删除？', content: '删除后不可恢复，请谨慎操作。', danger: true },
    },
  ]
}

function fieldsFor(readonly: boolean): FieldSchema[] {
  return [
    { key: 'code', label: '编号', type: 'input', required: !readonly },
    { key: 'name', label: '名称', type: 'input', required: !readonly },
    { key: 'category', label: '分类', type: 'select', options: [{ label: '默认分类', value: '默认分类' }] },
    { key: 'owner', label: '负责人', type: 'input' },
    { key: 'quantity', label: '数量', type: 'number' },
    { key: 'createdAt', label: '创建时间', type: 'date', readonly: true },
  ].map((field) => ({ ...field, ...(readonly ? { readonly: true } : {}) })) as FieldSchema[]
}

function formSections(title: string, readonly: boolean): SectionSchema[] {
  return [
    { key: 'base', title: `${title}基础信息`, kind: 'fields', fields: fieldsFor(readonly) },
    { key: 'remark', title: '备注', kind: 'fields', fields: [{ key: 'remark', label: '备注', type: 'input' }] },
  ]
}

export function createPageSchema(definition: PageDefinition): PageSchema {
  const base = {
    id: definition.id,
    title: definition.title,
    version: 1,
    device: definition.device,
    breadcrumbs: definition.breadcrumbs,
  } as const

  switch (definition.kind) {
    case 'L':
      return {
        ...base,
        type: 'L',
        source: { key: `page:${definition.id}` },
        filters: LIST_FILTERS,
        actions: listActions(),
        table: {
          rowKey: 'id',
          selectable: true,
          showIndex: true,
          defaultPageSize: 10,
          pageSizes: [10, 20, 50, 100],
          // 列数组来自列配置状态机：列配置面板原地增删即可让表格重渲染
          columns: registerColumns(definition.id, [
            { key: 'code', title: '编号', width: 168, sortable: true, primary: true },
            { key: 'name', title: '名称', width: 180 },
            { key: 'category', title: '分类', width: 120 },
            { key: 'owner', title: '负责人', width: 112 },
            { key: 'quantity', title: '数量', type: 'number', width: 96, align: 'right' },
            { key: 'status', title: '状态', type: 'status', width: 104 },
            { key: 'createdAt', title: '创建时间', width: 156, sortable: true },
            { key: 'actions', title: '操作', type: 'actions', width: 156, align: 'right', fixed: 'right' },
          ], pageTermKeys(definition.id)),
          rowActions: rowActions(),
        },
        empty: { type: 'filtered', title: '没有符合条件的数据', description: '试试减少筛选条件，或清空后重试', actionLabel: '清空筛选' },
      }
    case 'R':
      return {
        ...base,
        type: 'R',
        source: { key: `page:${definition.id}` },
        filters: REPORT_FILTERS,
        metrics: [
          { key: 'total', label: '记录数', value: 128, unit: '条' },
          { key: 'amount', label: '合计金额', value: '¥86,420', tone: 'running' },
          { key: 'done', label: '已完成', value: 96, tone: 'done' },
          { key: 'delay', label: '异常', value: 7, tone: 'delay' },
        ],
        actions: reportActions(),
        table: {
          rowKey: 'id',
          showIndex: true,
          defaultPageSize: 20,
          pageSizes: [20, 50, 100],
          columns: registerColumns(definition.id, [
            { key: 'code', title: '编号', width: 168, sortable: true, primary: true },
            { key: 'name', title: '名称', width: 200 },
            { key: 'category', title: '分类', width: 120 },
            { key: 'quantity', title: '数量', type: 'number', width: 100, align: 'right', sortable: true },
            { key: 'amount', title: '金额', type: 'number', width: 120, align: 'right', sortable: true },
            { key: 'owner', title: '负责人', width: 112 },
            { key: 'status', title: '状态', type: 'status', width: 104 },
          ], pageTermKeys(definition.id)),
        },
        chart: { key: 'chart', title: '趋势', kind: 'chart' },
        empty: { type: 'default', title: '暂无报表数据', description: '调整统计范围后重试' },
      }
    case 'F':
      return {
        ...base,
        type: 'F',
        sections: formSections(definition.title, false),
        actions: [
          { id: 'save', label: '保存', scope: 'page', variant: 'primary' },
          { id: 'cancel', label: '取消', scope: 'page', variant: 'secondary' },
        ],
      }
    case 'D':
      return {
        ...base,
        type: 'D',
        sections: formSections(definition.title, true),
        actions: [
          { id: 'edit', label: '编辑', scope: 'page', variant: 'primary' },
          { id: 'export', label: '导出', scope: 'page', variant: 'secondary' },
        ],
      }
    case 'C':
      return {
        ...base,
        type: 'C',
        sections: [
          ...formSections(definition.title, false),
          { key: 'rules', title: '生效规则', kind: 'fields', fields: [{ key: 'enabled', label: '是否启用', type: 'select', options: [{ label: '启用', value: '启用' }, { label: '停用', value: '停用' }] }] },
        ],
        actions: [
          { id: 'save', label: '保存', scope: 'page', variant: 'primary' },
          { id: 'preview', label: '预览', scope: 'page', variant: 'secondary' },
        ],
      }
    case 'B':
      return {
        ...base,
        type: 'B',
        metrics: [
          { key: 'running', label: '进行中', value: 18, tone: 'running' },
          { key: 'done', label: '已完成', value: 64, tone: 'done' },
          { key: 'idle', label: '待处理', value: 9, tone: 'warning' },
          { key: 'delay', label: '异常', value: 3, tone: 'delay' },
        ],
        sections: [{ key: 'board', title: definition.title, kind: 'custom' }],
        actions: [{ id: 'refresh', label: '刷新', scope: 'page', variant: 'secondary' }],
      }
    case 'M':
    default:
      return {
        ...base,
        type: 'M',
        device: 'mobile',
        sections: formSections(definition.title, false),
        actions: [
          { id: 'submit', label: '提交', scope: 'page', variant: 'primary' },
          { id: 'scan', label: '扫码', scope: 'page', variant: 'secondary' },
        ],
      }
  }
}
