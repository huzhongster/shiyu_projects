<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
// ==================== 类型定义 ====================
export interface DataTablePagination {
  currentPage: number
  pageSize: number
  total: number
  pageSizes?: number[]
  layout?: string
  background?: boolean
}

export interface DataTableColumn<TSlot extends string = string> {
  prop?: string
  label: string
  width?: number | string
  minWidth?: number | string
  fixed?: 'left' | 'right'
  align?: 'left' | 'center' | 'right'
  showTooltip?: boolean
  slot?: TSlot
  render?: (column: DataTableColumn, row: any, index: number) => unknown
}

// ==================== 通用工具函数 ====================
/** 防抖 */
const debounce = <T extends (...args: any[]) => void>(fn: T, delay = 120) => {
  let timer: number | undefined
  const debounced = ((...args: Parameters<T>) => {
    if (timer !== undefined) window.clearTimeout(timer)
    timer = window.setTimeout(() => {
      timer = undefined
      fn(...args)
    }, delay)
  }) as T & { cancel: () => void }
  debounced.cancel = () => {
    if (timer === undefined) return
    window.clearTimeout(timer)
    timer = undefined
  }
  return debounced
}

/** 安全获取根字体大小(rem基准) */
const getRootFontSize = () => {
  if (typeof window === 'undefined') return 14
  const rootStyle = window.getComputedStyle(document.documentElement)
  const fontSize = parseFloat(rootStyle.fontSize)
  return Number.isNaN(fontSize) ? 14 : fontSize
}

// ==================== 组件入参和事件 ====================
const props = withDefaults(defineProps<{
  data: any[]
  columns?: DataTableColumn[]
  loading?: boolean
  rowKey?: string
  tableClass?: string
  height?: string | number
  selectable?: boolean
  selectedRows?: any[]
  showIndex?: boolean
  indexLabel?: string
  indexWidth?: number | string
  pagination?: false | DataTablePagination
}>(), {
  columns: () => [],
  loading: false,
  rowKey: 'id',
  tableClass: 'data-table',
  height: '100%',
  selectable: false,
  selectedRows: () => [],
  showIndex: false,
  indexLabel: '',
  indexWidth: 5,
  pagination: false,
})

const emit = defineEmits<{
  'pagination-change': [pagination: { currentPage: number; pageSize: number }]
  'selection-change': [rows: any[]]
}>()

const { t } = useI18n()

defineOptions({
  inheritAttrs: false,
})

// ==================== 基础响应式 ====================
const tableRef = ref()
const isSyncing = ref(false)
const remPx = ref(getRootFontSize())

// ==================== 尺寸格式化（根字号适配） ====================
/** 容器尺寸：数字按根字号单位处理，字符串原样返回，空值透传。 */
const formatCssSize = (value?: number | string) => {
  if (value === undefined || value === null) return value
  return typeof value === 'number' ? `${value}rem` : value
}

/** 表格列宽最终需要像素值；数字仍按根字号约定换算，过滤无效值。 */
const formatColumnSize = (value?: number | string) => {
  if (value === undefined || value === null || value === '') return undefined
  return typeof value === 'number' ? value * remPx.value : value
}

/** 更新根字体 + 表格重布局（防抖） */
const updateRemPx = debounce(() => {
  const newSize = getRootFontSize()
  if (newSize === remPx.value) return
  remPx.value = newSize
  void nextTick(() => tableRef.value?.doLayout?.())
})

// ==================== 分页配置 ====================
const pageConfig = computed(() => {
  if (props.pagination === false) return null
  const {
    currentPage = 1,
    pageSize = 20,
    total = 0,
    pageSizes = [20, 50, 100, 200],
    layout = 'total, sizes, prev, pager, next',
    background = true
  } = props.pagination
  return { currentPage, pageSize, total, pageSizes, layout, background }
})

/** 分页变更事件 */
const emitPaginationChange = (value: number, type: 'currentPage' | 'pageSize') => {
  const cfg = pageConfig.value
  if (!cfg) return
  const payload = {
    currentPage: cfg.currentPage,
    pageSize: cfg.pageSize,
    [type]: value,
  }
  if (type === 'pageSize') {
    payload.currentPage = 1
  }
  emit('pagination-change', payload)
}

const getRowIndex = (index: number) => {
  if (!pageConfig.value) return index + 1
  return (pageConfig.value.currentPage - 1) * pageConfig.value.pageSize + index + 1
}

// ==================== 序号和行唯一键 ====================
const resolvedIndexLabel = computed(() => props.indexLabel || t('common.index'))
// 行唯一键对应字段必须在表格数据和已选行中稳定且唯一。
const getRowKeyValue = (row: any) => {
  if (!row || typeof row !== 'object') return row
  return (row as Record<string, any>)[props.rowKey]
}

// ==================== 多选同步逻辑 ====================
const syncSelectedRows = async () => {
  if (!props.selectable || !tableRef.value || isSyncing.value) return
  isSyncing.value = true

  await nextTick()
  const selectedKeys = new Set(props.selectedRows.map(getRowKeyValue))
  tableRef.value.clearSelection()
  props.data.forEach((row) => {
    if (selectedKeys.has(getRowKeyValue(row))) {
      tableRef.value.toggleRowSelection(row, true)
    }
  })

  isSyncing.value = false
}

const handleSelectionChange = (rows: any[]) => {
  if (isSyncing.value) return
  emit('selection-change', rows)
}

// ==================== 侦听器和生命周期 ====================
// 取消深度侦听，大幅提升性能。
watch(
  () => [props.data, props.selectedRows, props.selectable, props.rowKey] as const,
  () => {
    void syncSelectedRows()
  },
  { immediate: true },
)

onMounted(() => {
  updateRemPx()
  window.addEventListener('resize', updateRemPx)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', updateRemPx)
  updateRemPx.cancel()
})

// 暴露 el-table 实例的 setCurrentRow，供父组件高亮当前行。
defineExpose({
  setCurrentRow: (row: any) => tableRef.value?.setCurrentRow(row),
})
</script>

<template>
  <section class="table-shell">
    <el-table
      ref="tableRef"
      v-bind="$attrs"
      v-loading="loading"
      :data="data"
      :row-key="rowKey"
      :class="tableClass"
      :height="formatCssSize(height)"
      :border="true"
      highlight-current-row
      @selection-change="handleSelectionChange"
    >
      <!-- 多选列：不使用表格内置跨页保留，避免和手动同步冲突 -->
      <el-table-column
          v-if="selectable"
          type="selection"
          :width="formatColumnSize(3)"
          align="center"
      />

      <!-- 序号列：内联计算索引 -->
      <el-table-column
        v-if="showIndex"
        type="index"
        :index="getRowIndex"
        :label="resolvedIndexLabel"
        :width="formatColumnSize(indexWidth)"
        align="center"
      />

      <!-- 业务列：优先使用稳定字段作为循环唯一键，避免重复 -->
      <template v-if="columns.length">
        <el-table-column
          v-for="column in columns"
          :key="column.prop || column.slot || column.label"
          :prop="column.prop"
          :label="column.label"
          :width="formatColumnSize(column.width)"
          :min-width="formatColumnSize(column.minWidth)"
          :fixed="column.fixed"
          :align="column.align"
          :show-overflow-tooltip="column.showTooltip ?? true"
        >
          <template v-if="column.slot" #default="scope">
            <slot :name="column.slot" v-bind="scope" />
          </template>
          <template v-else-if="column.render" #default="scope">
            {{ column.render?.(column, scope.row, scope.$index) }}
          </template>
        </el-table-column>
      </template>

      <slot v-else />
    </el-table>

    <!-- 分页区域 -->
    <footer v-if="pageConfig" class="pagination-row">
      <el-pagination
        :background="pageConfig.background"
        :layout="pageConfig.layout"
        :current-page="pageConfig.currentPage"
        :page-size="pageConfig.pageSize"
        :page-sizes="pageConfig.pageSizes"
        :total="pageConfig.total"
        @current-change="emitPaginationChange($event, 'currentPage')"
        @size-change="emitPaginationChange($event, 'pageSize')"
      />
    </footer>
  </section>
</template>

<style scoped lang="scss">
.table-shell {
  flex: 1;
  min-height: 0;
  width: 100%;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);

  :deep(.el-table) {
    .el-table__cell {
      padding: var(--spac-xs) 0;
      .cell {
        padding: 0 var(--spac-xs);
      }
    }
  }
}

.pagination-row {
  display: flex;
  justify-content: flex-end;

  @media (max-width: 760px) {
    justify-content: flex-start;
    overflow-x: auto;
    padding-inline: var(--spac-xs);
    /* 隐藏移动端横向滚动条 */
    &::-webkit-scrollbar {
      height: 0;
    }
    -ms-overflow-style: none;
    scrollbar-width: none;
  }
}
</style>
