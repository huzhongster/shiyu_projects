<script setup lang="ts">
/**
 * BAS-06 不良品项。
 *
 * 不良品项是质检与报工不良的字典：删除会被后端挡下来（引用计数 > 0 时返回 40015），
 * 所以本页只要把 40015 的原文展示清楚就够了。
 */
import { defectItemApi } from '@/services/masterDataApi'
import type { DefectItemRow } from '@/services/masterDataTypes'
import { STATUS_OPTIONS } from '@/services/masterDataTypes'

import BasCrudPage from '../components/BasCrudPage.vue'
import type { CrudColumn, CrudField } from '../crud'
import { num, qtyText } from '../format'
import type { BasStatItem } from '../types'

const RESPONSIBILITY_LABELS: Record<string, string> = {
  WORKER: '操作工',
  PROCESS: '工序',
  MATERIAL: '来料',
  SUPPLIER: '供应商',
  OTHER: '其他',
}

const columns: CrudColumn<DefectItemRow>[] = [
  { key: 'code', label: '缺陷编码', width: 116, mono: true },
  { key: 'name', label: '缺陷名称', width: 148, strong: true },
  { key: 'category', label: '分类', width: 96, text: (row) => row.category ?? '—' },
  {
    key: 'responsibility',
    label: '责任归属',
    width: 96,
    text: (row) => RESPONSIBILITY_LABELS[row.responsibility ?? ''] ?? row.responsibility ?? '—',
  },
  {
    key: 'deduct',
    label: '扣款',
    width: 92,
    align: 'right',
    text: (row) => `${qtyText(row.deduct)} 元`,
  },
  { key: 'refCount', label: '被引用', width: 80, align: 'right', text: (row) => `${num(row.refCount)} 次` },
  { key: 'status', label: '状态', width: 74, tag: (row) => row.status },
]

const fields: CrudField[] = [
  { key: 'code', label: '缺陷编码', required: true, hint: '同一租户内唯一，如 DF09' },
  { key: 'name', label: '缺陷名称', required: true },
  { key: 'category', label: '分类', placeholder: '如 外观 / 尺寸', hint: '自由文本，质检录入时按它分组' },
  {
    key: 'responsibility',
    label: '责任归属',
    type: 'select',
    options: [
      { value: null, label: '不指定' },
      { value: 'WORKER', label: '操作工' },
      { value: 'PROCESS', label: '工序' },
      { value: 'MATERIAL', label: '来料' },
      { value: 'SUPPLIER', label: '供应商' },
      { value: 'OTHER', label: '其他' },
    ],
  },
  {
    key: 'deduct',
    label: '扣款金额',
    type: 'number',
    min: 0,
    step: '0.01',
    suffix: '元',
    hint: '质检判为该项时，按件扣减计件工资',
  },
  {
    key: 'status',
    label: '状态',
    type: 'select',
    options: STATUS_OPTIONS.map((item) => ({ value: item.value, label: item.label })),
    initial: 'ACTIVE',
  },
  { key: 'remark', label: '备注', type: 'textarea', full: true },
]

function stats(rows: DefectItemRow[], total: number): BasStatItem[] {
  return [
    { key: 'total', label: '缺陷项', value: total, unit: '项', icon: 'inbox', tone: 'brand' },
    { key: 'active', label: '启用中', value: rows.filter((row) => row.status === 'ACTIVE').length, unit: '项', icon: 'check' },
    {
      key: 'deduct',
      label: '平均扣款',
      value: rows.length ? qtyText(rows.reduce((acc, row) => acc + num(row.deduct), 0) / rows.length) : '0',
      unit: '元',
      icon: 'star',
    },
    {
      key: 'refs',
      label: '被引用',
      value: rows.reduce((acc, row) => acc + num(row.refCount), 0),
      unit: '次',
      icon: 'layers',
    },
  ]
}
</script>

<template>
  <BasCrudPage
    page-id="BAS-06"
    title="不良品项"
    subtitle="质检与报工不良选的就是这里的字典项"
    noun="不良品项"
    :api="defectItemApi"
    :columns="columns"
    :fields="fields"
    :stats="stats"
    search-placeholder="缺陷编码 / 名称"
    empty-text="还没有不良品项，先建几条常见缺陷（外观、尺寸、装配），质检单才选得到。"
    delete-hint="删除后质检记录与报工不良里的历史引用会保留编码但失去档案；被引用时后端会拒绝删除。"
    :form-width="480"
  />
</template>
