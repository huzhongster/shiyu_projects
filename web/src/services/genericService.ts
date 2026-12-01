import { mockPage } from './mockClient'
import type { PageQuery, PageResult } from '@/types/ui'

export interface GenericRow extends Record<string, unknown> {
  id: string
  code: string
  name: string
  category: string
  owner: string
  status: string
  quantity: number
  amount: number
  createdAt: string
  updatedAt: string
}

const names = ['标准任务', '工序记录', '库存流水', '质检单', '配置项', '绩效条目', '异常处理', '基础档案']
const categories = ['生产', '库存', '质量', '配置', '人事']
const owners = ['张伟', '李娜', '王强', '刘敏', '陈静']
const statuses = ['草稿', '待处理', '执行中', '已完成', '已关闭']

const rows: GenericRow[] = Array.from({ length: 36 }, (_, index) => {
  const sequence = String(index + 1).padStart(4, '0')
  const day = String(1 + (index % 28)).padStart(2, '0')
  return {
    id: `gen-${sequence}`,
    code: `GEN2026${sequence}`,
    name: `${names[index % names.length] ?? '业务数据'}${sequence}`,
    category: categories[index % categories.length] ?? '生产',
    owner: owners[index % owners.length] ?? '张伟',
    status: statuses[index % statuses.length] ?? '草稿',
    quantity: (index + 1) * 12,
    amount: (index + 1) * 365,
    createdAt: `2026-10-${day} 09:30`,
    updatedAt: `2026-10-${day} 17:20`,
  }
})

function matches(row: GenericRow, keyword: string): boolean {
  if (!keyword) return true
  const value = keyword.trim().toLowerCase()
  return [row.code, row.name, row.category, row.owner, row.status]
    .some((field) => field.toLowerCase().includes(value))
}

export async function fetchGenericRows(query: PageQuery): Promise<PageResult<GenericRow>> {
  const keyword = String(query.filters.keyword ?? '')
  const status = String(query.filters.status ?? '')
  const filtered = rows.filter((row) => {
    if (!matches(row, keyword)) return false
    if (status && row.status !== status) return false
    return true
  })
  if (query.sort) {
    const { key, order } = query.sort
    const direction = order === 'asc' ? 1 : -1
    filtered.sort((left, right) => String(left[key as keyof GenericRow] ?? '').localeCompare(String(right[key as keyof GenericRow] ?? '')) * direction)
  }
  return mockPage(filtered, query)
}
