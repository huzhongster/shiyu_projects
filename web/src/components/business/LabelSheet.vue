<script setup lang="ts">
/**
 * 整页套打排版（WM-037）。
 *
 * 一张「纸」（`page`）上按 `grid` 摆放若干「卡」（`card`），超出容量自动分页。
 * 纸张与卡片尺寸都用毫米，配合 `@page { size: Wmm Hmm; margin: 0 }` 即可保证
 * 打印机 1:1 输出——页边距由模板自带的 `page.margin` 承担，不吃系统默认边距。
 */
import { computed } from 'vue'

import type { LabelCard, LabelPrintResult } from '@/services/labelApi'
import LabelCardView from './LabelCardView.vue'

const props = withDefaults(
  defineProps<{
    result: LabelPrintResult
    border?: boolean
    showFieldLabel?: boolean
  }>(),
  { border: true, showFieldLabel: true },
)

interface PlacedCard {
  key: string
  card: LabelCard
  x: number
  y: number
}

interface Sheet {
  index: number
  cards: PlacedCard[]
}

const perPage = computed(() => {
  const { cols, rows } = props.result.template.grid
  return Math.max(1, cols * rows)
})

const pageCount = computed(() =>
  Math.max(1, Math.ceil(props.result.labels.length / perPage.value)),
)

const sheets = computed<Sheet[]>(() => {
  const { page, card, grid } = props.result.template
  const buckets: Sheet[] = Array.from({ length: pageCount.value }, (_, index) => ({
    index,
    cards: [],
  }))
  props.result.labels.forEach((label, index) => {
    const pageIndex = Math.floor(index / perPage.value)
    const slot = index % perPage.value
    const col = slot % Math.max(1, grid.cols)
    const row = Math.floor(slot / Math.max(1, grid.cols))
    buckets[pageIndex]?.cards.push({
      key: `${pageIndex}-${slot}-${label.templateCode}`,
      card: label,
      x: page.margin + col * (card.w + grid.gapX),
      y: page.margin + row * (card.h + grid.gapY),
    })
  })
  return buckets
})

const sheetStyle = computed(() => ({
  width: `${props.result.template.page.w}mm`,
  height: `${props.result.template.page.h}mm`,
}))

defineExpose({ pageCount, perPage })
</script>

<template>
  <div class="ls-sheets">
    <div
      v-for="sheet in sheets"
      :key="sheet.index"
      class="ls-sheet"
      :style="sheetStyle"
      :data-page="sheet.index + 1"
    >
      <div
        v-for="placed in sheet.cards"
        :key="placed.key"
        class="ls-slot"
        :style="{ left: `${placed.x}mm`, top: `${placed.y}mm` }"
      >
        <LabelCardView
          :card="placed.card"
          :border="border"
          :show-field-label="showFieldLabel"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.ls-sheets {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.ls-sheet {
  position: relative;
  flex: none;
  background: #fff;
  box-shadow: 0 6px 24px rgba(16, 30, 48, 0.16);
  overflow: hidden;
}

.ls-slot {
  position: absolute;
}

@media print {
  /* 打印时不能有屏幕阴影，且一张纸一页 */
  .ls-sheets {
    gap: 0;
  }

  .ls-sheet {
    box-shadow: none;
    break-after: page;
    page-break-after: always;
  }

  .ls-sheet:last-child {
    break-after: auto;
    page-break-after: auto;
  }
}
</style>
