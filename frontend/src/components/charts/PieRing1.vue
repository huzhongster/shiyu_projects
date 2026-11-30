<template>
  <div ref="chartDom" class="chart-container"/>
</template>

<script setup lang="ts">
import {ref, onMounted, onUnmounted, watch, nextTick, toRaw} from 'vue'
import echarts, {deepMerge, getPercent} from './echarts'

const props = defineProps({
  customData: {
    type: Object,
    default: () => ({
      option: {
        showLabel: false, // 展示连线
        showPercent: false, // 展示legend的百分比
      },
      data: [
        {value: 1048, name: '数据1', unit: '人'},
        {value: 735, name: '数据2', unit: '人'},
        {value: 580, name: '数据3', unit: '人'},
        {value: 484, name: '数据4', unit: '人'},
        {value: 300, name: '数据5', unit: '人'}
      ]
    })
  },
  colors: {
    type: Array,
    default: () => ["#3DA7EB", "#00C355", "#815ED9", "#FFE02C", "#ff9500", "#F43737", "#FF0F97"]
  }
})

const chartDom = ref<HTMLElement>()
let chartInstance: echarts.ECharts | null = null

// 基础配置
const getBaseOption = () => {
  const rawData = toRaw(props.customData.data)
  const customOption = toRaw(props.customData.option)
  if (customOption.showPercent) getPercent(rawData)

  return {
    color: props.colors,
    legend: {
      orient: 'vertical',
      right: '0',
      top: 'center',
      icon: 'rect',
      itemWidth: 12,
      itemHeight: 12,
      itemGap: 12,
      borderRadius: 4,
      formatter: (name: string) => {
        const item = rawData.find((d: any) => d.name === name)
        if (!item) return name
        if (customOption.showPercent) {
          return `{name|${name}}{value|${item.show_val_txt || item.value}${item.unit || ''}}{percent|${item.percent}%}`
        }
        return `{name|${name}}{value|${item.value}${item.unit || ''}}`
      },
      textStyle: {
        color: '#606266',
        rich: {
          name: {width: 80, padding: [0, 10, 0, 0]},
          value: {width: 80, align: 'right'},
          percent: {width: 60, align: 'right'},
        }
      }
    },
    series: [
      {
        name: '内圈',
        type: 'pie',
        center: ['22%', '50%'],
        radius: ["40%", "50%"],
        avoidLabelOverlap: false,
        label: {
          show: false,
        },
        labelLine: {
          show: false
        },
        itemStyle: {
          borderRadius: 5,
        },
        padAngle: 5,
        data: rawData.map((item: any, index: number) => {
          return {
            ...item,
          }
        }),
      },
      {
        name: '外圈',
        type: 'pie',
        center: ['22%', '50%'],
        radius: ["40%", "75%"],
        avoidLabelOverlap: false,
        labelLine: {
          show: !!customOption.showLabel,
          length2: 10,
        },
        label: {
          show: !!customOption.showLabel, // 是否显示label
          position: !!customOption.showLabel ? 'outside' : 'center', // 标签位置
          color: '#606266',
          opacity: 1,
          fontSize: 11,
          fontWeight: 'normal',
          formatter: function (params: any) {
            return `${params.name}\n${params.value}${params.data.unit || ''} (${params.percent}%)`;
          }
        },
        emphasis: {
          label: {
            show: true,
            fontSize: 12,
            fontWeight: 'bold',
            color: "#333333",
            opacity: 1,
          }
        },
        itemStyle: {
          borderRadius: 5,
        },
        padAngle: 5,
        data: rawData.map((item: any, index: number) => {
          return {
            ...item,
            itemStyle: {
              color: props.colors[index],
              opacity: 0.3
            },
          }
        })
      },
    ]
  }
}

// 初始化图表
const initChart = () => {
  if (!chartDom.value) return
  // 获取基础配置（每次调用都会重新生成，确保formatter能访问到最新数据）
  const baseOption = getBaseOption()
  // 合并配置/数据
  const finalOption = deepMerge(baseOption, props.customData.option)
  // 销毁旧实例
  chartInstance?.dispose()
  // 创建新实例
  chartInstance = echarts.init(chartDom.value)
  chartInstance.setOption(finalOption)
}

// 响应式监听数据变化
watch(() => props.customData, (newData, oldData) => {
  // 确保数据存在且有效时才初始化图表
  if (newData && newData.data && newData.data.length > 0) {
    // 如果数据没有变化，跳过初始化，有bug
    // if (oldData && JSON.stringify(newData.data) === JSON.stringify(oldData.data)) {
    //   return
    // }
    // 使用 nextTick 确保数据完全更新后再渲染
    nextTick(() => {
      initChart()
      chartInstance?.resize()
    })
  }
}, {deep: true, immediate: false})

onMounted(() => {
  // 初始渲染
  initChart()
  window.addEventListener('resize', () => chartInstance?.resize())
})

onUnmounted(() => {
  chartInstance?.dispose()
  window.removeEventListener('resize', () => chartInstance?.resize())
})
</script>

<style scoped>
.chart-container {
  width: 100%;
  height: 100%;
}
</style>
