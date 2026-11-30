<template>
  <div class="df-trend">
    <div class="search-bar df-trend-head">
      <button class="btn btn-sm" type="button" @click="$emit('back')">{{ t('← 返回网格') }}</button>
      <button class="btn btn-sm" type="button" :disabled="!prev" @click="go(prev)" :title="prev ? prev.label : ''">{{ t('‹ 上一个') }}</button>
      <span class="tag tag-gray" style="min-height: 34px">{{ index + 1 }} / {{ siblings.length }}</span>
      <button class="btn btn-sm" type="button" :disabled="!next" @click="go(next)" :title="next ? next.label : ''">{{ t('下一个 ›') }}</button>
      <span class="df-trend-title">
        <b>{{ point.code || point.key }}</b>
        <span class="df-trend-label">{{ point.label }}</span>
        <span class="df-trend-sub">{{ point.subLabel || point.group }}</span>
      </span>
    </div>

    <div class="df-facts">
      <span class="tag tag-blue">{{ t('单位 {u}', { u: D && D.unit ? D.unit : point.unit || '—' }) }}</span>
      <span class="tag" :class="hasSpecLine(D ? D.spec : point.spec) ? 'tag-blue' : 'tag-gray'">
        {{ t('规格 ') }}{{ specText(D ? D.spec : point.spec) }}</span>
      <span class="tag tag-gray" v-if="D && D.stats.intervalMs">{{ t('平均间隔 {v}', { v: intervalText(D.stats.intervalMs) }) }}</span>
      <span class="tag" :class="guardTagClass(D ? D.guard : point.guard)">
        {{ t((D && D.guard && D.guard.label) || '判定中') }}<template v-if="D && D.guard && D.guard.reason"> · {{ plain(D.guard.reason) }}</template>
      </span>
      <span class="tag tag-gray" v-if="autoThinned">{{ t('已自动降采样') }}</span>
    </div>

    <div class="search-bar">
      <button
        v-for="p in DAY_PRESETS"
        :key="p.days"
        class="btn btn-sm"
        :class="{ 'is-on': days === p.days }"
        type="button"
        @click="days = p.days"
      >{{ t(p.label) }}</button>
      <span class="df-window" v-if="D">
        {{ t('窗口') }} {{ D.window.start }} ~ {{ D.window.stop }}{{ t('（{h} 小时）', { h: D.window.spanHours }) }}
      </span>
    </div>

    <div v-if="err" class="panel">
      <div class="panel-title">{{ t('曲线数据加载失败') }}</div>
      <div style="color: var(--text-dim)">{{ err }}</div>
      <button class="btn btn-sm" style="margin-top: 12px" type="button" @click="load">{{ t('重试') }}</button>
    </div>

    <template v-else>
      <div class="grid df-kpis mb14" v-if="D">
        <div class="kpi-card" v-for="k in kpis" :key="k.label" :class="k.cls">
          <div class="kpi-label">{{ k.label }}</div>
          <div class="kpi-value" style="font-size:var(--fs-lg)">
            {{ k.value }}<span class="unit" v-if="k.unit">{{ k.unit }}</span>
          </div>
          <div class="kpi-foot">{{ k.foot }}</div>
        </div>
      </div>

      <div class="panel mb14">
        <div class="panel-title">
          {{ t('实测曲线') }}{{ D && D.profile === 'decimated' ? t('（{b} 均值降采样）', { b: bucketText }) : '' }}
        </div>
        <div ref="chartEl" class="chart chart-lg"></div>
        <div class="df-note" v-if="loading">{{ t('数据加载中…') }}</div>
      </div>

      <div class="panel" v-if="caveats.length">
        <div class="panel-title">{{ t('口径与限制（后端 notes 原样透出）') }}</div>
        <div class="df-caveat" v-for="(n, i) in caveats" :key="'c' + i">{{ plain(n) }}</div>
      </div>
    </template>
  </div>
</template>

<script setup>
/**
 * 数据底座第 3 层：单点位曲线 + 窗口统计。
 *
 * ## 三个必须遵守的后端契约
 *
 * 1. **时间窗锚点是"数据末端"，不是"今天"**。演示库的数据截止在 2026-11-12，
 *    而演示发生在 2026-11-16。所以预设按钮只传 `days`，让后端从数据末端往前推；
 *    前端**绝不用 `Date.now()` 算起止**，否则页面打开就是一片空白。
 * 2. **超额不静默截断**。`profile=raw` 且点数超过 `max_points` 时后端返回 400，
 *    这里捕获那个 400 自动换 `profile=decimated` 重试，并用"已自动降采样"标签
 *    告知用户看到的不是原始点；KPI 仍取后端全量统计（`stats.n` 是窗口内总数）。
 * 3. **统计值全部来自后端**。`n/mean/sd/min/max/cv/nok` 一个都不在前端重算 ——
 *    前端抽样后自己算标准差，会因为"降采样后只剩 200 点"而算出完全不同的 σ。
 */
import { computed, onMounted, ref, shallowRef, watch } from 'vue';
import { getTsSamples } from '@/api';
import { mountChart, baseAxis, CHART_TEXT, useChartCleanup, disposeChart } from '@/utils/chart';
import {
  DAY_PRESETS,
  count,
  describeError,
  guardTagClass,
  hasSpecLine,
  intervalText,
  num,
  plain,
  specText,
  toLocalText,
} from './shared';
import { useLocale } from '@/i18n';

const { t, lang } = useLocale();

const props = defineProps({
  /** 数据源逻辑名：tightening | tool | env */
  source: { type: String, required: true },
  /** 当前点位行（来自 /ts/points 的 points[]） */
  point: { type: Object, required: true },
  /** 同组点位列，用于上一个/下一个 */
  siblings: { type: Array, default: () => [] },
});
const emit = defineEmits(['back', 'select']);

/** 单次请求点数上限（后端 `max_points` 的默认值，也在这里显式声明） */
const MAX_POINTS = 2000;

const days = ref(7);
const D = ref(null);
const err = ref('');
const loading = ref(false);
const autoThinned = ref(false);
// 上一窗口实测的读数密度（条/天），用于在发请求前预判是否需要降采样
const rowsPerDay = ref(0);
/**
 * 预估读数密度：有实测值用实测值；刚切点位时用点位清单里的 `stats.intervalMs`
 * 反推（首次加载就能选对 profile，不会先撞一次 400）。
 */
const density = computed(() => {
  if (rowsPerDay.value > 0) return rowsPerDay.value;
  const iv = props.point && props.point.stats && props.point.stats.intervalMs;
  return iv > 0 ? 86400000 / iv : 0;
});
const chartEl = ref(null);
// shallowRef：ECharts 实例内部持有大量自引用结构，被 Vue 深度代理后 resize/dispose 会出怪问题
const chart = shallowRef(null);
let seq = 0;

const index = computed(() => props.siblings.findIndex((p) => p.key === props.point.key));
const prev = computed(() => (index.value > 0 ? props.siblings[index.value - 1] : null));
const next = computed(() =>
  index.value >= 0 && index.value < props.siblings.length - 1 ? props.siblings[index.value + 1] : null
);
function go(p) {
  if (p) emit('select', p);
}

const bucketText = computed(() => {
  const ms = (D.value && D.value.bucketMs) || 0;
  return ms ? intervalText(ms) : t('均值');
});

/** 后端 notes 里"口径"类说明直接当脚注用；太长会压页面，截前 4 条 */
const caveats = computed(() => ((D.value && D.value.notes) || []).slice(0, 4));

const kpis = computed(() => {
  const d = D.value;
  if (!d) return [];
  const s = d.stats || {};
  const unit = d.unit || '';
  const out = [
    {
      label: t('窗口内读数'),
      value: count(s.n),
      unit: t('条'),
      foot: d.truncated
        ? t('原始 {a} 条，图上 {b} 点', { a: count(d.totalCount), b: count(d.count) })
        : t('与曲线点数一致'),
    },
    { label: t('均值'), value: num(s.mean, 3), unit, foot: t('窗口内全部读数的算术平均') },
    {
      label: t('标准差 σ(整体)'),
      value: num(s.sd, 3),
      unit,
      foot: s.cv == null ? t('样本不足，未计算变异系数') : `CV ${num(s.cv, 2)}%`,
    },
    { label: t('最小'), value: num(s.min, 3), unit, foot: t('窗口内最小值') },
    { label: t('最大'), value: num(s.max, 3), unit, foot: t('窗口内最大值') },
    { label: t('极差'), value: num(s.range, 3), unit, foot: 'max − min' },
  ];
  // 「有状态」的判断必须看 nStatus>0，不能只看 nok!=null：
  // 设备/环境源 status 字段存在但从不写值，后端会返回 nok=0、nStatus=0、unknown=n，
  // 直接显示「不合格 0 条」会让人误以为这批数据经过了判定且全部合格。
  const hasStatus = s.nok != null && (s.nStatus || 0) > 0;
  if (hasStatus) {
    out.push({
      label: t('不合格读数'),
      value: count(s.nok),
      unit: t('条'),
      foot: t('有判定 {a} 条 · 无判定 {b} 条', { a: count(s.nStatus), b: count(s.unknown) }),
      cls: s.nok > 0 ? 'kpi-danger' : 'kpi-ok',
    });
  } else {
    out.push({
      label: t('中位数'),
      value: num(s.p50, 3),
      unit,
      foot: s.p50 == null ? t('降采样模式下不提供中位数') : t('窗口内 50 分位'),
    });
  }
  return out;
});

function buildOption() {
  const d = D.value;
  const rows = d.samples || [];
  const withStatus = rows.some((r) => r.status === 'NOK');
  const data = rows.map((r) => {
    const item = { value: [r.tsMs, r.value] };
    if (r.status === 'NOK') item.itemStyle = { color: '#CC000C' };
    return item;
  });
  const spec = d.spec || {};
  const marks = [];
  if (hasSpecLine(spec)) {
    marks.push({ yAxis: spec.usl, lineStyle: { color: '#EB6100', type: 'dotted', width: 1 }, label: { formatter: 'USL ' + num(spec.usl, 3), color: '#EB6100', position: 'insideEndTop' } });
    marks.push({ yAxis: spec.lsl, lineStyle: { color: '#EB6100', type: 'dotted', width: 1 }, label: { formatter: 'LSL ' + num(spec.lsl, 3), color: '#EB6100', position: 'insideEndBottom' } });
  }
  if (spec.target != null && spec.limitsValid !== false) {
    marks.push({ yAxis: spec.target, lineStyle: { color: '#1BA86E', type: 'dashed', width: 1 }, label: { formatter: t('目标 ') + num(spec.target, 3), color: '#1BA86E', position: 'insideEndTop' } });
  }
  return {
    backgroundColor: 'transparent',
    textStyle: CHART_TEXT,
    animation: false,
    tooltip: {
      trigger: 'axis',
      formatter: (ps) => {
        const p = ps && ps[0];
        if (!p) return '';
        const raw = rows[p.dataIndex] || {};
        return `${toLocalText(raw.tsMs)}<br/>${num(raw.value, 4)} ${d.unit || ''}` +
          (raw.status ? `<br/>${t('判定 ')}${raw.status}` : '');
      },
    },
    grid: { left: 58, right: 28, top: 26, bottom: 62 },
    dataZoom: [
      { type: 'inside' },
      { type: 'slider', height: 18, bottom: 14, borderColor: 'rgba(71,143,220,0.35)', textStyle: { color: '#666666' } },
    ],
    xAxis: baseAxis({ type: 'time' }),
    yAxis: baseAxis({ type: 'value', scale: true, name: d.unit || '' }),
    series: [
      {
        name: (d.label || props.point.label) + (d.unit ? '（' + d.unit + '）' : ''),
        type: 'line',
        showSymbol: rows.length <= 200,
        symbolSize: 4,
        data,
        lineStyle: { color: '#478FDC', width: 1.4 },
        itemStyle: { color: withStatus ? undefined : '#478FDC' },
        markLine: marks.length ? { symbol: 'none', silent: true, data: marks } : undefined,
      },
    ],
  };
}

function render() {
  const el = chartEl.value;
  if (!el || !D.value) return;
  // 出错后重试会换一个 DOM 节点，旧实例的容器已不在文档里，必须先销毁再挂
  const old = chart.value;
  if (old && old.getDom && old.getDom() !== el) {
    disposeChart(old);
    chart.value = null;
  }
  chart.value = mountChart(el, buildOption(), { notMerge: true });
}

async function load() {
  const my = ++seq;
  loading.value = true;
  err.value = '';
  const base = {
    source: props.source,
    entity: props.point.entity,
    param: props.point.param || undefined,
    days: days.value,
    max_points: MAX_POINTS,
  };
  // 已知读数密度、且这个窗口大概率超上限 —— 直接要降采样，不用先撞一次 400
  if (density.value && density.value * days.value > MAX_POINTS) {
    base.profile = 'decimated';
  }
  try {
    let payload;
    try {
      payload = await getTsSamples(base);
    } catch (e) {
      // 后端对超额是「400 + 可执行 hint」而不是静默截断；这里接住它换降采样
      if (e && e.code === 40001 && /超过单次上限/.test(e.message || '') && base.profile !== 'decimated') {
        payload = await getTsSamples({ ...base, profile: 'decimated' });
      } else {
        throw e;
      }
    }
    if (my !== seq) return;
    autoThinned.value = payload.profile === 'decimated';
    // 用本次窗口实测的密度供下次决策（totalCount 是窗口内原始点数，与 profile 无关）
    const spanH = payload.window && payload.window.spanHours;
    if (spanH > 0 && payload.totalCount > 0) rowsPerDay.value = payload.totalCount / (spanH / 24);
    D.value = payload;
    render();
  } catch (e) {
    if (my !== seq) return;
    err.value = describeError(e);
  } finally {
    if (my === seq) loading.value = false;
  }
}

watch(() => [props.point.key, props.source], () => {
  D.value = null;
  rowsPerDay.value = 0; // 换了点位，密度作废
  load();
});
watch(days, load);

// ECharts 把文案烘进 option，语言切换后必须重建实例
watch(lang, () => {
  if (!D.value) return;
  const old = chart.value;
  if (old) {
    disposeChart(old);
    chart.value = null;
  }
  render();
});

onMounted(load);
useChartCleanup(chart);
</script>
