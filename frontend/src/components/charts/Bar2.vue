<template>
  <div class="chart-box bar-2">
    <div ref="chartDom" class="chart-container" :style="{height: height}"></div>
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
        {value: 85, name: '1月', unit: ''},
        {value: 92, name: '2月', unit: ''},
        {value: 105, name: '3月', unit: ''},
        {value: 98, name: '4月', unit: ''},
        {value: 88, name: '5月', unit: ''},
        {value: 95, name: '6月', unit: ''},
        {value: 90, name: '7月', unit: ''},
        {value: 82, name: '8月', unit: ''},
        {value: 88, name: '9月', unit: ''},
        {value: 100, name: '10月', unit: ''},
        {value: 108, name: '11月', unit: ''},
        {value: 102, name: '12月', unit: ''}
      ]
    })
  },
  height: {
    type: String,
    default: '10.714rem'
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
      top: '20px',
      left: '10px',
      right: '10px',
      bottom: '10px',
      containLabel: true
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
        show: false, // 隐藏y轴文本
      }
    },
    series: [{
      name: '',
      type: 'line',
      smooth: false, // 直线
      symbol: 'circle', // 标记点形状
      symbolSize: 4, // 标记点大小
      lineStyle: {
        width: 1, // 线条宽度
        color: '#13C2C2' // 线条颜色
      },
      tooltip: {
        show: false
      },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          {offset: 0, color: 'rgba(24, 144, 255, 0.25)'},
          {offset: 1, color: 'rgba(24, 144, 255, 0.05)'}
        ])
      },
      itemStyle: {
        color: '#fff', // 标记点颜色
        borderColor: '#13C2C2', // 标记点边框颜色
        borderWidth: 1 // 标记点边框宽度
      },
      emphasis: {
        itemStyle: {
          color: colors[3] // 高亮时标记点颜色
        }
      },
      label: { // 标记点上的数值标签
        show: false,
      },
      markPoint: {
        symbol: 'circle',
        symbolSize: 6,
        data: [
          {type: 'max', name: '最大值'},
          {type: 'min', name: '最小值'}
        ],
        itemStyle: {
          color: colors[4]
        },
        label: {
          show: false
        }
      },
      data: rawData.map((d: any) => {
        return d.value
      })
    }, {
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
.chart-box.bar-2 {
  position: relative;
  width: 100%;
  height: 100%;
}
.bar-2 .chart-container {
  width: 100%;
}
</style>
