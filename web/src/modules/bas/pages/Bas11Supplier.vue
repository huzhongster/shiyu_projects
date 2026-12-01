<script setup lang="ts">
/**
 * BAS-11 供应商档案。
 *
 * 与客户页对称，但没有信用额度（那是销售侧的概念），换成已关联采购单数。
 */
import { supplierApi } from '@/services/masterDataApi'
import type { SupplierRow } from '@/services/masterDataTypes'
import { STATUS_OPTIONS } from '@/services/masterDataTypes'

import BasCrudPage from '../components/BasCrudPage.vue'
import type { CrudColumn, CrudField } from '../crud'
import { num } from '../format'
import type { BasStatItem } from '../types'

const columns: CrudColumn<SupplierRow>[] = [
  { key: 'code', label: '供应商编码', width: 124, mono: true },
  { key: 'name', label: '供应商名称', width: 184, strong: true },
  { key: 'contact', label: '联系人', width: 96, text: (row) => row.contact ?? '—' },
  { key: 'phone', label: '联系电话', width: 128, text: (row) => row.phone ?? '—' },
  { key: 'address', label: '地址', width: 240, text: (row) => row.address ?? '—' },
  { key: 'orderCount', label: '采购单数', width: 88, align: 'right', text: (row) => `${num(row.orderCount)} 单` },
  { key: 'status', label: '状态', width: 74, tag: (row) => row.status },
]

const fields: CrudField[] = [
  { key: 'code', label: '供应商编码', required: true, hint: '同一租户内唯一，如 S008' },
  { key: 'name', label: '供应商名称', required: true },
  { key: 'contact', label: '联系人', placeholder: '选填' },
  { key: 'phone', label: '联系电话', placeholder: '选填' },
  { key: 'address', label: '地址', full: true, placeholder: '选填' },
  {
    key: 'status',
    label: '状态',
    type: 'select',
    options: STATUS_OPTIONS.map((item) => ({ value: item.value, label: item.label })),
    initial: 'ACTIVE',
  },
  { key: 'remark', label: '备注', type: 'textarea', full: true },
]

/** 被采购订单引用时的跳转入口。 */
const refLink = {
  label: '查看采购订单 →',
  path: (row: SupplierRow): string => `/pur/PUR-01?partnerId=${row.id}`,
}

function stats(rows: SupplierRow[], total: number): BasStatItem[] {
  return [
    { key: 'total', label: '供应商数', value: total, unit: '家', icon: 'truck', tone: 'brand' },
    { key: 'active', label: '启用中', value: rows.filter((row) => row.status === 'ACTIVE').length, unit: '家', icon: 'check' },
    {
      key: 'orders',
      label: '已关联采购单',
      value: rows.reduce((acc, row) => acc + num(row.orderCount), 0),
      unit: '单',
      icon: 'clipboard',
    },
    {
      key: 'withContact',
      label: '填了联系人',
      value: rows.filter((row) => Boolean(row.contact)).length,
      unit: '家',
      icon: 'user',
    },
  ]
}
</script>

<template>
  <BasCrudPage
    page-id="BAS-11"
    title="供应商档案"
    subtitle="采购订单选供应商、采购价目表匹配供应商都读这张表"
    noun="供应商"
    :api="supplierApi"
    :columns="columns"
    :fields="fields"
    :stats="stats"
    search-placeholder="供应商编码 / 名称 / 联系人"
    empty-text="还没有供应商档案，先建一家，采购单才下得出去。"
    delete-hint="删除后该供应商的历史采购单会失去档案；被采购单引用时后端会拒绝删除。"
    :ref-link="refLink"
    :form-width="480"
  />
</template>
