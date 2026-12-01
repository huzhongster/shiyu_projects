import type { ListPageSchema } from '@/types/schema'

const wo01Schema: ListPageSchema = {
  id: 'WO-01',
  title: '工单列表',
  type: 'L',
  version: 1,
  device: 'web',
  breadcrumbs: ['生产管理', '工单'],
  source: { key: 'wo.list' },
  filters: [
    { key: 'code', label: '工单编号', type: 'input', placeholder: '请输入工单编号' },
    { key: 'productCode', label: '产品编号', type: 'input', placeholder: '请输入产品编号' },
    { key: 'productName', label: '产品名称', type: 'input', placeholder: '请输入产品名称' },
    {
      key: 'status', label: '状态', type: 'select', placeholder: '请选择状态', collapsed: true,
      options: [
        { label: '草稿', value: '草稿' },
        { label: '执行中', value: '执行中' },
        { label: '已结束', value: '已结束' },
        { label: '已取消', value: '已取消' },
      ],
    },
    {
      key: 'delayed', label: '是否延期', type: 'select', placeholder: '全部', collapsed: true,
      options: [
        { label: '仅延期', value: 'yes' },
        { label: '不延期', value: 'no' },
      ],
    },
    { key: 'customer', label: '客户', type: 'input', placeholder: '请输入客户', collapsed: true },
    { key: 'creator', label: '创建人', type: 'input', placeholder: '请输入创建人', collapsed: true },
    { key: 'plannedStart', label: '计划开始时间', type: 'date-range', collapsed: true },
    { key: 'plannedEnd', label: '计划结束时间', type: 'date-range', collapsed: true },
  ],
  actions: [
    { id: 'create', label: '创建工单', scope: 'page', variant: 'primary', to: '/wo/WO-02' },
    { id: 'batch-start', label: '批量开始', scope: 'bulk', variant: 'secondary' },
    { id: 'export', label: '导出', scope: 'page', variant: 'secondary' },
    { id: 'import', label: '导入', scope: 'page', variant: 'secondary' },
    { id: 'columns', label: '列配置', scope: 'page', variant: 'secondary' },
  ],
  table: {
    rowKey: 'id',
    selectable: true,
    showIndex: true,
    defaultPageSize: 10,
    pageSizes: [10, 20, 50, 100],
    alertKey: 'delayed',
    columns: [
      { key: 'code', title: '工单编号', width: 176, sortable: true, primary: true },
      { key: 'productCode', title: '产品编号', width: 112 },
      { key: 'productName', title: '产品名称', width: 160 },
      { key: 'specification', title: '产品规格', width: 140 },
      { key: 'processes', title: '生产进度', type: 'process', width: 'auto', minWidth: 280 },
      { key: 'unit', title: '单位', width: 60 },
      { key: 'status', title: '状态', type: 'status', width: 96, sortable: true },
      { key: 'plannedStart', title: '计划开始时间', width: 156, sortable: true },
      { key: 'plannedEnd', title: '计划结束时间', width: 156, sortable: true },
      { key: 'actions', title: '操作', type: 'actions', width: 188, align: 'right', fixed: 'right' },
    ],
    rowActions: [
      { id: 'view', label: '查看', scope: 'row', variant: 'text' },
      { id: 'start', label: '开始', scope: 'row', variant: 'text' },
      { id: 'copy', label: '复制', scope: 'row', variant: 'text' },
      { id: 'print', label: '打印', scope: 'row', variant: 'text' },
    ],
  },
  empty: {
    type: 'filtered',
    title: '没有符合条件的工单',
    description: '试试减少筛选条件，或清空后重试',
    actionLabel: '清空筛选',
  },
}

export default wo01Schema
