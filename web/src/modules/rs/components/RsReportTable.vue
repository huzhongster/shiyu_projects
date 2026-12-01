<script setup lang="ts">
/**
 * 报表表格：粘性表头 + 冻结首列 + 合计行 + 进度/标签/金额/日期单元格。
 * 列定义直接来自后端 `columns`，页面只负责可选的自定义单元格插槽。
 */
import { computed } from 'vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppSkeleton from '@/components/ui/AppSkeleton.vue'
import type { ReportColumnMeta, ReportRow } from '@/services/reportTypes'
import { enumLabel, enumTone } from './enums'

const props = withDefaults(
  defineProps<{
    columns: ReportColumnMeta[]
    rows: ReportRow[]
    rowKey?: string
    totals?: Record<string, number>
    loading?: boolean
    sortable?: boolean
    sort?: { field: string; direction: 'asc' | 'desc' } | null
    clickable?: boolean
    showTotals?: boolean
    page?: number
    pageSize?: number
    total?: number
    pageSizes?: number[]
    maxHeight?: number
  }>(),
  {
    rowKey: 'id',
    totals: () => ({}),
    loading: false,
    sortable: false,
    sort: null,
    clickable: false,
    showTotals: true,
    page: 1,
    pageSize: 50,
    total: 0,
    pageSizes: () => [20, 50, 100, 200],
    maxHeight: 620,
  },
)

const emit = defineEmits<{
  sort: [field: string]
  'row-click': [row: ReportRow]
  'update:page': [page: number]
  'update:pageSize': [size: number]
}>()

const NUMERIC = new Set(['number', 'money', 'percent', 'progress'])

function keyOf(row: ReportRow, index: number): string {
  const value = row[props.rowKey]
  return value === undefined || value === null ? `row-${index}` : String(value)
}

function isNum(column: ReportColumnMeta): boolean {
  return NUMERIC.has(column.type) || column.align === 'right'
}

function raw(row: ReportRow, column: ReportColumnMeta): unknown {
  return row[column.key]
}

function text(row: ReportRow, column: ReportColumnMeta): string {
  const value = raw(row, column)
  if (value === null || value === undefined || value === '') return '—'
  if (column.type === 'money') return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  if (column.type === 'number') return Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
  if (column.type === 'percent') return `${Number(value).toFixed(2)}%`
  if (column.type === 'date' || column.type === 'datetime') return String(value).slice(0, 10)
  if (column.type === 'tag') return enumLabel(value)
  return String(value)
}

function progressOf(row: ReportRow, column: ReportColumnMeta): number {
  const value = Number(raw(row, column) ?? 0)
  return Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0
}

function progressTone(value: number): string {
  if (value >= 100) return 'is-ok'
  if (value < 40) return 'is-danger'
  if (value < 70) return 'is-warn'
  return ''
}

function tagTone(row: ReportRow, column: ReportColumnMeta): string {
  const value = String(raw(row, column) ?? '')
  const known = enumTone(value)
  if (known) return known
  if (/延期|超期|呆滞|异常|超差|红色/.test(value)) return 'is-danger'
  if (/暂停|待|预警|黄色|接近/.test(value)) return 'is-warn'
  if (/完工|关闭|一致|准时|正常|绿色/.test(value)) return 'is-ok'
  return ''
}

function totalOf(column: ReportColumnMeta): number | null {
  const value = props.totals?.[column.key]
  return typeof value === 'number' ? value : null
}

const showTotalsRow = computed(
  () => props.showTotals && !props.loading && props.columns.some((column) => totalOf(column) !== null),
)

function totalText(column: ReportColumnMeta): string {
  const value = totalOf(column)
  if (value === null) return ''
  if (column.type === 'money') return value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  if (column.type === 'percent') return `${value.toFixed(2)}%`
  return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}
</script>

<template>
  <div class="rs-table-wrap">
    <div class="rs-table-scroll" :style="{ '--rs-table-max': `${maxHeight}px` }">
      <AppSkeleton v-if="loading && !rows.length" :rows="8" />
      <table v-else class="rs-table">
        <colgroup>
          <col v-for="column in columns" :key="column.key" :style="column.width ? { width: `${column.width}px` } : undefined" />
        </colgroup>
        <thead>
          <tr>
            <th
              v-for="column in columns"
              :key="column.key"
              :class="[column.fixed ? 'is-fixed' : '', isNum(column) ? 'is-num' : '', { 'is-sortable': sortable }]"
              :scope="'col'"
              @click="sortable && emit('sort', column.key)"
            >
              {{ column.label }}
              <span
                v-if="sortable && sort?.field === column.key"
                class="rs-table__sort is-active"
              >{{ sort.direction === 'asc' ? '▲' : '▼' }}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(row, index) in rows"
            :key="keyOf(row, index)"
            :class="{ 'is-clickable': clickable }"
            @click="clickable && emit('row-click', row)"
          >
            <td
              v-for="column in columns"
              :key="column.key"
              :class="[column.fixed ? 'is-fixed' : '', isNum(column) ? 'is-num' : '']"
            >
              <slot :name="`cell-${column.key}`" :row="row" :column="column" :value="raw(row, column)">
                <template v-if="column.type === 'progress'">
                  <span class="rs-progress">
                    <span class="rs-progress__track">
                      <span
                        class="rs-progress__fill"
                        :class="progressTone(progressOf(row, column))"
                        :style="{ width: `${progressOf(row, column)}%` }"
                      />
                    </span>
                    <span class="rs-progress__text">{{ progressOf(row, column).toFixed(1) }}%</span>
                  </span>
                </template>
                <template v-else-if="column.type === 'tag'">
                  <span :class="['rs-dot', tagTone(row, column)]" aria-hidden="true" />
                  <span>{{ text(row, column) }}</span>
                </template>
                <template v-else>{{ text(row, column) }}</template>
              </slot>
            </td>
          </tr>
          <tr v-if="showTotalsRow" class="rs-table__totals">
            <td v-for="(column, index) in columns" :key="column.key" :class="[column.fixed ? 'is-fixed' : '', isNum(column) ? 'is-num' : '']">
              <template v-if="index === 0">合计</template>
              <template v-else>{{ totalText(column) }}</template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="total > 0" class="rs-table__foot">
      <span class="rs-table__count">共 {{ total.toLocaleString('zh-CN') }} 条记录</span>
      <AppPagination
        :page="page"
        :page-size="pageSize"
        :total="total"
        :page-sizes="pageSizes"
        @update:page="emit('update:page', $event)"
        @update:page-size="emit('update:pageSize', $event)"
      />
    </div>
  </div>
</template>
