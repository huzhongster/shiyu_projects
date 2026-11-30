<template>
  <div class="chart-box">
    <div ref="chartDom" class="chart-container"></div>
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
        {value: 1048, label: '1月'},
        {value: 735, label: '2月'},
        {value: 580, label: '3月'},
        {value: 484, label: '4月'},
        {value: 300, label: '5月'},
        {value: 400, label: '6月'},
        {value: 500, label: '7月'},
        {value: 600, label: '8月'},
        {value: 700, label: '9月'},
        {value: 800, label: '10月'},
        {value: 900, label: '11月'},
        {value: 1000, label: '12月'},
      ]
    })
  },
  custimBarKey: String,
  custimLineKey: String,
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
        return d.label || d.name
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
        show: true,
        color: textColor,
      }
    },
    series: [
      {
        // 柱状图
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
        data: rawData.map((d: any) => {
          return d[props.custimBarKey || 'value']
        })
      },
      {
        // 折线图
        name: '',
        type: 'line',
        data: rawData.map((d: any) => {
          return d[props.custimLineKey || 'value']
        }),
        lineStyle: {
          color: colors[4], // 青色 #13C2C2
          width: 2,
        },
        itemStyle: {
          color: colors[4], // 数据点颜色
          borderColor: colors[4],
          borderWidth: 2,
        },
        symbol: 'circle', // 数据点样式
        symbolSize: 3, // 数据点大小
        emphasis: {
          itemStyle: {
            color: colors[4],
            borderColor: colors[4],
            shadowBlur: 10,
            shadowColor: colors[4],
          }
        },
        // 数据点发光效果
        showSymbol: true,
        z: 10, // 确保折线在柱状图上方
      }
    ]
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
.chart-box {
  position: relative;
  width: 100%;
  height: 200px;
}
.chart-container {
  width: 100%;
  height: 100%;
}
.chart-unit {
  position: absolute;
  top: 0;
  line-height: 1;
  font-size: 11px;
}
</style>


