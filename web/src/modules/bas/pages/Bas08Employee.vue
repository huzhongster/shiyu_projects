<script setup lang="ts">
/**
 * BAS-08 员工档案。
 *
 * 走 `BasCrudPage` 的配置式外壳：KPI 条 + 关键字筛选 + 表格 + 640px 抽屉。
 * 本页真正的逻辑只有两块：
 *
 * 1. **计薪方式联动**：计件看方案、计时看时薪、混合两者都要。用 `CrudField.visible`
 *    按当前草稿值动态显示，避免给计件工填一个永远不生效的时薪。
 * 2. **部门 / 班组 / 方案三个下拉**：部门与班组在主数据里没有 `/options` 实体，
 *    只能各自取列表再拍平；方案走 `paySchemeApi.options`。
 */
import { onMounted, ref } from 'vue'

import { employeeApi, paySchemeApi } from '@/services/masterDataApi'
import type { EmployeeRow } from '@/services/masterDataTypes'
import {
  EMPLOYEE_PAY_TYPE_LABELS,
  STATUS_OPTIONS,
} from '@/services/masterDataTypes'
import { deptsApi, teamsApi } from '@/services/sysApi'

import BasCrudPage from '../components/BasCrudPage.vue'
import type { CrudColumn, CrudField } from '../crud'
import { dateOnly, num, qtyText } from '../format'
import type { BasStatItem } from '../types'

const PAY_TYPE_OPTIONS = Object.entries(EMPLOYEE_PAY_TYPE_LABELS).map(([value, label]) => ({
  value,
  label,
}))

function payText(row: EmployeeRow): string {
  return EMPLOYEE_PAY_TYPE_LABELS[row.payType ?? ''] ?? row.payType ?? '—'
}

/** 计件看方案、计时看时薪，混合两个都显示。 */
function payDetail(row: EmployeeRow): string {
  const parts: string[] = []
  if (row.payType !== 'TIME' && row.paySchemeName) parts.push(row.paySchemeName)
  if (row.payType !== 'PIECE' && num(row.hourlyRate) > 0) {
    parts.push(`${qtyText(row.hourlyRate)} 元/时`)
  }
  return parts.join(' · ') || '—'
}

const columns: CrudColumn<EmployeeRow>[] = [
  { key: 'employeeNo', label: '工号', width: 96, mono: true },
  { key: 'name', label: '姓名', width: 100, strong: true },
  { key: 'deptName', label: '部门', width: 120, text: (row) => row.deptName ?? '—' },
  { key: 'teamName', label: '班组', width: 110, text: (row) => row.teamName ?? '—' },
  { key: 'position', label: '岗位', width: 110, text: (row) => row.position ?? '—' },
  { key: 'payType', label: '计薪方式', width: 92, text: payText },
  { key: 'pay', label: '计薪依据', width: 190, text: payDetail },
  { key: 'entryDate', label: '入职日期', width: 106, text: (row) => dateOnly(row.entryDate) },
  { key: 'status', label: '状态', width: 74, tag: (row) => row.status },
]

const fields = ref<CrudField[]>([
  { key: 'employeeNo', label: '工号', required: true, hint: '同一租户内唯一，如 E004' },
  { key: 'name', label: '姓名', required: true },
  { key: 'phone', label: '手机号', placeholder: '选填' },
  {
    key: 'payType',
    label: '计薪方式',
    type: 'select',
    options: PAY_TYPE_OPTIONS,
    initial: 'PIECE',
    hint: '计件看方案、计时看时薪、混合两者都看',
  },
  { key: 'deptId', label: '所属部门', type: 'select', options: [], hint: '留空表示未分配' },
  { key: 'teamId', label: '所属班组', type: 'select', options: [], hint: '留空表示未分组' },
  { key: 'position', label: '岗位', placeholder: '如 操作工 / 质检员' },
  {
    key: 'paySchemeId',
    label: '计件方案',
    type: 'select',
    options: [],
    visible: (values) => values.payType !== 'TIME',
    hint: '留空则按默认方案计件',
  },
  {
    key: 'hourlyRate',
    label: '时薪',
    type: 'number',
    min: 0,
    step: '0.01',
    suffix: '元/时',
    visible: (values) => values.payType !== 'PIECE',
    hint: '计时 / 混合员工按这个标准计薪',
  },
  { key: 'entryDate', label: '入职日期', type: 'date' },
  {
    key: 'status',
    label: '状态',
    type: 'select',
    options: STATUS_OPTIONS.map((item) => ({ value: item.value, label: item.label })),
    initial: 'ACTIVE',
  },
  { key: 'remark', label: '备注', type: 'textarea', full: true },
])

const optionError = ref('')

function fillField(
  key: string,
  list: Array<{ id: number; label: string; code?: string | null }>,
  blankLabel: string,
): void {
  const field = fields.value.find((item) => item.key === key)
  if (!field) return
  field.options = [
    { value: null, label: blankLabel },
    ...list.map((item) => ({
      value: item.id,
      label: `${item.code ?? ''} ${item.label}`.trim(),
    })),
  ]
}

onMounted(async () => {
  const [depts, teams, schemes] = await Promise.allSettled([
    deptsApi.tree(),
    teamsApi.list({ page: 1, pageSize: 200 }),
    paySchemeApi.options('', 200),
  ])

  if (depts.status === 'fulfilled') {
    // 部门是树，抽屉里只要能选到任意层级，拍平即可
    const flat: Array<{ id: number; label: string; code?: string | null }> = []
    const walk = (nodes: Array<{ id: number; name: string; code?: string; children?: unknown[] }>): void => {
      for (const node of nodes) {
        flat.push({ id: node.id, label: node.name, code: node.code ?? null })
        if (Array.isArray(node.children)) walk(node.children as never)
      }
    }
    walk(depts.value)
    fillField('deptId', flat, '不分配部门')
  }
  if (teams.status === 'fulfilled') {
    fillField(
      'teamId',
      teams.value.list.map((team) => ({ id: team.id, label: team.name, code: team.code })),
      '不分配班组',
    )
  }
  if (schemes.status === 'fulfilled') {
    fillField('paySchemeId', schemes.value, '跟随默认方案')
  }

  if (
    depts.status === 'rejected' ||
    teams.status === 'rejected' ||
    schemes.status === 'rejected'
  ) {
    optionError.value = `部分下拉加载失败（${[
      depts.status === 'rejected' ? '部门' : '',
      teams.status === 'rejected' ? '班组' : '',
      schemes.status === 'rejected' ? '计件方案' : '',
    ]
      .filter(Boolean)
      .join('、')}），可点「刷新」重试`
  }
})

function stats(rows: EmployeeRow[], total: number): BasStatItem[] {
  const active = rows.filter((row) => row.status === 'ACTIVE')
  const hourly = active.filter((row) => num(row.hourlyRate) > 0)
  return [
    { key: 'total', label: '员工总数', value: total, unit: '人', icon: 'user', tone: 'brand' },
    { key: 'active', label: '在职', value: active.length, unit: '人', icon: 'check' },
    {
      key: 'piece',
      label: '计件 / 混合',
      value: active.filter((row) => row.payType !== 'TIME').length,
      unit: '人',
      icon: 'factory',
    },
    {
      key: 'rate',
      label: '平均时薪',
      value: hourly.length
        ? qtyText(hourly.reduce((acc, row) => acc + num(row.hourlyRate), 0) / hourly.length)
        : '0',
      unit: '元',
      icon: 'tag',
    },
  ]
}
</script>

<template>
  <BasCrudPage
    page-id="BAS-08"
    title="员工档案"
    subtitle="报工选择报工人、绩效方案分配比例都读这张表"
    noun="员工"
    :api="employeeApi"
    :columns="columns"
    :fields="fields"
    :stats="stats"
    search-placeholder="工号 / 姓名 / 岗位"
    empty-text="还没有员工档案，先建一名员工，班组与报工才能挂上去。"
    delete-hint="删除后该员工的报工记录会失去档案；被生产记录引用时后端会拒绝删除。"
    :read-only-note="optionError || '员工的账号与角色在「系统设置 · 用户角色」里维护，本页只管档案与计薪方式。'"
    title-key="employeeNo"
    :form-width="640"
  />
</template>
