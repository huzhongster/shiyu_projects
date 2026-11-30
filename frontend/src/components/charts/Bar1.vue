<template>
  <div class="chart-box bar-1">
    <div ref="chartDom" class="chart-container" :style="{height: height}"></div>
    <span class="chart-unit">{{customData.data[0]?.unit || ''}}</span>
  </div>
</template>

<script setup lang="ts">
import {ref, onMounted, onUnmounted, watch, toRaw, nextTick} from 'vue'
import echarts, {deepMerge, type EChartsCoreOption} from './echarts' // 按需引入的实例

const props = defineProps({
  customData: {
    type: Object,
    default: () => ({
      option: {},
      data: [
        {value: 1048, name: '数据1', unit: '人'},
        {value: 735, name: '数据2', unit: '人'},
        {value: 580, name: '数据3', unit: '人'},
        {value: 484, name: '数据4', unit: '人'},
        {value: 300, name: '数据5', unit: '人'}
      ]
    })
  },
  height: {
    type: String,
    default: '200px'
  }
})

const textColor = '#606266'
const colors = ["#1890FF", "rgba(0, 0, 0, 0.15)", "rgba(24, 144, 255, 0)", "#40A9FF", "#13C2C2", "#ff9500"]
const chartDom = ref<HTMLElement>()
let chartInstance: echarts.ECharts | null = null

// 基础配置
let baseOption: EChartsCoreOption = {}
const getBaseOption = () => {
  const rawData = toRaw(props.customData.data)
  return {
    grid: {
      top: '25px',
      left: '0',
      right: '0',
      bottom: '0',
    },
    legend: {
      show: false,
    },
    tooltip: {
      show: true,
      trigger: 'axis',
      backgroundColor: 'rgba(0, 0, 0, .7)',
      borderColor: 'rgba(0, 0, 0, .2)',
      padding: [5, 5],
      textStyle: {
        color: '#fff',
        fontSize: 10,
        fontWeight: 'normal',
      }
    },
    xAxis: {
      type: 'category',
      data: rawData.map((d: any) => {
        return d.name
      }),
      axisLine: {
        lineStyle: {
          color: colors[1] // x轴颜色
        }
      },
      axisTick: {
        show: false // 隐藏刻度线
      },
      axisLabel: {
        color: textColor, // 刻度文本颜色
        fontSize: 10
      }
    },
    yAxis: {
      splitLine: {
        lineStyle: {
          type: 'dashed', // 虚线
          color: colors[1], // 轴线颜色
        }
      },
      axisLabel: {
        show: true, // 隐藏y轴文本
        color: textColor,
      }
    },
    series: [{
      name: '',
      type: 'bar',
      barWidth: 10, // 柱子宽度
      itemStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          {offset: 0, color: colors[0]},
          {offset: 1, color: colors[2]}
        ]),
        borderColor: colors[0], // 边框颜色
        borderWidth: 1, // 边框宽度
      },
      emphasis: {
        itemStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            {offset: 0, color: colors[3]},
            {offset: 1, color: colors[4]}
          ])
        }
      },
      label: { // 柱子上的数值标签
        show: true,
        position: 'top',
        color: textColor,
        fontSize: 10,
        formatter: '{c}' // 显示原始数据值
      },
      data: rawData.map((d: any) => {
        return d.value
      })
    }]
  }
}

// 初始化图表
const initChart = () => {
  if (!chartDom.value) return
  baseOption = getBaseOption()
  // 合并配置/数据
  const finalOption = deepMerge(baseOption, props.customData.option)

  // 销毁旧实例
  chartInstance?.dispose()

  // 创建新实例
  chartInstance = echarts.init(chartDom.value)
  chartInstance.setOption(finalOption)
}

// 响应式监听数据变化
watch(() => props.customData, () => {
  initChart();
  nextTick(() => {
    chartInstance?.resize(); // 确保 DOM 更新后触发重绘
  });
}, {deep: true})

onMounted(() => {
  initChart()
  window.addEventListener('resize', () => chartInstance?.resize())
})

onUnmounted(() => {
  chartInstance?.dispose()
  window.removeEventListener('resize', () => chartInstance?.resize())
})
</script>

<style scoped>
.chart-box.bar-1 {
  position: relative;
  width: 100%;
  height: 100%;
}
.bar-1 .chart-container {
  width: 100%;
}
.bar-1 .chart-unit {
  position: absolute;
  top: 0;
  line-height: 1;
  font-size: 11px;
}
</style>
