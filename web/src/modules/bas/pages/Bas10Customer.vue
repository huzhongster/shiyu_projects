<script setup lang="ts">
/**
 * BAS-10 客户档案。
 *
 * 与供应商页对称：编码 / 联系人 / 电话 / 地址 / 信用额度 + 已关联订单数。
 * 被销售订单引用时后端拒绝删除，此时抽屉里给一条跳去销售订单的入口。
 */
import { customerApi } from '@/services/masterDataApi'
import type { CustomerRow } from '@/services/masterDataTypes'
import { STATUS_OPTIONS } from '@/services/masterDataTypes'

import BasCrudPage from '../components/BasCrudPage.vue'
import type { CrudColumn, CrudField } from '../crud'
import { num, qtyText } from '../format'
import type { BasStatItem } from '../types'

const columns: CrudColumn<CustomerRow>[] = [
  { key: 'code', label: '客户编码', width: 116, mono: true },
  { key: 'name', label: '客户名称', width: 176, strong: true },
  { key: 'contact', label: '联系人', width: 96, text: (row) => row.contact ?? '—' },
  { key: 'phone', label: '联系电话', width: 128, text: (row) => row.phone ?? '—' },
  { key: 'address', label: '地址', width: 220, text: (row) => row.address ?? '—' },
  {
    key: 'creditLimit',
    label: '信用额度',
    width: 108,
    align: 'right',
    text: (row) => `${qtyText(row.creditLimit)} 元`,
  },
  { key: 'orderCount', label: '订单数', width: 80, align: 'right', text: (row) => `${num(row.orderCount)} 单` },
  { key: 'status', label: '状态', width: 74, tag: (row) => row.status },
]

const fields: CrudField[] = [
  { key: 'code', label: '客户编码', required: true, hint: '同一租户内唯一，如 C007' },
  { key: 'name', label: '客户名称', required: true },
  { key: 'contact', label: '联系人', placeholder: '选填' },
  { key: 'phone', label: '联系电话', placeholder: '选填' },
  { key: 'address', label: '地址', full: true, placeholder: '选填' },
  {
    key: 'creditLimit',
    label: '信用额度',
    type: 'number',
    min: 0,
    step: '0.01',
    suffix: '元',
    hint: '下单时的信用校验上限，0 表示不限制',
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

/** 被销售订单引用时的跳转入口。 */
const refLink = {
  label: '查看销售订单 →',
  path: (row: CustomerRow): string => `/sal/SAL-01?partnerId=${row.id}`,
}

function stats(rows: CustomerRow[], total: number): BasStatItem[] {
  return [
    { key: 'total', label: '客户数', value: total, unit: '家', icon: 'user', tone: 'brand' },
    { key: 'active', label: '启用中', value: rows.filter((row) => row.status === 'ACTIVE').length, unit: '家', icon: 'check' },
    {
      key: 'orders',
      label: '已关联订单',
      value: rows.reduce((acc, row) => acc + num(row.orderCount), 0),
      unit: '单',
      icon: 'clipboard',
    },
    {
      key: 'credit',
      label: '信用额度合计',
      value: qtyText(rows.reduce((acc, row) => acc + num(row.creditLimit), 0)),
      unit: '元',
      icon: 'star',
    },
  ]
}
</script>

<template>
  <BasCrudPage
    page-id="BAS-10"
    title="客户档案"
    subtitle="销售订单选择客户、价目表匹配客户都读这张表"
    noun="客户"
    :api="customerApi"
    :columns="columns"
    :fields="fields"
    :stats="stats"
    search-placeholder="客户编码 / 名称 / 联系人"
    empty-text="还没有客户档案，先建一家客户，销售订单才下得出去。"
    delete-hint="删除后该客户的历史销售订单会失去档案；被订单引用时后端会拒绝删除。"
    :ref-link="refLink"
    :form-width="480"
  />
</template>
