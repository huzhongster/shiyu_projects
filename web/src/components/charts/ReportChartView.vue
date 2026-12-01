<script setup lang="ts">
/** 报表图表统一入口：按 `ReportChart.type` 渲染折线/柱状/双轴/环形/热力。 */
import { computed } from 'vue'
import BaseChart from './BaseChart.vue'
import type { ChartAnnotationPoint } from './annotations'
import { buildChartOption } from './buildOption'
import type { ReportChart } from '../../services/reportTypes'

const props = withDefaults(
  defineProps<{
    chart?: ReportChart | null
    height?: number | string
    loading?: boolean
    /** 取色根节点：传入深色容器后图表会使用该作用域重映射后的设计令牌。 */
    themeRoot?: HTMLElement | null
    /** AI 拐点标注（不传 = 纯人工看数据）。 */
    annotations?: ChartAnnotationPoint[] | null
    annotationSeries?: string
  }>(),
  {
    chart: null,
    height: 240,
    loading: false,
    themeRoot: null,
    annotations: null,
    annotationSeries: '',
  },
)

const isEmpty = computed(() => {
  const chart = props.chart
  if (!chart) return true
  if (chart.type === 'donut') return !(chart.items?.length)
  if (chart.type === 'heatmap') return !(chart.matrix?.data?.length)
  return !(chart.series?.length) || !(chart.categories?.length)
})

const option = computed(() =>
  isEmpty.value || !props.chart
    ? {}
    : buildChartOption(props.chart, props.themeRoot, {
        annotations: props.annotations,
        annotationSeries: props.annotationSeries,
      }),
)
</script>

<template>
  <BaseChart :option="option" :height="height" :empty="isEmpty" :loading="loading" empty-text="所选条件下暂无图表数据" />
</template>
