/** 把后端下发的 `ReportChart` 描述翻译成 ECharts option。 */

import type { ReportChart } from '../../services/reportTypes'
import {
  alignPoints,
  buildMarkArea,
  buildMarkPoint,
  type ChartAnnotationPoint,
} from './annotations'
import { axisLabelStyle, baseGrid, chartPalette, formatCompact } from './chartTheme'

type Option = Record<string, unknown>

function legendConfig(palette: ReturnType<typeof chartPalette>): Option {
  return {
    top: 0,
    right: 0,
    itemWidth: 10,
    itemHeight: 10,
    icon: 'roundRect',
    textStyle: { color: palette.text2, fontSize: 11 },
  }
}

function categoryAxis(categories: string[], palette: ReturnType<typeof chartPalette>): Option {
  return {
    type: 'category',
    data: categories,
    axisLine: { lineStyle: { color: palette.axis } },
    axisTick: { show: false },
    axisLabel: { ...axisLabelStyle(palette.text3), hideOverlap: true },
  }
}

function valueAxis(palette: ReturnType<typeof chartPalette>, name = ''): Option {
  return {
    type: 'value',
    name,
    nameTextStyle: { color: palette.text3, fontSize: 11 },
    axisLine: { show: false },
    axisTick: { show: false },
    splitLine: { lineStyle: { color: palette.axis, type: 'dashed' } },
    axisLabel: { ...axisLabelStyle(palette.text3), formatter: (value: number) => formatCompact(value) },
  }
}

export interface BuildOptionExtras {
  /** 后端拐点（`POST /ai/annotations` 的 `points`）。 */
  annotations?: ChartAnnotationPoint[] | null
  /** 拐点属于哪条序列（名称）；不传则挂在第一条序列上。 */
  annotationSeries?: string
}

export function buildChartOption(
  chart: ReportChart,
  root?: Element | null,
  extras: BuildOptionExtras = {},
): Option {
  const palette = chartPalette(root)
  const colors = palette.series

  if (chart.type === 'donut') {
    const items = chart.items ?? []
    return {
      color: colors,
      tooltip: { trigger: 'item', valueFormatter: (value: number) => `${value}` },
      legend: { ...legendConfig(palette), orient: 'vertical', right: 0, top: 'middle' },
      series: [
        {
          type: 'pie',
          radius: ['48%', '72%'],
          center: ['34%', '52%'],
          avoidLabelOverlap: true,
          itemStyle: { borderColor: '#fff', borderWidth: 2 },
          label: { show: false },
          data: items.map((item) => ({ name: item.name, value: item.value })),
        },
      ],
    }
  }

  if (chart.type === 'heatmap') {
    const matrix = chart.matrix ?? { xAxis: [], yAxis: [], data: [] }
    const flat = matrix.data
    const max = matrix.max ?? flat.reduce((acc, item) => Math.max(acc, item[2]), 0)
    return {
      tooltip: { position: 'top' },
      grid: { ...baseGrid(), top: 8, bottom: 24 },
      xAxis: { ...categoryAxis(matrix.xAxis, palette), splitArea: { show: true } },
      yAxis: { ...categoryAxis(matrix.yAxis, palette), splitArea: { show: true } },
      visualMap: {
        min: 0,
        max: max || 1,
        calculable: true,
        orient: 'horizontal',
        left: 'center',
        bottom: 0,
        itemHeight: 80,
        textStyle: { color: palette.text3, fontSize: 11 },
        inRange: { color: ['#FFF2E9', '#FBBF94', palette.brand] },
      },
      series: [
        {
          type: 'heatmap',
          data: flat,
          label: { show: flat.length <= 60, color: palette.text1, fontSize: 10 },
          emphasis: { itemStyle: { shadowBlur: 6, shadowColor: 'rgba(0,0,0,.2)' } },
        },
      ],
    }
  }

  const categories = chart.categories ?? []
  const series = chart.series ?? []
  const dual = chart.type === 'dual' || series.some((item) => item.axis === 1)

  // 标注只挂在一条序列上：优先按名称匹配，否则用第一条
  const points = alignPoints(extras.annotations, categories)
  const markPoint = buildMarkPoint(points, palette)
  const markArea = buildMarkArea(points, categories, palette)
  const targetName = extras.annotationSeries
  const targetIndex = Math.max(
    0,
    targetName ? series.findIndex((item) => item.name === targetName) : 0,
  )

  const option: Option = {
    color: colors,
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: legendConfig(palette),
    grid: baseGrid(),
    xAxis: categoryAxis(categories, palette),
    yAxis: dual
      ? [valueAxis(palette, series.find((item) => item.axis !== 1)?.name ?? ''), { ...valueAxis(palette, series.find((item) => item.axis === 1)?.name ?? ''), splitLine: { show: false } }]
      : valueAxis(palette, series.length === 1 ? series[0]?.name : ''),
    series: series.map((item, index) => ({
      name: item.name,
      type: item.type === 'line' ? 'line' : 'bar',
      yAxisIndex: dual && item.axis === 1 ? 1 : 0,
      data: item.data,
      smooth: item.type === 'line',
      symbolSize: 5,
      barMaxWidth: 26,
      stack: item.stack,
      itemStyle:
        item.type === 'line'
          ? { color: colors[(index + 1) % colors.length] }
          : { color: colors[index % colors.length], borderRadius: [3, 3, 0, 0] },
      lineStyle: item.type === 'line' ? { width: 2 } : undefined,
      areaStyle: item.area ? { opacity: 0.12 } : undefined,
      markPoint: index === targetIndex && markPoint ? markPoint : undefined,
      markArea: index === targetIndex && markArea ? markArea : undefined,
    })),
  }
  return option
}
