<template>
  <div class="hist-fit" :style="{height: typeof height === 'number' ? height + 'px' : height}">
    <div ref="chartDom" class="hist-fit__canvas"></div>
    <div v-if="empty" class="hist-fit__empty">
      <span>该窗口内没有可用的读数，画不出分布</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import {computed, nextTick, onMounted, onUnmounted, ref, toRaw, watch} from 'vue'
import echarts, {type EChartsCoreOption} from './echarts'

/**
 * 直方图 + 正态拟合曲线 + 规格线。
 *
 * 为什么单独做一个组件而不是复用 Bar1：Bar1 是「类目轴 + 多序列」的画法，
 * 而这里必须让正态曲线和柱子**共用同一条数值轴**，否则曲线的峰谷会和柱子
 * 的区间对不上（类目轴下曲线是等间距插值，与真实分布错位）。
 *
 * 规格线颜色承载语义，不是装饰：
 *   - 工程规范限（图纸/客户/标准）→ 红色实线，「这就是红线」
 *   - 试运行规范限（历史基准反推）→ 橙色虚线，「参考基线，不可判合格」
 *   - 未配置 → 不画
 */

const props = defineProps({
  customData: {
    type: Object,
    default: () => ({
      bins: {edges: [], counts: [], centers: [], bin_width: 0},
      fit: {mu: 0, sigma: 0, pdf: []},
      lsl: null, usl: null, target: null, mean: null,
      unit: '', limitClass: 'none',
    })
  },
  height: {type: [Number, String], default: 320},
})

const textColor = '#606266'
const gridLine = 'rgba(0, 0, 0, 0.10)'
const chartDom = ref<HTMLElement>()
let chartInstance: echarts.ECharts | null = null

const num = (v: any): number | null => {
  if (v === null || v === undefined || v === '') return null
  const n = Number(v)
  return Number.isFinite(n) ? n : null
}

const empty = computed(() => {
  const c = toRaw(props.customData) || {}
  return !(c.bins?.counts?.length) || !(c.bins?.counts || []).some((n: number) => n > 0)
})

/** 规格线的颜色/线型由「限值性质」决定 */
const limitStyle = (kind: string) => {
  const lc = String(toRaw(props.customData)?.limitClass || 'none')
  if (lc === 'engineering') return {color: '#ef4444', type: 'solid'}
  if (lc === 'provisional') return {color: '#f59e0b', type: 'dashed'}
  return {color: '#9ca3af', type: kind === 'spec' ? 'solid' : 'dashed'}
}

const markLineData = () => {
  const d = toRaw(props.customData) || {}
  const unit = d.unit || ''
  const out: any[] = []
  const lsl = num(d.lsl)
  const usl = num(d.usl)
  const target = num(d.target)
  const mean = num(d.mean)

  if (lsl !== null) {
    const s = limitStyle('spec')
    out.push({
      xAxis: lsl,
      label: {formatter: `LSL ${lsl}`, position: 'insideEndTop', color: s.color},
      lineStyle: {color: s.color, type: s.type, width: 1.5},
    })
  }
  if (usl !== null) {
    const s = limitStyle('spec')
    out.push({
      xAxis: usl,
      label: {formatter: `USL ${usl}`, position: 'insideEndTop', color: s.color},
      lineStyle: {color: s.color, type: s.type, width: 1.5},
    })
  }
  if (target !== null) {
    out.push({
      xAxis: target,
      label: {formatter: `T ${target}${unit ? ' ' + unit : ''}`, position: 'insideStartTop', color: '#909399'},
      lineStyle: {color: '#909399', type: 'dotted', width: 1.2},
    })
  }
  if (mean !== null) {
    out.push({
      xAxis: mean,
      label: {formatter: `μ ${round(mean)}`, position: 'insideStartBottom', color: '#1890ff'},
      lineStyle: {color: '#1890ff', type: 'dashed', width: 1.2},
    })
  }
  return out
}

const round = (v: number, nd = 4) => {
  if (!Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  if (a >= 1e6 || (a > 0 && a < 1e-3)) return v.toExponential(2)
  return String(Number(v.toFixed(nd)))
}

const getOption = (): EChartsCoreOption => {
  const d = toRaw(props.customData) || {}
  const bins = d.bins || {}
  const counts: number[] = bins.counts || []
  const centers: number[] = bins.centers || []
  const width = Number(bins.bin_width) || 0
  const total = counts.reduce((a: number, b: number) => a + b, 0) || 1

  // 柱子：value 轴下用 [x, y] 二元组，柱宽按桶宽算（像素宽度交给 echarts）
  const bars = centers.map((c: number, i: number) => [c, counts[i] || 0])

  // 正态曲线：pdf 的积分是 1，要乘 n×桶宽才能和「计数」同量纲
  const pdf: number[][] = (d.fit?.pdf || []) as number[][]
  const curve = pdf.map((p) => [p[0], (p[1] || 0) * total * (width || 1)])

  const series: any[] = [
    {
      name: '频数',
      type: 'bar',
      data: bars,
      barWidth: '92%',
      itemStyle: {color: 'rgba(24, 144, 255, 0.55)', borderRadius: [2, 2, 0, 0]},
      emphasis: {itemStyle: {color: 'rgba(24, 144, 255, 0.85)'}},
      markLine: markLineData().length ? {
        silent: true, symbol: 'none', animation: false, data: markLineData(),
      } : undefined,
    },
  ]
  if (curve.length) {
    series.push({
      name: '正态拟合',
      type: 'line',
      data: curve,
      smooth: true,
      symbol: 'none',
      lineStyle: {color: '#ff9500', width: 2},
      z: 5,
    })
  }

  return {
    animation: false,
    grid: {top: 12, left: 8, right: 14, bottom: 6, containLabel: true},
    legend: {
      top: 0, right: 0, icon: 'rect', itemWidth: 12, itemHeight: 8,
      textStyle: {color: textColor, fontSize: 11},
    },
    xAxis: {
      type: 'value',
      scale: true,
      axisLine: {lineStyle: {color: gridLine}},
      axisLabel: {color: textColor, fontSize: 10, formatter: (v: number) => round(v, 3)},
      splitLine: {show: false},
    },
    yAxis: {
      type: 'value',
      name: '频数',
      nameTextStyle: {color: textColor, fontSize: 10},
      axisLabel: {color: textColor, fontSize: 10},
      splitLine: {lineStyle: {type: 'dashed', color: gridLine}},
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: {type: 'shadow'},
      backgroundColor: 'rgba(0, 0, 0, .75)',
      borderColor: 'rgba(0, 0, 0, .2)',
      padding: [4, 6],
      textStyle: {color: '#fff', fontSize: 11},
      formatter: (params: any) => {
        const arr = Array.isArray(params) ? params : [params]
        const bar = arr.find((p: any) => p.seriesType === 'bar')
        if (!bar) return ''
        const center = Number(bar.value?.[0])
        const count = Number(bar.value?.[1] || 0)
        const half = (width || 0) / 2
        const lo = round(center - half, 4)
        const hi = round(center + half, 4)
        const pct = ((count / total) * 100).toFixed(2)
        const unit = d.unit || ''
        let html = `<div style="font-size:11px">区间 [${lo}, ${hi}) ${unit}</div>`
        html += `<div style="display:flex;align-items:center;margin-top:2px">
          <span style="display:inline-block;width:6px;height:6px;border-radius:50%;
            background:#1890ff;margin-right:4px"></span>
          <span>计数 ${count}　　占比 ${pct}%</span></div>`
        return html
      },
    },
    series,
  }
}

const initChart = () => {
  if (!chartDom.value) return
  chartInstance?.dispose()
  chartInstance = echarts.init(chartDom.value)
  chartInstance.setOption(getOption(), true)
}

const resize = () => {
  nextTick(() => chartInstance?.resize())
}

watch(() => props.customData, () => {
  if (empty.value) {
    chartInstance?.clear()
    return
  }
  if (!chartInstance) initChart()
  else chartInstance.setOption(getOption(), true)
  resize()
}, {deep: true})

onMounted(() => {
  initChart()
  window.addEventListener('resize', resize)
})

onUnmounted(() => {
  chartInstance?.dispose()
  chartInstance = null
  window.removeEventListener('resize', resize)
})

defineExpose({resize})
</script>

<style scoped>
.hist-fit {
  position: relative;
  width: 100%;
}
.hist-fit__canvas {
  width: 100%;
  height: 100%;
}
.hist-fit__empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: #909399;
  background: rgba(255, 255, 255, .6);
  pointer-events: none;
}
</style>
