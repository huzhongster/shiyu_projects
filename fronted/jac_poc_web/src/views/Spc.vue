<template>
  <div v-if="S">
    <template v-if="sub === 'report'">
      <div class="panel"><div class="panel-title">{{ t('自然语言分析报告（自动生成）') }}</div>
        <div class="desc-box" style="white-space:pre-wrap;line-height:1.9">{{ report }}</div></div>
    </template>
    <template v-else>
      <div class="panel mb14">
        <div class="panel-title">{{ t('SPC 控制图与 Cpk 自动计算') }}</div>
        <div class="search-bar">
          <select v-model="cur" class="search-input" style="width:280px" :aria-label="t('选择涂装参数点')">
            <option v-for="p in points" :key="p" :value="p">{{ p }} — {{ pointMeta(p) }}</option>
          </select>
          <span class="tag" :class="stats.cpk >= 1.33 ? 'tag-green' : 'tag-red'" style="min-height:32px;font-size:var(--fs-body)">
            {{ stats.basisName }} = {{ stats.cpk }}（{{ stats.cpk >= 1.33 ? t('能力充足') : t('能力不足') }}）</span>
          <span class="tag tag-gray" style="min-height:32px;font-size:var(--fs-body)">{{ t('样本 n={n} · 均值 {mean} · σ(整体) {sd} · NOK {nok}', { n: stats.n, mean: stats.mean, sd: stats.sd, nok: stats.nok }) }}</span>
        </div>
        <div ref="chartEl" class="chart chart-lg"></div>
      </div>
      <div class="panel">
        <div class="panel-title panel-title--bar">{{ t('判异事件（{n} 起）— 点击红色按钮查看根因与追溯', { n: events.length }) }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('判异ID') }}</th><th>{{ t('规则') }}</th><th>{{ t('触发时间') }}</th><th>{{ t('实测值') }}</th><th>{{ t('级别') }}</th><th>{{ t('关联VIN') }}</th><th>{{ t('操作') }}</th></tr></thead>
          <tbody>
            <tr v-for="e in events" :key="e.id" :class="{ 'row-alarm': e.level === '红灯', 'row-warn': e.level === '判异' }">
              <td>{{ e.id }}</td><td>{{ e.rule }}</td><td>{{ e.time }}</td>
              <td style="font-family:var(--font-num)">{{ e.value }}</td>
              <td><span class="tag" :class="lvlTag(e.level)">{{ tEnum('level', e.level) }}</span></td>
              <td style="font-family:var(--font-num);font-size:var(--fs-sm)">{{ e.vin || '—' }}</td>
              <td><button class="btn btn-alarm btn-sm" @click="showEvent(e)">⚠ {{ t('查看根因') }}</button></td>
            </tr>
            <tr v-if="!events.length"><td colspan="7" style="color:var(--text-dim)">{{ t('该点位窗口内无判异事件') }}</td></tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('SPC 数据加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
    <button class="btn btn-sm" style="margin-top:12px" @click="load">{{ t('重新加载') }}</button>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('SPC 规格限与 Cpk 加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted, watch, nextTick } from 'vue';
import { useRoute } from 'vue-router';
import { getSpcPackage, getSpcSeries, getAlarms, getOverview } from '@/api';
import { PAINT_ALARM_KINDS_CSV } from '@/config/alarmScope';
import { fmtNum, lvlTag } from '@/utils/format';
import { mountChart, baseAxis, CHART_TEXT, useChartCleanup } from '@/utils/chart';
import { spcMarkLines } from '@/utils/spcChart';
import { useLocale } from '@/i18n';
import { tEnum } from '@/i18n/enums';

const { t, lang } = useLocale();
const route = useRoute();

const props = defineProps({ sub: { type: String, default: 'chart' } });
const emit = defineEmits(['show-alarm']);

const S = ref(null);
const err = ref('');
const alarms = ref([]);
const overview = ref(null);
const points = ref([]);
const cur = ref('MQ-03');
const series = ref([]);   // 当前点位的真实时序（[ts, value, 'OK'|'NOK']）
const chartEl = ref(null);
let chart = null;
let seq = 0;              // 点位快速切换时丢弃过期响应

const stats = computed(() => {
  const arr = series.value;
  const vals = arr.map((x) => x[1]);
  const n = vals.length;
  const mean = vals.reduce((a, b) => a + b, 0) / (n || 1);
  const sd = Math.sqrt(vals.reduce((a, b) => a + (b - mean) ** 2, 0) / ((n - 1) || 1));
  const nok = arr.filter((x) => x[2] === 'NOK').length;
  const cpk = S.value ? S.value.cpk[cur.value] : null;
  // 后端同时算 Cpk（组内 σ）与 Ppk（整体 σ），取更保守的那个当决策值，
  // 并用 cpkBasis 告诉页面生效的是哪个 —— 标签写错就会把 Ppk 当成 Cpk。
  const basis = (S.value && S.value.cpkBasis ? S.value.cpkBasis[cur.value] : null) || 'overall';
  return { n, mean: mean.toFixed(2), sd: sd.toFixed(3), cpk, nok, basisName: basis === 'within' ? 'Cpk' : 'Ppk' };
});
const events = computed(() => (S.value.events || []).filter((e) => e.point === cur.value));

function pointMeta(p) {
  const L = S.value.limits[p];
  return L ? L.part + ' · ' + L.station : '';
}

/** 把判异事件挂到同点位的报警（历史剧本优先，其次运行期巡检告警） */
function storyAlarm(e) {
  const point = String(e.point || '').trim();
  const withRoot = alarms.value.filter((a) => a && a.rootCause);
  const exact = withRoot.find((a) => String(a.point || '') === point);
  if (exact) return exact;
  if (point) {
    const related = withRoot.find((a) => [
      a.point, a.deviceCode, a.entity, a.equipment, a.subject, a.title,
    ].some((v) => v && String(v).includes(point)));
    if (related) return related;
  }
  // 没有匹配到带根因的报警时，仍用当前判异事件打开详情弹窗，避免按钮无响应
  return {
    id: e.id,
    level: e.level,
    title: `${e.point || ''} ${e.rule || ''}`.trim() || e.id,
    time: e.time,
    point: e.point,
    source: 'SPC判异',
    status: e.disposition || '待处理',
    rootCause: null,
    trace: null,
    action: null,
  };
}

function render() {
  if (!chartEl.value || props.sub === 'report') return;
  const L = S.value.limits[cur.value] || {};
  const arr = series.value.map((x) => [x[0].slice(5, 16), x[1], x[2]]);
  // 控制限（UCL/CL/LCL）= 实测均值 ± 3σ_within，由后端按窗口现算（`sclUcl/sclCl/sclLcl`）。
  // 规格限（USL/LSL）另画一条更淡的线 —— 两者含义不同，混在一起画会让人以为
  // 「点没出规格就是受控的」，而控制图的用处恰恰是发现「还没超规格但已经偏移」。
  // 线的构造与字段契约都在 `utils/spcChart.js`（纯函数，有单测钉住）；
  // 曾经在这里直接写 `{ yAxis: L.usl }` —— 后端根本没有 usl/lsl 字段，
  // ECharts 报「Invalid markLine data」后整张图只剩坐标轴、没有曲线。
  const { all: lines } = spcMarkLines(L);
  const opt = {
    backgroundColor: 'transparent', textStyle: CHART_TEXT,
    tooltip: { trigger: 'axis' },
    grid: { left: 46, right: 20, top: 30, bottom: 60 },
    dataZoom: [{ type: 'slider', height: 18, bottom: 8, borderColor: 'rgba(82,119,158,0.35)',
                 textStyle: { color: '#666666' } }],
    xAxis: baseAxis({ type: 'category', data: arr.map((x) => x[0]) }),
    yAxis: baseAxis({ type: 'value', scale: true, name: L.unit || '' }),
    graphic: arr.length ? [] : [{
      type: 'text', left: 'center', top: 'middle',
      style: { text: t('该点位在统计窗口内没有涂装参数记录'), fill: '#999999', fontSize: 13 },
    }],
    series: [{
      name: cur.value + ' ' + t('实测值'), type: 'line', showSymbol: true, symbolSize: 5,
      data: arr.map((x) => ({ value: x[1], itemStyle: { color: x[2] === 'NOK' ? '#CC000C' : '#52779E' } })),
      lineStyle: { color: '#52779E', width: 1.5 },
      // 没有曲线就不画参考线：空分类轴上的 markLine 同样可能算不出坐标。
      markLine: lines.length ? { symbol: 'none', data: lines } : undefined,
    }],
  };
  if (!chart) chart = mountChart(chartEl.value, opt);
  else chart.setOption(opt, true);
}

// 自然语言分析报告（全部数字现算，不写死任何点位/日期/根因）
const report = computed(() => {
  const cpk = S.value.cpk || {};
  const lows = Object.entries(cpk).filter(([, v]) => v != null && v < 1.33)
    .sort((a, b) => a[1] - b[1]);
  const ev = S.value.events || [];
  const byLvl = {};
  ev.forEach((e) => { byLvl[e.level] = (byLvl[e.level] || 0) + 1; });
  const byPoint = {};
  ev.forEach((e) => { byPoint[e.point] = (byPoint[e.point] || 0) + 1; });
  const hot = Object.entries(byPoint).sort((a, b) => b[1] - a[1]).slice(0, 3);
  const w = S.value.cpkWindow || {};
  const ov = overview.value || {};
  let out = t('【SPC/CPK 过程质量分析报告 · Cpk 窗口 {a} ~ {b}】', { a: w.start || '—', b: w.stop || '—' }) + '\n\n';
  out += t('一、总体情况：累计生产 {a} 台车、{b} 条涂装参数记录，整体合格率 {c}%，{d} 个涂装参数点平均 Cpk = {e}（低于 1.33 的 {f} 个）。', {
    a: fmtNum(ov.vehicles), b: fmtNum(ov.paintRecords), c: ov.okRate,
    d: Object.keys(cpk).length, e: ov.cpkAvg, f: lows.length,
  }) + '\n\n';
  out += t('二、能力不足点位：') + (lows.length
    ? lows.map(([p, v]) => p + '（Cpk=' + v + '）').join('、') + t('。建议优先核查这些点位的涂料批次波动与设备工艺参数状态。')
    : t('无。')) + '\n\n';
  out += t('三、判异事件：共 {n} 起', { n: ev.length }) + '（' +
    ['红灯', '判异', '预警'].filter((k) => byLvl[k]).map((k) => tEnum('level', k) + ' ' + byLvl[k] + t(' 起')).join(' / ') +
    '）；' + t('集中点位：') + (hot.length ? hot.map(([p, c]) => p + ' ' + c + t(' 起')).join('、') : t('无')) + '。\n\n';
  out += t('四、改进方向：① 对能力不足点位收紧涂料批次关键特性窗口并纳入加严检验；② 缩短判异高发点位所在设备的参数校验周期，并接入设备参数漂移在线比对；③ 对判异点位推广换色清线与工艺参数防错，避免参数偏移导致的色差与膜厚超限。');
  return out;
});

function showEvent(e) {
  const a = storyAlarm(e);
  if (a) emit('show-alarm', a);
}

useChartCleanup({ get value() { return chart; } });

watch(cur, async () => { await loadSeries(); render(); });
// 切语言后重绘（参考线的 USL/目标/LSL 文案是渲染时算好的）
watch(lang, async () => {
  if (!S.value) return;
  await nextTick();
  if (chart) { chart.dispose(); chart = null; }
  render();
});
// 从报告页切回控制图时，chart 容器是重建的 DOM，需要重新挂载
watch(() => props.sub, async (s) => {
  if (s !== 'report') {
    await nextTick();
    if (chart) { chart.dispose(); chart = null; }
    render();
  }
});

async function loadSeries() {
  const my = ++seq;
  try {
    const r = await getSpcSeries(cur.value);
    if (my !== seq) return;            // 已切到别的点位，丢弃
    series.value = (r && r.series) || [];
  } catch (e) {
    if (my === seq) { series.value = []; err.value = t('点位时序加载失败：') + (e.message || e); }
  }
}

async function load() {
  err.value = '';
  try {
    const [pkg, storyAl, inspectAl, ov] = await Promise.all([
      getSpcPackage(),
      getAlarms({ page_size: 200 }).catch(() => []),
      getAlarms({
        pool: 'inspect',
        kind: 'inspect',
        inspect_kind: PAINT_ALARM_KINDS_CSV,
        days: 0,
        page_size: 200,
      }).catch(() => []),
      getOverview().catch(() => null),
    ]);
    S.value = pkg;
    // 历史剧本在前（优先保留原根因/追溯），运行期告警在后兜底同点位根因
    alarms.value = [...(storyAl || []), ...(inspectAl || [])];
    overview.value = ov;
    points.value = Object.keys(pkg.limits || {}).sort();
    // 支持从预警工单/告警直接定位到点位。
    const wanted = String(route.query.point || '').trim();
    if (wanted && points.value.includes(wanted)) cur.value = wanted;
    else if (points.value.length && !points.value.includes(cur.value)) cur.value = points.value[0];
  } catch (e) {
    S.value = null;
    err.value = t('接口调用失败：') + (e.message || e);
    return;
  }
  await loadSeries();
  await nextTick();
  render();
}

onMounted(load);
</script>
