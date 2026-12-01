<script setup lang="ts" generic="T extends object">
/**
 * 明细行子表外壳（BOM 用料行 / 工艺路线工序 / 价目表阶梯 / 绩效档位共用）。
 *
 * 只负责「外壳 + 行序号 + 增删移 + 合计行」，单元格内容由页面用 `#cell` 插槽
 * 自己渲染——因为四张子表的列差异极大（有下拉、有勾选、有只读计算列），
 * 用列配置去描述输入控件反而会写出第二套 schema 引擎。
 *
 * 表格骨架直接用 CFG 的 `cfg-table`，视觉与配置中心保持一致。
 */
import { computed } from 'vue'

import CfgButton from '@/modules/cfg/components/CfgButton.vue'

import type { BasLineColumn } from '../types'

const props = withDefaults(
  defineProps<{
    /** 子表标题，如「用料明细」 */
    title?: string
    columns: BasLineColumn[]
    rows: readonly T[]
    /** 编辑态：显示操作列与「添加一行」按钮 */
    editable?: boolean
    /** 显示上移/下移按钮（要求后端按 seq 排序才有效果） */
    movable?: boolean
    addLabel?: string
    emptyText?: string
    testid?: string
    /** 滚动区最大高度（px），超出纵向滚动，避免把抽屉撑爆 */
    maxHeight?: number
    /** 是否显示行号列 */
    seq?: boolean
    /** 行 key；默认用下标 */
    rowKey?: (row: T, index: number) => string | number
  }>(),
  {
    title: '',
    editable: false,
    movable: false,
    addLabel: '添加一行',
    emptyText: '暂无明细行',
    testid: undefined,
    maxHeight: 340,
    seq: true,
    rowKey: undefined,
  },
)

const emit = defineEmits<{
  add: []
  remove: [index: number]
  move: [index: number, delta: number]
}>()

const spans = computed(
  () => props.columns.length + (props.seq ? 1 : 0) + (props.editable ? 1 : 0),
)

const scrollStyle = computed(() => ({ maxHeight: `${props.maxHeight}px` }))

function keyOf(row: T, index: number): string | number {
  return props.rowKey ? props.rowKey(row, index) : index
}

function plain(row: T, key: string): string {
  const value = (row as Record<string, unknown>)[key]
  return value === null || value === undefined || value === '' ? '—' : String(value)
}

function cellStyle(column: BasLineColumn): Record<string, string> | undefined {
  return column.width ? { width: `${column.width}px` } : undefined
}

function alignClass(column: BasLineColumn): string {
  return column.align ? `is-${column.align}` : ''
}
</script>

<template>
  <section class="bas-lines" :data-testid="testid">
    <header class="bas-lines__head">
      <span class="bas-lines__title">
        {{ title }}<small>共 {{ rows.length }} 行</small>
      </span>
      <div class="bas-lines__ops">
        <slot name="head" />
        <CfgButton v-if="editable" icon="plus" @click="emit('add')">{{ addLabel }}</CfgButton>
      </div>
    </header>

    <div class="bas-lines__scroll" :style="scrollStyle">
      <table class="cfg-table bas-lines__table">
        <thead>
          <tr>
            <th v-if="seq" class="bas-lines__seq">#</th>
            <th
              v-for="column in columns"
              :key="column.key"
              :style="cellStyle(column)"
              :class="alignClass(column)"
            >
              {{ column.label }}
            </th>
            <th v-if="editable" class="bas-lines__action">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, index) in rows" :key="keyOf(row, index)">
            <td v-if="seq" class="bas-lines__seq">{{ index + 1 }}</td>
            <td v-for="column in columns" :key="column.key" :class="alignClass(column)">
              <slot name="cell" :row="row" :column="column" :index="index">
                {{ plain(row, column.key) }}
              </slot>
            </td>
            <td v-if="editable" class="bas-lines__action">
              <div class="cfg-ops">
                <button
                  v-if="movable"
                  class="cfg-link"
                  type="button"
                  title="上移"
                  :disabled="index === 0"
                  @click="emit('move', index, -1)"
                >
                  ↑
                </button>
                <button
                  v-if="movable"
                  class="cfg-link"
                  type="button"
                  title="下移"
                  :disabled="index === rows.length - 1"
                  @click="emit('move', index, 1)"
                >
                  ↓
                </button>
                <button
                  class="cfg-link cfg-link--danger"
                  type="button"
                  @click="emit('remove', index)"
                >
                  删除
                </button>
              </div>
            </td>
          </tr>
          <tr v-if="rows.length === 0">
            <td :colspan="spans" class="bas-lines__empty">{{ emptyText }}</td>
          </tr>
        </tbody>
        <tfoot v-if="rows.length > 0 && $slots.foot">
          <slot name="foot" :rows="rows" />
        </tfoot>
      </table>
    </div>
  </section>
</template>
