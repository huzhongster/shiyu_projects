<template>
  <div class="chart-box">
    <div ref="chartDom" class="chart-container"></div>
    <span class="chart-unit">{{customData.data[0]?.unit || ''}}</span>
  </div>
</template>

<script setup lang="ts">
import {ref, onMounted, onUnmounted, nextTick, watch, toRaw} from 'vue'
import echarts, {deepMerge, type EChartsCoreOption} from './echarts' // 按需引入的实例

const props = defineProps({
  customData: {
    type: Object,
    default: () => ({
      option: {
        xAxis: {
          data: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
        },
      },
      data: [
        {value: [120, 132, 101, 134, 90, 230, 210], name: '用电量', unit: '度', unitX: 'h'},
        {value: [220, 182, 191, 234, 290, 330, 310], name: '用水量', unit: '吨'},
      ]
    })
  }
})

const textColor = '#606266'
const colors = ["#1890FF", "rgba(0, 0, 0, 0.15)", "rgba(24, 144, 255, 0)", "#40A9FF", "#13C2C2", "#ff9500"]
const colorsLine = ["#ff9500", "#00C355"]
const chartDom = ref<HTMLElement>()
let chartInstance: echarts.ECharts | null = null

const emit = defineEmits([])
// 基础配置
let baseOption: EChartsCoreOption = {}
const getBaseOption = () => {
  const rawData = toRaw(props.customData.data)
  return {
    color: colorsLine,
    grid: {
      top: '20px',
      left: '0',
      right: '0',
      bottom: '0',
      containLabel: true,
    },
    legend: {
      top: -3,
      right: 0,
      icon: 'rect',
      itemWidth: 20,
      itemHeight: 1,
      textStyle: {
        color: 'auto',
        fontSize: 12
      },
      data: rawData.map((d: any) => {
        return d.name
      })
    },
    xAxis: {
      type: 'category',
      data: [],
      axisLine: {
        lineStyle: {
          color: colors[1] // x轴颜色
        }
      },
      axisLabel: {
        color: textColor, // 刻度文本颜色
        fontSize: 10
      }
    },
    yAxis: {
      type: 'value',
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
    series: rawData.map((d: any) => {
      return {
        type: 'line',
        name: d.name,
        data: d.value,
        symbol: 'none', // 节点标志
        smooth: d.smooth ?? 0.6, // 曲线度
        lineStyle: {
          color: d.color
        }
      }
    }),
    tooltip: {
      show: true,
      trigger: 'axis', // 触发类型（axis：坐标轴触发）
      formatter: function (params: any) {
        // params 是数组（每条折线一个对象）
        const date = params[0].axisValue; // 获取横轴日期（如 'Mon'）
        // 标题
        const unitX = rawData[0].unitX || '';
        let html = `<div style="font-size: 12px">${date} ${unitX}</div>`;
        // 数据
        params.forEach((item: any) => {
          const value = item.value.value || item.value; // 兼容普通数值和对象格式
          const unit = rawData[0].unit || '';
          html += `
          <div style="display:flex;align-items:center;">
            <span style="display:inline-block;width:6px;height:6px;border-radius:50%;background:${item.color};margin-right:4px;"></span>
            <span>${item.seriesName}: ${value} ${unit}</span>
          </div>
        `;
        });
        return html;
      },
      backgroundColor: 'rgba(0, 0, 0, .7)',
      borderColor: 'rgba(0, 0, 0, .2)',
      padding: [3, 3],
      textStyle: {
        color: '#fff',
        fontSize: 10,
        fontWeight: 'normal',
      }
    },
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
  chartInstance.setOption(finalOption);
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
  chartInstance?.off('click'); // 移除事件监听
  chartInstance?.dispose()
  window.removeEventListener('resize', () => chartInstance?.resize())
})

const resize = () => {
  chartInstance?.resize();
}

defineExpose({ resize })
</script>

<style scoped>
.chart-box {
  position: relative;
  width: 100%;
  height: 100%;
}
.chart-container {
  width: 100%;
  height: 100%;
  pointer-events: auto; /* 确保允许点击 */
}

.chart-unit {
  position: absolute;
  top: 0;
  line-height: 1;
  font-size: 11px;
}
</style>
