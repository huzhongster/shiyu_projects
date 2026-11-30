<template>
  <div class="series-limits" :style="{height: typeof height === 'number' ? height + 'px' : height}">
    <div ref="chartDom" class="series-limits__canvas"></div>
    <div v-if="empty" class="series-limits__empty">
      <span>该窗口内没有读数</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import {computed, nextTick, onMounted, onUnmounted, ref, toRaw, watch} from 'vue'
import echarts, {type EChartsCoreOption} from './echarts'

/**
 * 时序曲线 + 规格限 / 控制限，支持滑选缩放。
 *
 * 三层线的语义必须分得开，否则图上全是横线看不出重点：
 *   - 规格限 LSL/USL：红（工程限）或橙虚线（试运行限）—— 客户/图纸要求
 *   - 控制限 UCL/LCL：蓝细虚线 —— 过程自身的声音，超了是「异常」不是「不合格」
 *   - 中心线 CL / 目标值 T：灰点线
 *
 * 超限点单独画一层散点，而不是靠肉眼在细线上找。
 */

const props = defineProps({
  customData: {
    type: Object,
    default: () => ({
      points: [],
      lsl: null, usl: null, target: null,
      cl: null, ucl: null, lcl: null,
      unit: '', limitClass: 'none',
    })
  },
  height: {type: [Number, String], default: 260},
  zoom: {type: Boolean, default: true},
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

const round = (v: number, nd = 4) => {
  if (!Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  if (a >= 1e6 || (a > 0 && a < 1e-3)) return v.toExponential(2)
  return String(Number(v.toFixed(nd)))
}

const empty = computed(() => !((toRaw(props.customData)?.points || []).length))

const specStyle = () => {
  const lc = String(toRaw(props.customData)?.limitClass || 'none')
  if (lc === 'engineering') return {color: '#ef4444', type: 'solid'}
  if (lc === 'provisional') return {color: '#f59e0b', type: 'dashed'}
  return {color: '#9ca3af', type: 'solid'}
}

const markLineData = () => {
  const d = toRaw(props.customData) || {}
  const out: any[] = []
  const add = (val: any, text: string, color: string, type: string, width = 1.2) => {
    const v = num(val)
    if (v === null) return
    out.push({
      yAxis: v,
      label: {formatter: `${text} ${round(v, 3)}`, position: 'insideEndTop', color},
      lineStyle: {color, type, width},
    })
  }
  const ss = specStyle()
  add(d.lsl, 'LSL', ss.color, ss.type, 1.5)
  add(d.usl, 'USL', ss.color, ss.type, 1.5)
  add(d.target, 'T', '#909399', 'dotted', 1)
  add(d.ucl, 'UCL', '#1890ff', 'dashed', 1)
  add(d.lcl, 'LCL', '#1890ff', 'dashed', 1)
  add(d.cl, 'CL', '#909399', 'dashed', 1)
  return out
}

const getOption = (): EChartsCoreOption => {
  const d = toRaw(props.customData) || {}
  const pts: any[] = d.points || []
  const unit = d.unit || ''
  const lsl = num(d.lsl)
  const usl = num(d.usl)

  const line: number[][] = pts.map((p: any) => [Number(p.t), Number(p.v)])
  // 超规格点单独一层，红点直接标出「这些是超差的」
  const bad = line.filter((pair) => {
    const v = pair[1]
    return (lsl !== null && v < lsl) || (usl !== null && v > usl)
  })

  const series: any[] = [
    {
      name: '实测值',
      type: 'line',
      data: line,
      showSymbol: false,
      symbol: 'none',
      lineStyle: {color: '#1890ff', width: 1},
      itemStyle: {color: '#1890ff'},
      markLine: markLineData().length ? {
        silent: true, symbol: 'none', animation: false, data: markLineData(),
      } : undefined,
    },
  ]
  if (bad.length) {
    series.push({
      name: '超规格',
      type: 'scatter',
      data: bad,
      symbolSize: 5,
      itemStyle: {color: '#ef4444'},
      z: 6,
    })
  }

  const zoom = props.zoom
  return {
    animation: false,
    grid: {top: 12, left: 8, right: 14, bottom: zoom ? 44 : 6, containLabel: true},
    legend: {
      top: 0, right: 0, icon: 'rect', itemWidth: 12, itemHeight: 8,
      textStyle: {color: textColor, fontSize: 11},
    },
    xAxis: {
      type: 'time',
      axisLine: {lineStyle: {color: gridLine}},
      axisLabel: {color: textColor, fontSize: 10, hideOverlap: true},
      splitLine: {show: false},
    },
    yAxis: {
      type: 'value',
      scale: true,
      name: unit ? `单位 ${unit}` : '',
      nameTextStyle: {color: textColor, fontSize: 10},
      axisLabel: {color: textColor, fontSize: 10, formatter: (v: number) => round(v, 3)},
      splitLine: {lineStyle: {type: 'dashed', color: gridLine}},
    },
    dataZoom: zoom ? [
      {type: 'inside', filterMode: 'none'},
      {type: 'slider', height: 16, bottom: 4, borderColor: 'transparent',
        backgroundColor: 'rgba(0,0,0,0.03)', fillerColor: 'rgba(24,144,255,0.12)',
        textStyle: {fontSize: 9, color: textColor}},
    ] : undefined,
    tooltip: {
      trigger: 'axis',
      axisPointer: {type: 'line', lineStyle: {color: 'rgba(24,144,255,.5)'}},
      backgroundColor: 'rgba(0, 0, 0, .75)',
      borderColor: 'rgba(0, 0, 0, .2)',
      padding: [4, 6],
      textStyle: {color: '#fff', fontSize: 11},
      formatter: (params: any) => {
        const arr = Array.isArray(params) ? params : [params]
        const p = arr.find((x: any) => x.seriesName === '实测值') || arr[0]
        if (!p) return ''
        const t = new Date(Number(p.value?.[0]))
        const pad = (n: number) => String(n).padStart(2, '0')
        const ts = `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())} `
          + `${pad(t.getHours())}:${pad(t.getMinutes())}:${pad(t.getSeconds())}`
        const v = Number(p.value?.[1])
        const oos = (lsl !== null && v < lsl) || (usl !== null && v > usl)
        return `<div style="font-size:11px">${ts}</div>
          <div style="margin-top:2px">
            <span style="display:inline-block;width:6px;height:6px;border-radius:50%;
              background:${oos ? '#ef4444' : '#1890ff'};margin-right:4px"></span>
            <span>${round(v, 3)} ${unit}${oos ? '　<strong style="color:#ff7875">超规格</strong>' : ''}</span>
          </div>`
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
.series-limits {
  position: relative;
  width: 100%;
}
.series-limits__canvas {
  width: 100%;
  height: 100%;
}
.series-limits__empty {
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
