/**
 * ECharts 公共封装：浅色主题坐标轴 + 实例注册（resize 自适应 + 组件卸载销毁）。
 *
 * ## 为什么 `mountChart` 要先找已有实例
 *
 * 旧实现无条件 `echarts.init(el)`。同一个 DOM 上第二次 init 会**新建一个实例**
 * 并接管该节点，前一个实例既没 dispose 也不在 `charts` 里，于是它注册的
 * resize 回调、它创建的 canvas 图层、它对节点的引用全部滞留。页面来回切换
 * （本项目是 hash 路由，组件会被反复挂载/卸载）表现为：切几次以后控制台刷
 * 「There is a chart instance already initialized on the dom」、resize 变卡。
 * 改成复用：`getInstanceByDom` 命中就重设 option，命中已销毁的就重新 init。
 *
 * ## resize 为什么节流
 *
 * 拖动窗口时 resize 每帧都发，而一次 `resize()` 会让 N 张图同步重排版；
 * 一页图多时明显掉帧。合并到 120ms 一次足够跟手。
 */
import * as echarts from 'echarts';
import { onBeforeUnmount } from 'vue';

/* 图表文字统一用二级灰，轴与网格线分别用 --c-line-strong / --c-line 的实色，
   保证在白卡片上不发灰（规范 08：图表色板与界面色板同源）。 */
export const CHART_TEXT = {
  color: '#666666',
  fontFamily: '"Alibaba PuHuiTi 3.0", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif',
};

/** 分类色板：主色族打头，其余按语义色排后，最多 8 类（规范 2.3）。 */
export const CHART_PALETTE = [
  '#478FDC', '#2380FC', '#1BA86E', '#EB6100',
  '#CC000C', '#35A2FC', '#7BA7DA', '#999999',
];

export function baseAxis(extra) {
  return Object.assign(
    {
      axisLine: { lineStyle: { color: '#E6E6E6' } },
      axisTick: { lineStyle: { color: '#E6E6E6' } },
      axisLabel: { color: '#666666', fontSize: 12 },
      splitLine: { lineStyle: { color: '#F2F2F2' } },
    },
    extra || {}
  );
}

/** resize 合并窗口（毫秒）。拖动窗口时每帧都重排 N 张图会掉帧。 */
export const RESIZE_THROTTLE_MS = 120;

/** 当前登记在册的实例（Set：同一张图重复 mount 不会重复登记）。 */
const charts = new Set();
let resizeTimer = 0;

function flushResize() {
  resizeTimer = 0;
  charts.forEach((c) => {
    try {
      if (c && !c.isDisposed()) c.resize();
    } catch (e) {
      /* 单张图 resize 失败不该连累其它图 */
    }
  });
}

function onResize() {
  if (resizeTimer) clearTimeout(resizeTimer);
  resizeTimer = setTimeout(flushResize, RESIZE_THROTTLE_MS);
}

window.addEventListener('resize', onResize);

/**
 * 挂载/更新一张图。
 * @param {HTMLElement} el 容器
 * @param {object} option ECharts option
 * @param {{notMerge?: boolean}} [opts] `notMerge=true` 整体替换（换曲线不残留旧系列）
 */
export function mountChart(el, option, opts) {
  if (!el) return null;
  let c = echarts.getInstanceByDom(el);
  if (!c || (typeof c.isDisposed === 'function' && c.isDisposed())) {
    c = echarts.init(el);
  }
  c.setOption(option, !!(opts && opts.notMerge));
  charts.add(c);
  return c;
}

/** 销毁单个实例并从登记表摘掉（幂等）。 */
export function disposeChart(chart) {
  if (!chart) return;
  charts.delete(chart);
  try {
    if (typeof chart.isDisposed !== 'function' || !chart.isDisposed()) chart.dispose();
  } catch (e) {
    /* 已销毁或容器已移除，忽略 */
  }
}

/** 销毁全部实例（整页切换时用）。 */
export function disposeAllCharts() {
  charts.forEach((c) => {
    try {
      if (typeof c.isDisposed !== 'function' || !c.isDisposed()) c.dispose();
    } catch (e) {
      /* ignore */
    }
  });
  charts.clear();
}

/** 在组合式组件中注册：卸载时自动 dispose 本组件创建的图表 */
export function useChartCleanup(...refs) {
  onBeforeUnmount(() => {
    refs.forEach((r) => {
      const c = r && r.value !== undefined ? r.value : r;
      if (Array.isArray(c)) c.forEach(disposeChart);
      else disposeChart(c);
    });
  });
}
