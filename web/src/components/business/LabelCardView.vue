<script setup lang="ts">
/**
 * 单张标签卡片渲染（WM-036~038）。
 *
 * **几何全部来自后端模板**，单位是毫米，前端不做任何换算：
 * 文字用绝对定位、条码用 `bars` 宽度序列画 SVG、二维码用 `cells` 模块矩阵画
 * SVG。因此「屏幕预览」与「@page 打印」共享同一套坐标，不会出现预览好看、
 * 打出来错位的老问题。
 *
 * 条码契约：`bars` 是**从左到右交替的黑白宽度**，第一个元素是黑条；
 * `quietZone` 是单侧静区（模块数）。
 */
import { computed } from 'vue'
import type { CSSProperties } from 'vue'

import type {
  LabelBarcodeItem,
  LabelCard,
  LabelItem,
  LabelQrItem,
  LabelTableItem,
  LabelTableColumn,
  LabelTextItem,
} from '@/services/labelApi'

const props = withDefaults(
  defineProps<{
    card: LabelCard
    /** 卡片边框（A4 套打时当裁切线用） */
    border?: boolean
    /** 文本是否带字段名前缀，如「产品：草莓蛋糕」 */
    showFieldLabel?: boolean
  }>(),
  { border: true, showFieldLabel: true },
)

const mm = (value: number): string => `${Math.round(value * 1000) / 1000}mm`

function boxOf(item: { x: number; y: number; w: number; h: number }): CSSProperties {
  return { left: mm(item.x), top: mm(item.y), width: mm(item.w), height: mm(item.h) }
}

/* ------------------------------------------------------------------ 文本 */
/** `title` 的 value 已由后端填成标题本身，再加前缀会重复 */
const NO_PREFIX = new Set(['title'])

interface TextPart {
  type: 'text'
  key: string
  style: CSSProperties
  content: string
}

interface BarcodePart {
  type: 'barcode'
  key: string
  style: CSSProperties
  svgStyle: CSSProperties
  textStyle: CSSProperties
  total: number
  bars: { x: number; w: number }[]
  text: string
}

interface QrPart {
  type: 'qr'
  key: string
  style: CSSProperties
  size: number
  rects: { x: number; y: number }[]
}

interface TablePart {
  type: 'table'
  key: string
  style: CSSProperties
  columns: LabelTableColumn[]
  rows: Record<string, string | number | null>[]
  headerHeight: number
  rowHeight: number
}

type Part = TextPart | BarcodePart | QrPart | TablePart

function textPart(item: LabelTextItem): TextPart {
  const raw = item.value === null || item.value === undefined ? '' : String(item.value)
  const label =
    props.showFieldLabel && item.label && !NO_PREFIX.has(item.key) ? item.label : ''
  const content = !label ? raw : raw ? `${label}：${raw}` : label
  return {
    type: 'text',
    key: item.key,
    style: {
      ...boxOf(item),
      fontSize: `${item.size ?? 7}pt`,
      textAlign: item.align ?? 'left',
      fontWeight: item.bold ? 700 : 400,
    },
    content,
  }
}

function barcodePart(item: LabelBarcodeItem): BarcodePart {
  const quiet = item.quietZone ?? 10
  const total = item.modules + quiet * 2
  const bars: { x: number; w: number }[] = []
  let cursor = quiet
  item.bars.forEach((width, index) => {
    // 偶数下标是黑条，奇数下标是空白
    if (index % 2 === 0 && width > 0) bars.push({ x: cursor, w: width })
    cursor += width
  })
  const withText = Boolean(item.text)
  const textHeight = withText ? Math.min(3.4, item.h * 0.3) : 0
  return {
    type: 'barcode',
    key: item.key,
    style: boxOf(item),
    svgStyle: { height: `calc(100% - ${mm(textHeight)})` },
    textStyle: { height: mm(textHeight), fontSize: `${Math.max(4, Math.min(6, item.h * 0.26))}pt` },
    total: total || 1,
    bars,
    text: item.text,
  }
}

function qrPart(item: LabelQrItem): QrPart {
  const rects: { x: number; y: number }[] = []
  if (item.size > 0) {
    for (let y = 0; y < item.cells.length; y += 1) {
      const row = item.cells[y] ?? []
      for (let x = 0; x < row.length; x += 1) {
        if (row[x]) rects.push({ x, y })
      }
    }
  }
  return {
    type: 'qr',
    key: item.key,
    style: boxOf(item),
    size: item.size || 1,
    rects,
  }
}

function tablePart(item: LabelTableItem): TablePart {
  const rows = item.rows ?? []
  const headerHeight = 4.2
  // 行高自适应：优先 4.6mm，超过可用高度就压缩，最少 3.2mm
  const available = Math.max(0, item.h - headerHeight)
  const wanted = Math.max(rows.length, 1)
  const rowHeight = Math.max(3.2, Math.min(4.6, available / wanted))
  return {
    type: 'table',
    key: item.key,
    style: boxOf(item),
    columns: item.columns ?? [],
    rows,
    headerHeight,
    rowHeight,
  }
}

function prepare(item: LabelItem): Part {
  if (item.type === 'text') return textPart(item)
  if (item.type === 'barcode') return barcodePart(item)
  if (item.type === 'qr') return qrPart(item)
  return tablePart(item)
}

const parts = computed<Part[]>(() => (props.card.items ?? []).map(prepare))
</script>

<template>
  <div
    class="lc-card"
    :class="border ? 'lc-card--bordered' : ''"
    :style="{ width: mm(card.card.w), height: mm(card.card.h) }"
  >
    <template v-for="part in parts" :key="part.key">
      <div v-if="part.type === 'text'" class="lc-text" :style="part.style">
        {{ part.content }}
      </div>

      <div v-else-if="part.type === 'barcode'" class="lc-barcode" :style="part.style">
        <svg
          v-if="part.bars.length"
          class="lc-barcode__svg"
          :style="part.svgStyle"
          :viewBox="`0 0 ${part.total} 100`"
          preserveAspectRatio="none"
          shape-rendering="crispEdges"
          role="img"
          :aria-label="`条码 ${part.text}`"
        >
          <rect
            v-for="(bar, index) in part.bars"
            :key="index"
            :x="bar.x"
            y="0"
            :width="bar.w"
            height="100"
            fill="#000"
          />
        </svg>
        <div v-else class="lc-barcode__empty">无条码</div>
        <div v-if="part.text" class="lc-barcode__text" :style="part.textStyle">
          {{ part.text }}
        </div>
      </div>

      <div v-else-if="part.type === 'qr'" class="lc-qr" :style="part.style">
        <svg
          v-if="part.size > 1"
          class="lc-qr__svg"
          :viewBox="`0 0 ${part.size} ${part.size}`"
          shape-rendering="crispEdges"
          role="img"
          aria-label="报工二维码"
        >
          <rect :width="part.size" :height="part.size" fill="#fff" />
          <rect
            v-for="(cell, index) in part.rects"
            :key="index"
            :x="cell.x"
            :y="cell.y"
            width="1"
            height="1"
            fill="#000"
          />
        </svg>
        <div v-else class="lc-qr__empty">无二维码</div>
      </div>

      <div v-else class="lc-table" :style="part.style">
        <div
          class="lc-table__row lc-table__row--head"
          :style="{ height: mm(part.headerHeight) }"
        >
          <div
            v-for="column in part.columns"
            :key="column.key"
            class="lc-table__cell"
            :style="{ width: mm(column.w), textAlign: column.align ?? 'left' }"
          >
            {{ column.label }}
          </div>
        </div>
        <div
          v-for="(row, rowIndex) in part.rows"
          :key="rowIndex"
          class="lc-table__row"
          :style="{ height: mm(part.rowHeight) }"
        >
          <div
            v-for="column in part.columns"
            :key="column.key"
            class="lc-table__cell"
            :style="{ width: mm(column.w), textAlign: column.align ?? 'left' }"
          >
            {{ row[column.key] ?? '' }}
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.lc-card {
  position: relative;
  overflow: hidden;
  background: #fff;
  color: #10151c;
  font-family: 'PingFang SC', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif;
  line-height: 1.15;
  box-sizing: border-box;
}

.lc-card--bordered {
  border: 0.2mm solid #c8d2dc;
}

.lc-text {
  position: absolute;
  display: flex;
  align-items: center;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  line-height: 1.1;
}

.lc-barcode,
.lc-qr {
  position: absolute;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}

.lc-barcode__svg {
  width: 100%;
  display: block;
}

.lc-barcode__text {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  letter-spacing: 0.04em;
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  white-space: nowrap;
}

.lc-barcode__empty,
.lc-qr__empty {
  font-size: 5pt;
  color: #93a0b5;
}

.lc-qr__svg {
  width: 100%;
  height: 100%;
  display: block;
}

.lc-table {
  position: absolute;
  overflow: hidden;
}

.lc-table__row {
  display: flex;
  align-items: stretch;
  border-bottom: 0.1mm solid #b9c4cf;
}

.lc-table__row--head {
  border-bottom: 0.2mm solid #3c4a58;
  font-weight: 700;
}

.lc-table__cell {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  padding: 0 0.6mm;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 5.6pt;
}
</style>
