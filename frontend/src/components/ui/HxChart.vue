<template>
  <!-- 容器**永远留在 DOM 里**：用 v-show 控制显隐，绝不 v-if。
       ECharts 在 display:none 的容器里初始化会拿不到宽高，渲染出 0×0 画布，
       而组件被 v-if 移除后实例也随之丢失，重新出现时必须整图重建。 -->
  <div ref="wrap" class="hx-chart" :style="{ height: heightPx }">
    <div ref="el" class="hx-chart__canvas"></div>
    <div v-if="loading" class="hx-chart__mask"><el-icon class="is-loading"><Loading /></el-icon></div>
  </div>
</template>

<script setup>
/**
 * ECharts 容器组件：把「init / setOption / resize / dispose」四件事收口。
 *
 * 关键点（都是踩过的坑）：
 * - 复用 `utils/chart.js` 的 `mountChart`，同一 DOM 上不会二次 init；
 * - `ResizeObserver` 监听容器本身的尺寸变化 —— 侧栏折叠、tab 切换、抽屉展开都
 *   不会触发 window.resize，只监听 window 会留下拉伸变形的图；
 * - 卸载时 `disposeChart`，hash 路由反复切换不会泄漏实例。
 */
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue';
import { Loading } from '@element-plus/icons-vue';
import { mountChart, disposeChart } from '@/utils/chart';

const props = defineProps({
  /** ECharts option（整体替换，不做 merge —— 换数据源时旧 series 不该残留） */
  option: { type: Object, default: null },
  /** 高度：数字按 px，字符串原样（如 '40vh'） */
  height: { type: [Number, String], default: 260 },
  loading: { type: Boolean, default: false },
});

const wrap = ref(null);
const el = ref(null);
let chart = null;
let ro = null;

const heightPx = computed(() => (typeof props.height === 'number' ? `${props.height}px` : props.height));

function render() {
  if (!el.value) return;
  if (!props.option) {
    if (chart) chart.clear();
    return;
  }
  chart = mountChart(el.value, props.option, { notMerge: true });
  // 首帧尺寸为 0（容器还藏在 v-show 后面）时补一次 resize
  if (chart && el.value.clientWidth === 0) {
    requestAnimationFrame(() => {
      try {
        if (chart && !chart.isDisposed()) chart.resize();
      } catch {
        /* 忽略 */
      }
    });
  }
}

onMounted(() => {
  render();
  if (typeof ResizeObserver !== 'undefined' && wrap.value) {
    ro = new ResizeObserver(() => {
      if (!chart || chart.isDisposed()) return;
      try {
        chart.resize();
      } catch {
        /* 忽略 */
      }
    });
    ro.observe(wrap.value);
  }
});

watch(() => props.option, render, { deep: false });

onBeforeUnmount(() => {
  if (ro) ro.disconnect();
  ro = null;
  disposeChart(chart);
  chart = null;
});

defineExpose({ resize: () => chart && !chart.isDisposed() && chart.resize() });
</script>

<style scoped lang="scss">
.hx-chart {
  position: relative;
  width: 100%;
}

.hx-chart__canvas {
  width: 100%;
  height: 100%;
}

.hx-chart__mask {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--c-text-3);
  background: rgb(255 255 255 / 60%);
}
</style>
