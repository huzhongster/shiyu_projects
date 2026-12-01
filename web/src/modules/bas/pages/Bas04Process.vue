<script setup lang="ts">
/**
 * BAS-04 工序档案。
 *
 * 走 `BasCrudPage` 的配置式外壳：KPI 条 + 关键字筛选 + 表格 + 480px 抽屉。
 * 唯一需要自己做的事是**把单位下拉取回来**（`unit` 字典在主数据里），以及
 * 说明「报工权限」不在本页维护——那些字段属于角色配置，写在这里等于给了
 * 一个改了也不生效的开关。
 */
import { onMounted, ref } from 'vue'

import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import { masterOptions, processApi } from '@/services/masterDataApi'
import type { ProcessRow } from '@/services/masterDataTypes'
import { STATUS_OPTIONS } from '@/services/masterDataTypes'

import BasCrudPage from '../components/BasCrudPage.vue'
import type { CrudColumn, CrudField } from '../crud'
import { num, qtyText } from '../format'
import type { BasStatItem } from '../types'

const PRICING_LABELS: Record<string, string> = {
  PIECE: '计件',
  HOUR: '计时',
}

function yesNo(value: unknown): string {
  return num(value) === 1 ? '是' : '—'
}

const columns: CrudColumn<ProcessRow>[] = [
  { key: 'code', label: '工序编码', width: 116, mono: true },
  { key: 'name', label: '工序名称', width: 148, strong: true },
  { key: 'category', label: '分类', width: 92, text: (row) => row.category ?? '—' },
  {
    key: 'pricingType',
    label: '计薪方式',
    width: 88,
    text: (row) => PRICING_LABELS[row.pricingType ?? ''] ?? row.pricingType ?? '—',
  },
  {
    key: 'standardMinutes',
    label: '标准工时',
    width: 96,
    align: 'right',
    text: (row) => `${qtyText(row.standardMinutes)} 分`,
  },
  { key: 'defaultUnitName', label: '单位', width: 64, text: (row) => row.defaultUnitName ?? '—' },
  { key: 'requireApprove', label: '需审核', width: 68, align: 'center', text: (row) => yesNo(row.requireApprove) },
  { key: 'requireSop', label: '需 SOP', width: 68, align: 'center', text: (row) => yesNo(row.requireSop) },
  { key: 'allowOverReport', label: '可超报', width: 68, align: 'center', text: (row) => yesNo(row.allowOverReport) },
  { key: 'refCount', label: '被引用', width: 76, align: 'right', text: (row) => `${num(row.refCount)} 处` },
  { key: 'status', label: '状态', width: 74, tag: (row) => row.status },
]

const unitError = ref('')

const fields = ref<CrudField[]>([
  { key: 'code', label: '工序编码', required: true, hint: '同一租户内唯一，如 OP40' },
  { key: 'name', label: '工序名称', required: true },
  { key: 'category', label: '分类', placeholder: '如 CUT / WELD', hint: '自由文本，用于看板分组' },
  {
    key: 'pricingType',
    label: '计薪方式',
    type: 'select',
    options: [
      { value: 'PIECE', label: '计件' },
      { value: 'HOUR', label: '计时' },
    ],
    hint: '计件按报工数量 × 单价，计时按工时 × 时薪',
  },
  { key: 'standardMinutes', label: '标准工时', type: 'number', min: 0, suffix: '分钟', hint: '新建工艺路线时作为默认值' },
  { key: 'defaultUnitId', label: '计量单位', type: 'select', options: [{ value: null, label: '不指定' }] },
  {
    key: 'status',
    label: '状态',
    type: 'select',
    options: STATUS_OPTIONS.map((item) => ({ value: item.value, label: item.label })),
    initial: 'ACTIVE',
  },
  { key: 'requireApprove', label: '报工审核', type: 'checkbox', placeholder: '报工后需审核才计薪' },
  { key: 'requireSop', label: 'SOP 校验', type: 'checkbox', placeholder: '报工前必须已看 SOP' },
  { key: 'allowOverReport', label: '超量报工', type: 'checkbox', placeholder: '允许超出订单数量报工' },
  { key: 'remark', label: '备注', type: 'textarea', full: true },
])

function stats(rows: ProcessRow[], total: number): BasStatItem[] {
  return [
    { key: 'total', label: '工序总数', value: total, unit: '道', icon: 'factory', tone: 'brand' },
    { key: 'active', label: '启用中', value: rows.filter((row) => row.status === 'ACTIVE').length, unit: '道', icon: 'check' },
    {
      key: 'minutes',
      label: '标准工时合计',
      value: qtyText(rows.reduce((acc, row) => acc + num(row.standardMinutes), 0)),
      unit: '分',
      icon: 'star',
    },
    {
      key: 'refs',
      label: '被引用',
      value: rows.reduce((acc, row) => acc + num(row.refCount), 0),
      unit: '处',
      icon: 'layers',
    },
  ]
}

onMounted(async () => {
  try {
    const list = await masterOptions('unit', '', 200)
    const unitField = fields.value.find((field) => field.key === 'defaultUnitId')
    if (unitField) {
      unitField.options = [
        { value: null, label: '不指定' },
        ...list.map((item) => ({ value: item.id, label: `${item.code ?? ''} ${item.label}`.trim() })),
      ]
    }
  } catch (err) {
    unitError.value = errorMessage(err)
  }
})
</script>

<template>
  <BasCrudPage
    page-id="BAS-04"
    title="工序"
    subtitle="报工权限在角色配置里维护，本页只管工序本身的工时与计薪方式"
    noun="工序"
    :api="processApi"
    :columns="columns"
    :fields="fields"
    :stats="stats"
    search-placeholder="工序编码 / 名称"
    empty-text="还没有工序档案，先建一道序把标准工时存下来，后面建工艺路线就能直接选。"
    delete-hint="删除后工艺路线、生产任务、报工记录里的引用会一起失效；被引用时后端会拒绝删除。"
    :read-only-note="unitError ? `单位字典加载失败：${unitError}` : '报工权限（谁能报、谁能审）属于角色配置，不在本页维护。'"
    :form-width="480"
  />
</template>
