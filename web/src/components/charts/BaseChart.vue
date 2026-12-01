<script setup lang="ts">
/**
 * ECharts 容器：负责注册、自适应、空态。
 * 上层组件只传 `option`，不关心实例细节。
 */
import { computed } from 'vue'
import { ensureEcharts, VChart } from './echarts'

ensureEcharts()

const props = withDefaults(
  defineProps<{
    option: Record<string, unknown>
    height?: number | string
    empty?: boolean
    emptyText?: string
    loading?: boolean
  }>(),
  { height: 240, empty: false, emptyText: '暂无数据', loading: false },
)

const styleHeight = computed(() =>
  typeof props.height === 'number' ? `${props.height}px` : props.height,
)

const hasData = computed(() => !props.empty && Object.keys(props.option ?? {}).length > 0)
</script>

<template>
  <div class="base-chart" :style="{ height: styleHeight }">
    <div v-if="loading" class="base-chart__state">加载中…</div>
    <div v-else-if="!hasData" class="base-chart__state">{{ emptyText }}</div>
    <VChart v-else class="base-chart__canvas" :option="option" autoresize />
  </div>
</template>

<style scoped>
.base-chart {
  position: relative;
  width: 100%;
  min-height: 120px;
}

.base-chart__canvas {
  width: 100%;
  height: 100%;
}

.base-chart__state {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: var(--text-3);
  font-size: 13px;
  background: var(--canvas);
  border-radius: var(--r-sm);
}
</style>
