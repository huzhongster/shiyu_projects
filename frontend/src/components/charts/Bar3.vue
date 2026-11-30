<template>
  <div class="chart-box bar-3">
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
      categories: ['住', '吃', '游', '购', '娱', '医', '养'],
      xAxisData: ['11-01', '11-05', '11-09', '11-13', '11-17', '11-21', '11-25'],
      seriesData: [
        {name: '住', data: [800, 1200, 1500, 2300, 1800, 1600, 2000]},
        {name: '吃', data: [500, 800, 1000, 1500, 1200, 1000, 1400]},
        {name: '游', data: [300, 500, 700, 1000, 800, 600, 900]},
        {name: '购', data: [50, 80, 100, 100, 90, 80, 100]},
        {name: '娱', data: [300, 500, 650, 789, 680, 590, 750]},
        {name: '医', data: [600, 800, 1000, 1200, 1000, 900, 1100]},
        {name: '养', data: [30, 45, 55, 67, 58, 50, 65]}
      ]
    })
  },
  height: {
    type: String,
    default: '23.857rem'
  },
  customColor: {
    type: Array,
    default: () => []
  }
})

const textColor = '#606266'
const colors = props.customColor ?? ["#3DA7EB", "#52C41A", "#722ED1", "#FF7D00", "#FAAD14", "#F5222D", "#13C2C2"]
const chartDom = ref<HTMLElement>()
let chartInstance: echarts.ECharts | null = null

// 基础配置
let baseOption: EChartsCoreOption = {}
const getBaseOption = () => {
  const rawData = toRaw(props.customData)
  return {
    grid: {
      top: '45px',
      left: '0',
      right: '0',
      bottom: '20px',
      containLabel: true
    },
    legend: {
      show: true,
      top: '0px',
      left: 'center',
      textStyle: {
        color: textColor,
        fontSize: 12
      },
      itemWidth: 10,
      itemHeight: 10,
      itemGap: 20,
      data: rawData.categories || []
    },
    tooltip: {
      show: true,
      trigger: 'axis',
      backgroundColor: 'rgba(0, 0, 0, .7)',
      borderColor: 'rgba(0, 0, 0, .2)',
      padding: [10, 10],
      textStyle: {
        color: '#fff',
        fontSize: 12,
        fontWeight: 'normal',
      },
      formatter: (params: any) => {
        let result = params[0].name + '营收(元)<br/>'
        params.forEach((param: any, index: number) => {
          result += `<span style="display:inline-block;margin-right:5px;border-radius:10px;width:10px;height:10px;background-color:${param.color}"></span>${param.seriesName}: ${param.value}<br/>`
        })
        return result
      }
    },
    xAxis: {
      type: 'category',
      data: rawData.xAxisData || [],
      axisLine: {
        lineStyle: {
          color: 'rgba(0, 0, 0, 0.15)' // x轴颜色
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
          color: 'rgba(0, 0, 0, 0.15)', // 轴线颜色
        }
      },
      axisLabel: {
        show: true,
        color: textColor,
        fontSize: 10
      },
      axisLine: {
        show: false
      },
      axisTick: {
        show: false
      }
    },
    series: (rawData.seriesData || []).map((item: any, index: number) => {
      return {
        name: item.name,
        type: 'bar',
        // stack: 'total',
        barWidth: 4, // 柱子宽度
        itemStyle: {
          color: colors[index % colors.length],
          borderWidth: 0
        },
        emphasis: {
          itemStyle: {
            color: colors[index % colors.length]
          }
        },
        data: item.data
      }
    })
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
.chart-box.bar-3 {
  position: relative;
  width: 100%;
  height: 100%;
}
.bar-3 .chart-container {
  width: 100%;
}
</style>
