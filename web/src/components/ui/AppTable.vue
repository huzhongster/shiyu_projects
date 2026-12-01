<script setup lang="ts">
import { computed } from 'vue'
import AppEmpty from './AppEmpty.vue'
import AppSkeleton from './AppSkeleton.vue'
import AppTag from './AppTag.vue'
import { rowActionDisabled } from '@/services/rowActionRules'
import { termByLabel } from '@/composables/useTerm'
import type { ActionSchema, EmptySchema } from '@/types/schema'
import type { StatusTone, TableColumn } from '@/types/ui'

type Row = Record<string, unknown>

const props = withDefaults(defineProps<{
  // 允许传入任意业务行接口（组件内部统一按 `Row` 处理）
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  rows: any[]
  columns: TableColumn[]
  rowKey: string
  loading?: boolean
  empty?: EmptySchema | string
  selectable?: boolean
  showIndex?: boolean
  selectedKeys?: Array<string | number>
  rowActions?: ActionSchema[]
  sort?: { key: string; order: 'asc' | 'desc' }
  pageStart?: number
  alertKey?: string
  testid?: string
}>(), {
  loading: false,
  empty: () => ({ type: 'default' }),
  selectable: false,
  showIndex: true,
  selectedKeys: () => [],
  rowActions: () => [],
  sort: undefined,
  pageStart: 0,
  alertKey: undefined,
  testid: 'table',
})

const emit = defineEmits<{
  'update:selectedKeys': [keys: Array<string | number>]
  sort: [sort?: { key: string; order: 'asc' | 'desc' }]
  rowAction: [action: ActionSchema, row: Row]
  rowClick: [row: Row]
  emptyAction: []
}>()

const emptySchema = computed<EmptySchema>(() =>
  typeof props.empty === 'string'
    ? ({ type: 'default', title: props.empty } as EmptySchema)
    : props.empty,
)
const selectedSet = computed(() => new Set(props.selectedKeys.map(String)))
const allSelected = computed(() => props.rows.length > 0 && props.rows.every((row) => selectedSet.value.has(keyOf(row))))
const someSelected = computed(() => props.rows.some((row) => selectedSet.value.has(keyOf(row))))
const totalColumns = computed(() => props.columns.length + (props.selectable ? 1 : 0) + (props.showIndex ? 1 : 0))
const viewRows = computed(() => props.rows.map((row) => {
  const values: Record<string, string> = {}
  props.columns.forEach((column) => {
    const value = row[column.key]
    values[column.key] = column.format
      ? column.format(value, row)
      : value === null || value === undefined || value === ''
        ? column.emptyValue ?? '-'
        : String(value)
  })
  return values
}))

function keyOf(row: Row): string {
  return String(row[props.rowKey])
}

/**
 * 列名取词：客户在「术语自定义」里改了字段名后，列表表头与导出表头一起生效。
 *
 * 列定义里的 `title` 是配置期写死的中文名，与 `TERM_FIELDS` 的 `defaultLabel`
 * 同源；`termByLabel` 按默认中文名反查术语键，未定制时恒等返回，
 * 因此对现有 100+ 张列表零风险。同名多键（如「数量」）只有在别名一致时才替换。
 */
function colTitle(column: TableColumn): string {
  const title = column.title ?? ''
  return termByLabel(title, title)
}

function toWidth(width: number | string | undefined): string | undefined {
  return typeof width === 'number' ? `${width}px` : width
}

function leftOffset(columnIndex: number): number {
  let offset = (props.selectable ? 48 : 0) + (props.showIndex ? 48 : 0)
  for (let index = 0; index < columnIndex; index += 1) {
    const column = props.columns[index]
    if (column?.fixed === 'left') offset += typeof column.width === 'number' ? column.width : 120
  }
  return offset
}

function fixedStyle(column: TableColumn, index: number): Record<string, string> | undefined {
  if (column.fixed === 'left') return { left: `${leftOffset(index)}px` }
  if (column.fixed === 'right') return { right: '0' }
  return undefined
}

function isSelected(row: Row): boolean {
  return selectedSet.value.has(keyOf(row))
}

function isAlert(row: Row): boolean {
  return Boolean(props.alertKey && row[props.alertKey])
}

function toggleRow(row: Row): void {
  const key = keyOf(row)
  const next = new Set(selectedSet.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  emit('update:selectedKeys', [...next])
}

function toggleAll(): void {
  if (allSelected.value) {
    const currentPageKeys = new Set(props.rows.map(keyOf))
    emit('update:selectedKeys', [...selectedSet.value].filter((key) => !currentPageKeys.has(key)))
    return
  }
  const next = new Set(selectedSet.value)
  props.rows.forEach((row) => next.add(keyOf(row)))
  emit('update:selectedKeys', [...next])
}

function changeSort(column: TableColumn): void {
  if (!column.sortable) return
  if (props.sort?.key !== column.key) {
    emit('sort', { key: column.key, order: 'asc' })
  } else if (props.sort.order === 'asc') {
    emit('sort', { key: column.key, order: 'desc' })
  } else {
    emit('sort', undefined)
  }
}

function ariaSort(column: TableColumn): 'ascending' | 'descending' | 'none' {
  if (!column.sortable || props.sort?.key !== column.key) return 'none'
  return props.sort.order === 'asc' ? 'ascending' : 'descending'
}

function statusTone(value: string): StatusTone {
  if (['执行中', '进行中', '处理中'].includes(value)) return 'running'
  if (['已完成', '已结束', '成功', '已审批'].includes(value)) return 'done'
  if (['延期', '已取消', '已驳回', '异常'].includes(value)) return 'delay'
  if (['待处理', '未审批', '加急'].includes(value)) return 'warning'
  return 'idle'
}
</script>

<template>
  <div class="app-table-wrap">
    <table class="app-table" :data-testid="testid">
      <colgroup>
        <col v-if="selectable" class="app-table__fixed-col" />
        <col v-if="showIndex" class="app-table__fixed-col" />
        <col
          v-for="column in columns"
          :key="column.key"
          :style="{ width: toWidth(column.width), minWidth: column.minWidth ? `${column.minWidth}px` : undefined }"
        />
      </colgroup>
      <thead>
        <tr>
          <th v-if="selectable" class="app-table__check is-sticky-left" style="left: 0" scope="col">
            <input type="checkbox" aria-label="全选当前页" :checked="allSelected" :indeterminate.prop="someSelected && !allSelected" :disabled="loading || rows.length === 0" @change="toggleAll" />
          </th>
          <th v-if="showIndex" class="app-table__index is-sticky-left" :style="{ left: selectable ? '48px' : '0' }" scope="col">序号</th>
          <th
            v-for="(column, columnIndex) in columns"
            :key="column.key"
            scope="col"
            :class="[`is-${column.align ?? 'left'}`, { [`is-sticky-${column.fixed}`]: column.fixed }]"
            :style="fixedStyle(column, columnIndex)"
            :aria-sort="ariaSort(column)"
          >
            <button v-if="column.sortable" class="app-table__sort no-select" type="button" @click="changeSort(column)">
              {{ colTitle(column) }}<span aria-hidden="true">{{ sort?.key === column.key ? (sort.order === 'asc' ? '↑' : '↓') : '↕' }}</span>
            </button>
            <span v-else>{{ colTitle(column) }}</span>
          </th>
        </tr>
      </thead>
      <tbody v-if="loading">
        <tr>
          <td class="app-table__state" :colspan="totalColumns"><AppSkeleton :columns="Math.min(totalColumns, 8)" /></td>
        </tr>
      </tbody>
      <tbody v-else-if="rows.length === 0">
        <tr>
          <td class="app-table__state app-table__state--empty" :colspan="totalColumns">
            <AppEmpty
              :type="emptySchema.type"
              :title="emptySchema.title"
              :description="emptySchema.description"
              :action-label="emptySchema.actionLabel"
              @action="emit('emptyAction')"
            />
          </td>
        </tr>
      </tbody>
      <tbody v-else>
        <tr
          v-for="(row, rowIndex) in rows"
          :key="keyOf(row)"
          :class="{ 'is-selected': isSelected(row), 'is-alert': isAlert(row) }"
          :data-testid="`row-${testid}-${keyOf(row)}`"
          @click="emit('rowClick', row)"
        >
          <td v-if="selectable" class="app-table__check is-sticky-left" style="left: 0" @click.stop>
            <input type="checkbox" :aria-label="`选择第 ${pageStart + rowIndex + 1} 行`" :checked="isSelected(row)" @change="toggleRow(row)" />
          </td>
          <td v-if="showIndex" class="app-table__index num is-sticky-left" :style="{ left: selectable ? '48px' : '0' }">{{ pageStart + rowIndex + 1 }}</td>
          <td
            v-for="(column, columnIndex) in columns"
            :key="column.key"
            :class="[`is-${column.align ?? 'left'}`, { [`is-sticky-${column.fixed}`]: column.fixed, 'is-primary': column.primary, 'is-number': column.type === 'number' }]"
            :style="fixedStyle(column, columnIndex)"
            :title="column.type === undefined || column.type === 'text' ? viewRows[rowIndex]?.[column.key] : undefined"
          >
            <slot :name="`cell-${column.key}`" :row="row" :value="viewRows[rowIndex]?.[column.key]" :row-index="rowIndex">
              <div v-if="column.type === 'actions'" class="app-table__actions" @click.stop>
                <button
                  v-for="action in rowActions"
                  :key="action.id"
                  type="button"
                  :disabled="action.disabled || rowActionDisabled(action.id, row)"
                  :data-testid="`act-${action.id}-${keyOf(row)}`"
                  @click="emit('rowAction', action, row)"
                >{{ action.label }}</button>
              </div>
              <AppTag v-else-if="column.type === 'status'" :tone="statusTone(viewRows[rowIndex]?.[column.key] ?? '')" dot>
                {{ viewRows[rowIndex]?.[column.key] }}
              </AppTag>
              <AppTag v-else-if="column.type === 'tag'">{{ viewRows[rowIndex]?.[column.key] }}</AppTag>
              <span v-else>{{ viewRows[rowIndex]?.[column.key] }}</span>
            </slot>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.app-table-wrap {
  --line-color: var(--line);
  position: relative;
  z-index: 0;
  width: 100%;
  overflow-x: auto;
  border-top: 1px solid var(--line-strong);
  border-right: 1px solid var(--line-strong);
  border-left: 1px solid var(--line-strong);
  background: var(--surface);
  isolation: isolate;
}

.app-table {
  width: 100%;
  border-spacing: 0;
  table-layout: fixed;
  color: var(--text-2);
  background: var(--surface);
  font-size: var(--fs-13);
}

.app-table__fixed-col {
  width: 48px;
}

.app-table th,
.app-table td {
  height: var(--row-h);
  padding: 0 var(--sp-3);
  overflow: hidden;
  border-bottom: 1px solid var(--line-color);
  background: var(--row-bg, var(--surface));
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-table th {
  position: sticky;
  z-index: 3;
  top: 0;
  height: var(--table-head-h);
  border-bottom-color: var(--line-strong);
  color: var(--text-1);
  background: var(--canvas);
  font-weight: 700;
  letter-spacing: 0.2px;
}

.app-table tr {
  --row-bg: var(--surface);
  --row-bg-hover: var(--canvas);
  --row-bg-selected: var(--brand-50);
}

.app-table tbody tr:hover:not(.is-alert) {
  --row-bg: var(--row-bg-hover);
}

.app-table tbody tr.is-selected {
  --row-bg: var(--row-bg-selected);
}

.app-table tbody tr.is-alert:not(.is-selected) {
  --row-bg: var(--row-alert-bg);
}

.app-table .is-sticky-left,
.app-table .is-sticky-right {
  position: sticky;
  z-index: 2;
}

.app-table th.is-sticky-left,
.app-table th.is-sticky-right {
  z-index: 3;
  background: var(--canvas);
}

.app-table .is-sticky-left {
  box-shadow: 1px 0 0 var(--line-strong);
}

.app-table .is-sticky-right {
  box-shadow: -1px 0 0 var(--line-strong);
}

.app-table .is-left { text-align: left; }
.app-table .is-center { text-align: center; }
.app-table .is-right { text-align: right; }

.app-table td.is-primary {
  color: var(--text-1);
  font-weight: 600;
}

.app-table td.is-number {
  font-variant-numeric: tabular-nums;
}

.app-table__check,
.app-table__index {
  width: 48px;
  text-align: center;
}

.app-table__index {
  color: var(--text-3);
  font-size: var(--fs-12);
}

.app-table input[type='checkbox'] {
  width: var(--icon-sm);
  height: var(--icon-sm);
  margin: 0;
  accent-color: var(--brand-500);
}

.app-table__sort {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  padding: 0;
  border: 0;
  color: inherit;
  background: transparent;
  font-weight: 700;
  letter-spacing: 0.2px;
}

.app-table__sort span {
  color: var(--text-3);
  font-size: var(--fs-12);
}

.app-table__actions {
  display: flex;
  align-content: center;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 0 var(--sp-2);
  max-height: var(--ctl-h-lg);
  overflow: hidden;
}

.app-table__actions button {
  padding: 0;
  border: 0;
  color: var(--link-action);
  background: transparent;
  font-size: var(--fs-13);
  line-height: var(--lh-tight);
}

.app-table__actions button:hover {
  color: var(--brand-600);
}

.app-table__actions button:disabled {
  color: var(--text-3);
  cursor: not-allowed;
}

.app-table__state {
  padding: 0 !important;
}

.app-table__state--empty {
  height: 320px !important;
}
</style>
