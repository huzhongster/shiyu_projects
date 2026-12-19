<script setup>
import {
  computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch,
} from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import {
  getTsAnomalies, getTsAnomalyRules, getTsChart, getTsLiveScan, getTsPoints, getTsSamples,
} from '@/api';
import { mountChart, useChartCleanup } from '@/utils/chart';
import {
  PARAM_META, buildScopeOption, sparkAreaPath, sparkPath,
} from '@/utils/tsChart';
import {
  coverageMinutes, fmtClock, levelClass, mergeFindings, parseClock, seedSlowEvents,
} from '@/utils/tsEvents';
import {
  buildSegmentBars, buildTimelinePoints, dedupeSegments, msAtRatio, ratioAt, resolveSegmentAt,
  segmentGroup, tickLabel, timelineBounds,
} from '@/utils/tsTimeline';
import { fmtNum } from '@/utils/format';
import { useReplayClock } from '@/composables/useReplayClock';
import { useTsStream } from '@/composables/useTsStream';
import TsEventFeed from './components/TsEventFeed.vue';
import TsFleetRadar from './components/TsFleetRadar.vue';
import TsEvidenceDrawer from './components/TsEvidenceDrawer.vue';

const { t, lang } = useLocale();
const route = useRoute();
const router = useRouter();

const FAST_METHODS = 'limit,outlier,jitter,ajit,stuck';
const SLOW_METHODS = 'limit,jitter,ajit,outlier,drift,stuck';
const WINDOWS = [
  { v: 30, label: '30 分钟' },
  { v: 60, label: '1 小时' },
  { v: 360, label: '6 小时' },
  { v: 1440, label: '24 小时' },
];
const SPEEDS = [60, 600, 3600];
const DAY_MS = 86_400_000;

const ui = reactive({
  entity: '',
  param: 'bearing_temp_c',
  mode: 'replay',
  win: 60,
  scope: 'all',
  pickerOpen: false,
  search: '',
});
const clock = useReplayClock({ initial: Date.now(), speed: 60, playing: true });
const { cursor, playing, speed } = clock;

const groups = ref([]);
const groupsLoading = ref(true);
const chart = ref(null);
const chartError = ref('');
const chartBusy = ref(false);
const chartStartMs = ref(0);
const chartEndMs = ref(0);
const slow = ref(null);
const slowError = ref('');
const slowLoading = ref(false);
const trackEl = ref(null);
const selectedSegment = ref(null);
const hoverSegment = ref(null);
const chartCursorMs = ref(0);
const rules = ref([]);
const ruleMeta = ref({ nature: '', version: '', tuningNote: '' });
const samplesMap = ref({});
const events = ref([]);
const chartInst = ref(null);
const chartEl = ref(null);
const drawer = reactive({ open: false, event: null, evidence: null, loading: false });
const bootstrapped = ref(false);
const resyncReplay = ref(false);
const nowText = ref(fmtClock(Date.now()));

useChartCleanup(chartInst);

const scanWindow = computed(() => Math.max(30, Math.min(ui.win, 60)));

const deviceList = computed(() => (groups.value || []).flatMap((g) => (
  (g.devices || []).map((d) => ({ ...d, group: g.group }))
)));

const deviceByEntity = computed(() => {
  const map = new Map();
  for (const d of deviceList.value) map.set(d.entity, d);
  return map;
});

const focus = computed(() => deviceList.value.find((d) => d.entity === ui.entity) || deviceList.value[0] || null);
const points = computed(() => (focus.value && focus.value.points) || []);
const currentPoint = computed(() => points.value.find((p) => p.param === ui.param) || points.value[0] || null);
const paramMeta = computed(() => PARAM_META.find((m) => m.param === (currentPoint.value && currentPoint.value.param)) || { label: ui.param, unit: '', color: '#52779E' });
const focusSeries = computed(() => {
  const entity = focus.value && focus.value.entity;
  return (snapshot.value && snapshot.value.series ? snapshot.value.series : []).filter((s) => s.entity === entity);
});

const scan = useTsStream(async () => {
  const params = {
    window_minutes: scanWindow.value,
    baseline_hours: 2,
    methods: FAST_METHODS,
    include_series: 1,
    max_series: 800,
    max_findings: 200,
    anchor: ui.mode === 'live' ? 'now' : 'data_end',
  };
  if (ui.mode === 'replay' && bootstrapped.value && !resyncReplay.value) params.cursor = fmtClock(cursor.value);
  return getTsLiveScan(params, { timeout: 10_000 });
}, { interval: 2000 });

const snapshot = scan.snapshot;
const snapError = scan.error;

const filteredGroups = computed(() => {
  const kw = ui.search.trim().toLowerCase();
  if (!kw) return groups.value;
  return (groups.value || [])
    .map((g) => ({
      ...g,
      devices: (g.devices || []).filter((d) => [
        d.name, d.deviceCode, d.station, d.entity,
      ].some((x) => String(x || '').toLowerCase().includes(kw))),
    }))
    .filter((g) => g.devices.length);
});

const dataEndMs = computed(() => parseClock(snapshot.value && snapshot.value.dataEnd) || null);
const datasetEndMs = ref(0);
const dataClock = computed(() => {
  if (ui.mode === 'live') return (snapshot.value && snapshot.value.cursor) || nowText.value;
  return fmtClock(cursor.value);
});
const modeLabel = computed(() => (ui.mode === 'live' ? t('生产真时钟') : t('仿真回放')));
const lagMinutes = computed(() => (snapshot.value && snapshot.value.lagMinutes != null ? snapshot.value.lagMinutes : null));
const clockDetail = computed(() => (ui.mode === 'live'
  ? `${t('滞后')} ${lagMinutes.value == null ? '—' : lagMinutes.value} min`
  : t('数据时钟')));

const banner = computed(() => {
  if (snapError.value) return { tone: 'error', text: `${t('数据加载失败')}：${snapError.value}` };
  if (snapshot.value && (snapshot.value.stale || snapshot.value.available === false)) {
    return { tone: 'warn', text: snapshot.value.reason || t('检测降级：显示上一批成功结果') };
  }
  if (ui.mode === 'live' && lagMinutes.value != null && lagMinutes.value > 5) {
    return { tone: 'warn', text: t('生产数据滞后 {n} 分钟，请检查采集链路', { n: lagMinutes.value }) };
  }
  return null;
});

const replayNote = computed(() => {
  if (ui.mode === 'live') return '';
  return t('仿真回放：数据时钟 {time}，不是当前真实时间', { time: (snapshot.value && snapshot.value.dataEnd) || dataClock.value });
});

const focusVerdict = computed(() => {
  const entity = focus.value && focus.value.entity;
  const rows = ((snapshot.value && snapshot.value.findings) || []).filter((f) => f.entity === entity);
  const rank = { 红灯: 3, 判异: 2, 预警: 1, 正常: 0 };
  let worst = null;
  for (const f of rows) {
    if (!worst || (rank[f.level] || 0) > (rank[worst.level] || 0)) worst = f;
  }
  if (worst) return { level: worst.level, label: worst.ruleName ? t(worst.ruleName) : worst.ruleCode, param: worst.param };
  const s = focusSeries.value.find((x) => x.param === ui.param) || focusSeries.value[0];
  return {
    level: (s && s.verdict) || '正常',
    label: (s && s.verdict && s.verdict !== 'normal') ? t('窗口内存在阈值/形态预警') : t('无命中'),
    param: (s && s.param) || ui.param,
  };
});

const VERDICT_LABELS = {
  normal: '正常', warning: '预警', abnormal: '判异', alarm: '红灯', insufficient: '样本不足',
};
const verdictLabel = (value) => t(VERDICT_LABELS[value] || value || '正常');

const abnormalPct = computed(() => {
  if (!snapshot.value) return 0;
  const end = parseClock(snapshot.value.cursor) || cursor.value;
  const start = end - scanWindow.value * 60_000;
  const entity = focus.value && focus.value.entity;
  const segs = chartSegments.value.length
    ? chartSegments.value
    : events.value.filter((e) => e.origin === 'live' && e.entity === entity && e.param === ui.param);
  const mins = coverageMinutes(segs, start, end);
  return Math.max(0, Math.min(100, Math.round((mins / scanWindow.value) * 100)));
});

const activeCount = computed(() => events.value.filter((e) => e.origin === 'live' && e.status === 'ongoing').length);
const latency = computed(() => (snapshot.value ? snapshot.value.computeMs : null));
const scanned = computed(() => (snapshot.value ? snapshot.value.scanned : 0));

const VERDICT_RANK = { normal: 0, warning: 1, abnormal: 2, alarm: 3 };
const LEVEL_VERDICT = { 预警: 'warning', 判异: 'abnormal', 红灯: 'alarm' };
const chartVerdict = computed(() => {
  let level = (chart.value && chart.value.summary && chart.value.summary.verdict) || 'normal';
  const s = focusSeries.value.find((x) => x.param === ui.param);
  const scanned = (s && s.verdict) || 'normal';
  if ((VERDICT_RANK[scanned] || 0) > (VERDICT_RANK[level] || 0)) level = scanned;
  for (const p of focusScanPoints.value) {
    const hit = LEVEL_VERDICT[p.level];
    if (hit && (VERDICT_RANK[hit] || 0) > (VERDICT_RANK[level] || 0)) level = hit;
  }
  return level;
});
const chartPointCount = computed(() => (chart.value && chart.value.count) || 0);
const chartProfile = computed(() => (chart.value && chart.value.profile === 'decimated' ? t('降采样') : t('原始')));
const chartSegments = computed(() => (chart.value && chart.value.segments) || []);
const focusScanPoints = computed(() => {
  const entity = focus.value && focus.value.entity;
  return events.value
    .filter((e) => e.origin === 'live' && e.entity === entity && e.param === ui.param
      && Number.isFinite(Number(e.value)))
    .map((e) => ({ tsMs: e.startMs, value: Number(e.value), level: e.level }));
});
const slowSegments = computed(() => dedupeSegments((slow.value && slow.value.segments) || []));
const slowSource = computed(() => (slow.value && slow.value.source) || '');

const timelineRange = computed(() => timelineBounds(
  slow.value,
  datasetEndMs.value || dataEndMs.value || cursor.value || null,
));
const timelineStart = computed(() => timelineRange.value.startMs);
const timelineEnd = computed(() => timelineRange.value.endMs);
const timelineSpanMs = computed(() => timelineRange.value.spanMs);
const timelineValid = computed(() => timelineRange.value.valid);
const timelineTicks = computed(() => {
  if (!timelineValid.value) return [];
  const span = timelineSpanMs.value;
  // 7 天窗口用 8 个刻度（正好 24h 一格），避免等分刻度把某一天跳过去
  const count = span >= 2 * DAY_MS ? Math.max(2, Math.round(span / DAY_MS) + 1) : 7;
  return Array.from({ length: count }, (_, i) => timelineStart.value + (span * i) / (count - 1));
});
const timelineTickText = (ms) => tickLabel(ms, timelineSpanMs.value, fmtClock);
const timelineTickStyle = (tick) => {
  const ratio = ratioAt(tick, timelineStart.value, timelineEnd.value);
  const left = `${ratio * 100}%`;
  if (ratio <= 0.06) return { left, transform: 'translateX(0)' };
  if (ratio >= 0.94) return { left, transform: 'translateX(-100%)' };
  return { left, transform: 'translateX(-50%)' };
};
const xOnTimeline = (ms) => ratioAt(ms, timelineStart.value, timelineEnd.value) * 1000;

function segmentKey(seg) {
  return seg ? `${seg.startMs}|${seg.endMs}|${seg.type || ''}` : '';
}
function sameSegment(a, b) {
  return !!a && !!b && segmentKey(a) === segmentKey(b);
}
const timelineBars = computed(() => buildSegmentBars(
  slowSegments.value, timelineStart.value, timelineEnd.value,
).map((bar) => ({
  ...bar,
  key: segmentKey(bar),
  top: 20 + bar.lane * 22,
  selected: sameSegment(bar, selectedSegment.value),
})));
const timelineMarkers = computed(() => buildTimelinePoints(
  (slow.value && slow.value.points) || [], slowSegments.value,
).map((point) => ({
  ...point,
  key: `p|${point.tsMs}|${point.type || ''}`,
  x: xOnTimeline(point.tsMs),
  y: 89,
})));
const timelineLegend = computed(() => {
  const counts = { limit: 0, jitter: 0, drift: 0, stuck: 0, point: timelineMarkers.value.length };
  for (const seg of slowSegments.value) {
    const key = segmentGroup(seg.type);
    if (key in counts) counts[key] += 1;
  }
  return ['limit', 'jitter', 'drift', 'stuck', 'point']
    .map((key) => ({ key, count: counts[key] }))
    .filter((item) => item.count > 0);
});
const timelineWindowBand = computed(() => {
  if (!timelineValid.value || !chartStartMs.value || !chartEndMs.value) return null;
  const x = xOnTimeline(chartStartMs.value);
  const right = xOnTimeline(chartEndMs.value);
  if (!(right > x)) return null;
  return { x, width: Math.min(1000 - x, Math.max(2.5, right - x)) };
});
const scrub = reactive({ active: false, visible: false, ratio: 0, ms: 0, beforeMs: 0 });
let scrubTimer = 0;
let scrubFrame = 0;
const scrubMs = computed(() => scrub.ms || cursor.value);
const scrubToleranceMs = computed(() => Math.max(60_000, timelineSpanMs.value / 800));
const scrubSegment = computed(() => hoverSegment.value || resolveSegmentAt(
  slowSegments.value, scrubMs.value, scrubToleranceMs.value,
));
const scrubPoint = computed(() => {
  if (scrubSegment.value) return null;
  return timelineMarkers.value.find(
    (point) => Math.abs(point.tsMs - scrubMs.value) <= scrubToleranceMs.value,
  ) || null;
});
const cursorRatio = computed(() => ratioAt(cursor.value, timelineStart.value, timelineEnd.value));
function edgeStyle(ratio, threshold) {
  const left = `${Math.max(0, Math.min(1, ratio)) * 100}%`;
  if (ratio <= threshold) return { left, transform: 'translateX(0)' };
  if (ratio >= 1 - threshold) return { left, transform: 'translateX(-100%)' };
  return { left, transform: 'translateX(-50%)' };
}
const scrubTipStyle = computed(() => edgeStyle(scrub.ratio, 0.2));
const cursorTagStyle = computed(() => edgeStyle(cursorRatio.value, 0.08));
const timelineCoarse = computed(() => !!(slow.value && slow.value.coarse));

function timelineHint() {
  if (slowLoading.value) return t('加载检测段…');
  if (slowError.value) return `${t('检测段加载失败')}：${slowError.value}`;
  return t('点击或拖动定位回放；点击色块回放整段；悬停查看详情');
}
function timelineEmptyText() {
  if (slowLoading.value) return t('加载检测段…');
  if (slowError.value) return t('检测段加载失败');
  return t('该测点近 7 天无检测段');
}
function timelineLegendLabel(key) {
  return {
    limit: t('越限'), jitter: t('抖动'), drift: t('趋势漂移'),
    stuck: t('卡滞/缺测'), point: t('孤立点'),
  }[key] || key;
}
function timelineLegendClass(key) {
  return {
    limit: 'tsa-seg-limit_high', jitter: 'tsa-seg-jitter', drift: 'tsa-seg-drift',
    stuck: 'tsa-seg-stuck', point: 'tsa-timeline__point-swatch',
  }[key] || 'tsa-seg-stuck';
}
function pointMarkerClass(type) {
  return String(type || '').startsWith('limit') ? 'is-limit' : 'is-outlier';
}
function segmentRange(seg) {
  if (!seg) return '';
  const a = fmtClock(seg.startMs);
  const b = fmtClock(seg.endMs);
  const sameDay = a.slice(0, 10) === b.slice(0, 10);
  return `${a.slice(5, 16)} – ${sameDay ? b.slice(11, 16) : b.slice(5, 16)}`;
}
function onSegmentKey(event, seg) {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  event.preventDefault();
  event.stopPropagation();
  seekToSegment(seg);
}
function seekToPoint(point) {
  seekTo(point.tsMs, { center: true });
}

const SEG_LABELS = {
  limit_high: '越上限', limit_low: '越下限', drift: '趋势漂移', jitter: '抖动',
  abnormal_jitter: '异常抖动', outlier: '野值', stuck: '卡滞', shift: '台阶突变',
};
const recentSegments = computed(() => slowSegments.value
  .slice()
  .sort((a, b) => b.startMs - a.startMs)
  .slice(0, 5));
const segLabel = (type) => t(SEG_LABELS[type] || type);

const ruleOf = (code) => (rules.value || []).find((r) => r.code === code) || null;

function verdictOf(param) {
  const entity = focus.value && focus.value.entity;
  const s = ((snapshot.value && snapshot.value.series) || []).find((x) => x.entity === entity && x.param === param);
  return (s && s.verdict) || '';
}

function pointLabel(p) {
  return p && p.label ? p.label : ui.param;
}

function pointColor(p) {
  const meta = PARAM_META.find((m) => m.param === (p && p.param));
  return (meta && meta.color) || '#52779E';
}

function sampleOf(param) {
  return samplesMap.value[param] || { samples: [], stats: {} };
}

function lastValue(p) {
  const s = sampleOf(p.param).samples;
  return s.length ? fmtNum(s[s.length - 1].value) : '—';
}

function sparkOf(p) {
  return sparkPath((sampleOf(p.param).samples || []).map((x) => x.value), 132, 34, 3);
}

function sparkAreaOf(p) {
  return sparkAreaPath((sampleOf(p.param).samples || []).map((x) => x.value), 132, 34, 3);
}

function renderChart() {
  if (!chartEl.value) return;
  const option = buildScopeOption({
    rows: (chart.value && chart.value.series) || [],
    chart: chart.value || {},
    unit: (chart.value && chart.value.unit) || paramMeta.value.unit,
    cursorMs: chartCursorMs.value || cursor.value,
    selectedSegment: selectedSegment.value,
    scanPoints: focusScanPoints.value,
    t,
  });
  chartInst.value = mountChart(chartEl.value, option, { notMerge: true });
}

async function loadPoints() {
  groupsLoading.value = true;
  try {
    const data = await getTsPoints({ source: 'equip', live: 0 }, { timeout: 10_000 });
    groups.value = (data && data.groups) || [];
    if (!groups.value.length) return;
    const all = deviceList.value;
    const preferred = all.find((d) => d.entity === 'd_spmt02_eau102fan061_ma1')
      || all.find((d) => (d.points || []).some((p) => p.param === 'bearing_temp_c'))
      || all[0];
    ui.entity = preferred.entity;
    const bp = (preferred.points || []).find((p) => p.param === 'bearing_temp_c');
    ui.param = (bp && bp.param) || (preferred.points[0] && preferred.points[0].param) || 'bearing_temp_c';
  } catch (e) {
    chartError.value = e.message || String(e);
  } finally {
    groupsLoading.value = false;
  }
}

async function loadChart({ center = false, spanMs = null } = {}) {
  const device = focus.value;
  const point = currentPoint.value;
  if (!device || !point) return;
  const anchor = cursor.value;
  const span = Math.max(60_000, Number(spanMs) || ui.win * 60_000);
  let start = center ? anchor - span / 2 : anchor - span;
  let end = center ? anchor + span / 2 : anchor;
  const range = timelineRange.value;
  if (range.valid) {
    if (end > range.endMs) {
      end = range.endMs;
      start = end - span;
    }
    if (start < range.startMs) {
      start = range.startMs;
      end = Math.min(range.endMs, start + span);
    }
  }
  start = Math.floor(start / 1000) * 1000;
  end = Math.floor(end / 1000) * 1000;
  const mine = (loadChart.seq || 0) + 1;
  loadChart.seq = mine;
  chartBusy.value = true;
  chartError.value = '';
  try {
    const data = await getTsChart({
      entity: device.entity,
      param: point.param,
      start: fmtClock(start),
      end: fmtClock(end),
      run_state: 1,
      methods: FAST_METHODS,
      max_points: 1200,
    }, { timeout: 8000 });
    if (mine !== loadChart.seq) return;
    chartStartMs.value = start;
    chartEndMs.value = end;
    chartCursorMs.value = anchor;
    chart.value = data;
    await nextTick();
    renderChart();
  } catch (e) {
    if (mine === loadChart.seq) chartError.value = e.message || String(e);
  } finally {
    if (mine === loadChart.seq) chartBusy.value = false;
  }
}

async function loadSlow() {
  const device = focus.value;
  const point = currentPoint.value;
  if (!device || !point) return;
  const mine = (loadSlow.seq || 0) + 1;
  loadSlow.seq = mine;
  slowLoading.value = true;
  try {
    const data = await getTsAnomalies({
      entity: device.entity,
      param: point.param,
      days: 7,
      run_state: 1,
      methods: SLOW_METHODS,
      include_samples: 0,
      mode: ui.mode === 'live' ? 'live' : 'auto',
    }, { timeout: 10_000 });
    if (mine !== loadSlow.seq) return;
    slow.value = data;
    slowError.value = '';
    const bounds = timelineBounds(data, datasetEndMs.value || dataEndMs.value || cursor.value);
    if (bounds.valid) clock.setBounds(bounds.startMs, bounds.endMs);
    selectedSegment.value = null;
    hoverSegment.value = null;
    const seeded = seedSlowEvents(data.segments || [], {
      entity: device.entity,
      param: point.param,
      unit: data.unit || '',
    });
    events.value = [...events.value.filter((e) => e.origin === 'live'), ...seeded];
  } catch (e) {
    if (mine === loadSlow.seq) {
      slow.value = null;
      slowError.value = e.message || String(e);
    }
  } finally {
    if (mine === loadSlow.seq) slowLoading.value = false;
  }
}

async function loadRules() {
  try {
    const data = await getTsAnomalyRules({});
    rules.value = (data && data.rules) || [];
    ruleMeta.value = {
      nature: (data && data.nature) || '',
      version: (data && data.version) || '',
      tuningNote: (data && data.tuningNote) || '',
    };
  } catch (e) {
    /* 规则字典只影响说明，不影响检测 */
  }
}

async function loadSamples() {
  const device = focus.value;
  if (!device) return;
  const end = Math.floor(cursor.value / 1000) * 1000;
  const start = end - 60 * 60_000;
  const mine = (loadSamples.seq || 0) + 1;
  loadSamples.seq = mine;
  const rows = await Promise.all((device.points || []).map(async (p) => {
    try {
      const data = await getTsSamples({
        entity: device.entity,
        param: p.param,
        start: fmtClock(start),
        end: fmtClock(end),
        profile: 'decimated',
        max_points: 32,
      }, { timeout: 8000 });
      return [p.param, { samples: (data && data.samples) || [], stats: (data && data.stats) || {} }];
    } catch (e) {
      return [p.param, { samples: [], stats: {} }];
    }
  }));
  if (mine === loadSamples.seq) samplesMap.value = Object.fromEntries(rows);
}

async function refreshAll() {
  await scan.poll();
  await Promise.all([loadChart(), loadSlow(), loadSamples()]);
}

function selectDevice(device) {
  ui.entity = device.entity;
  const bp = (device.points || []).find((p) => p.param === 'bearing_temp_c');
  if (bp) ui.param = bp.param;
  ui.pickerOpen = false;
  ui.search = '';
}

function togglePlay() {
  if (ui.mode === 'live') {
    ui.mode = 'replay';
    if (datasetEndMs.value || dataEndMs.value) clock.seek(datasetEndMs.value || dataEndMs.value);
  }
  const end = datasetEndMs.value || dataEndMs.value;
  if (!playing.value && end && cursor.value >= end - 1000) {
    clock.seek(end - ui.win * 60_000);
  }
  clock.toggle();
  syncQuery();
}

function setMode(mode) {
  if (ui.mode === mode) return;
  ui.mode = mode;
  selectedSegment.value = null;
  if (mode === 'live') {
    playing.value = false;
    clock.stop();
  } else {
    if (datasetEndMs.value || dataEndMs.value) clock.seek(datasetEndMs.value || dataEndMs.value);
    resyncReplay.value = true;
    playing.value = true;
    clock.start();
  }
  scan.poll();
  if (mode === 'replay') refreshAll();
  syncQuery();
}

/** 从实时/播放态切入回放；不触发 resyncReplay，避免快照轮询把用户点击拉回数据末端。 */
function enterReplayAt(ms) {
  if (ui.mode !== 'replay') {
    ui.mode = 'replay';
    resyncReplay.value = false;
    scan.poll();
  }
  playing.value = false;
  clock.stop();
  clock.seek(ms);
}

function seekTo(ms, { center = true, spanMs = null, keepSelected = false } = {}) {
  if (!keepSelected) selectedSegment.value = null;
  enterReplayAt(ms);
  loadChart({ center, spanMs });
  syncQuery();
}

/** 点击历史段/色块：窗口以段中点为中心，并保证整个段落在图表窗口内。 */
function seekToSegment(seg) {
  if (!seg || seg.startMs == null || seg.endMs == null) return;
  const duration = Math.max(0, seg.endMs - seg.startMs);
  scrub.visible = false;
  hoverSegment.value = null;
  selectedSegment.value = seg;
  seekTo(seg.startMs + duration / 2, {
    center: true,
    spanMs: Math.max(ui.win * 60_000, duration + 10 * 60_000),
    keepSelected: true,
  });
}

function timelinePoint(event) {
  const track = trackEl.value;
  if (!track || !timelineValid.value) return null;
  const rect = track.getBoundingClientRect();
  if (!rect.width) return null;
  const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
  const raw = timelineStart.value + ratio * timelineSpanMs.value;
  const ms = Math.min(timelineEnd.value, Math.max(
    timelineStart.value,
    Math.round(raw / 60_000) * 60_000,
  ));
  return { ratio: ratioAt(ms, timelineStart.value, timelineEnd.value), ms };
}

function onTimelineEnter(event) {
  if (!timelineValid.value) return;
  scrub.visible = true;
  updateScrub(event);
}

function flushScrub() {
  if (scrubTimer) {
    clearTimeout(scrubTimer);
    scrubTimer = 0;
  }
  if (scrubFrame) {
    cancelAnimationFrame(scrubFrame);
    scrubFrame = 0;
  }
  loadChart({ center: true });
  syncQuery();
}

function scrubTo(ms, immediate = false) {
  enterReplayAt(ms);
  selectedSegment.value = null;
  if (immediate) {
    flushScrub();
    return;
  }
  if (!scrubTimer) {
    scrubTimer = window.setTimeout(() => {
      scrubTimer = 0;
      loadChart({ center: true });
      syncQuery();
    }, 90);
  }
}

function updateScrub(event) {
  const point = timelinePoint(event);
  if (!point) return;
  scrub.ratio = point.ratio;
  scrub.ms = point.ms;
  scrub.visible = true;
}

function onTimelineDown(event) {
  if (!timelineValid.value) return;
  if (event.button != null && event.button !== 0) return;
  if (event.isPrimary === false) return;
  event.preventDefault();
  scrub.beforeMs = cursor.value;
  updateScrub(event);
  scrub.active = true;
  hoverSegment.value = null;
  if (trackEl.value && trackEl.value.focus) trackEl.value.focus();
  if (trackEl.value && trackEl.value.setPointerCapture) {
    trackEl.value.setPointerCapture(event.pointerId);
  }
  scrubTo(scrub.ms);
}

function onTimelineMove(event) {
  if (!timelineValid.value) return;
  if (scrub.active && event.isPrimary === false) return;
  updateScrub(event);
  if (!scrub.active) return;
  if (scrubFrame) return;
  scrubFrame = requestAnimationFrame(() => {
    scrubFrame = 0;
    scrubTo(scrub.ms);
  });
}

function releaseCapture(event) {
  const track = trackEl.value;
  if (track && track.releasePointerCapture && track.hasPointerCapture
    && track.hasPointerCapture(event.pointerId)) {
    track.releasePointerCapture(event.pointerId);
  }
}

function onTimelineUp(event) {
  if (!scrub.active) return;
  if (event.clientX != null) updateScrub(event);
  scrub.active = false;
  releaseCapture(event);
  scrubTo(scrub.ms, true);
}

function onTimelineCancel(event) {
  if (!scrub.active) return;
  scrub.active = false;
  scrub.visible = false;
  releaseCapture(event);
  // 系统手势取消时回到按下前的位置，不按取消事件的坐标提交
  seekTo(scrub.beforeMs || cursor.value, { center: true });
}

function onTimelineLeave() {
  hoverSegment.value = null;
  if (!scrub.active) scrub.visible = false;
}

function onTimelineKey(event) {
  if (!timelineValid.value) return;
  const key = event.key;
  const handled = ['ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown'].includes(key);
  if (!handled) return;
  event.preventDefault();
  event.stopPropagation();
  const step = event.shiftKey ? 3_600_000 : 300_000;
  const page = Math.max(timelineSpanMs.value / 8, step * 2);
  let target = cursor.value;
  if (key === 'ArrowLeft') target -= step;
  else if (key === 'ArrowRight') target += step;
  else if (key === 'Home') target = timelineStart.value;
  else if (key === 'End') target = timelineEnd.value;
  else if (key === 'PageUp') target += page;
  else if (key === 'PageDown') target -= page;
  seekTo(target, { center: true });
}

function selectCell(cell) {
  const device = deviceByEntity.value.get(cell.entity);
  if (!device) return;
  ui.entity = device.entity;
  ui.param = cell.param;
}

async function openEvent(event) {
  drawer.open = true;
  drawer.event = event;
  drawer.evidence = null;
  drawer.loading = true;
  const device = deviceByEntity.value.get(event.entity) || focus.value;
  if (device) {
    ui.entity = device.entity;
    if (event.param) ui.param = event.param;
  }
  const start = event.startMs - 5 * 60_000;
  const end = event.endMs + 5 * 60_000;
  try {
    const data = await getTsSamples({
      entity: event.entity || (device && device.entity),
      param: event.param || ui.param,
      start: fmtClock(start),
      end: fmtClock(end),
      profile: 'decimated',
      max_points: 60,
    }, { timeout: 8000 });
    drawer.evidence = data;
  } catch (e) {
    drawer.evidence = null;
  } finally {
    drawer.loading = false;
  }
}

let syncTimer = 0;
function syncQuery() {
  if (!bootstrapped.value) return;
  window.clearTimeout(syncTimer);
  syncTimer = window.setTimeout(() => {
    const query = {
      entity: ui.entity,
      param: ui.param,
      mode: ui.mode,
      speed: String(speed.value),
      win: String(ui.win),
    };
    if (ui.mode === 'replay') query.at = fmtClock(cursor.value);
    const same = Object.keys(query).every((k) => String(route.query[k] || '') === query[k]);
    if (!same) router.replace({ query }).catch(() => {});
  }, 500);
}

function hydrateFromQuery() {
  const q = route.query || {};
  const device = deviceList.value.find((d) => d.entity === q.entity);
  if (device) {
    ui.entity = device.entity;
    if ((device.points || []).some((p) => p.param === q.param)) ui.param = q.param;
  }
  if (q.mode === 'live' || q.mode === 'replay') ui.mode = q.mode;
  if (SPEEDS.includes(Number(q.speed))) clock.setSpeed(Number(q.speed));
  if (WINDOWS.some((w) => w.v === Number(q.win))) ui.win = Number(q.win);
  const at = parseClock(q.at);
  if (at) clock.seek(at);
}

function onKey(event) {
  const tag = (event.target && event.target.tagName) || '';
  if (/input|textarea|select/i.test(tag)) return;
  if (event.key === 'Escape') {
    drawer.open = false;
    ui.pickerOpen = false;
    return;
  }
  if (event.code === 'Space') {
    event.preventDefault();
    togglePlay();
    return;
  }
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    event.preventDefault();
    seekTo(cursor.value + (event.key === 'ArrowLeft' ? -5 : 5) * 60_000);
    return;
  }
  if (event.key === '1') clock.setSpeed(60);
  if (event.key === '2') clock.setSpeed(600);
  if (event.key === '3') clock.setSpeed(3600);
  if (event.key === 'r' || event.key === 'R') refreshAll();
}

let chartTimer = 0;
let samplesTimer = 0;
let clockTicker = 0;
let queryTimer = 0;

function onVisibility() {
  if (document.hidden) {
    scan.stop();
    clock.stop();
  } else {
    scan.start();
    clock.start();
    scan.poll();
  }
}

watch(snapshot, (snap) => {
  if (!snap) return;
  if (snap.available === false) {
    chart.value = null;
    slow.value = null;
    samplesMap.value = {};
    events.value = [];
    playing.value = false;
  }
  if (!datasetEndMs.value) {
    const fixed = parseClock(snap.dataEnd);
    if (fixed) datasetEndMs.value = fixed;
  }
  const end = datasetEndMs.value || parseClock(snap.dataEnd) || parseClock(snap.cursor);
  if (end) {
    clock.setBounds(end - 7 * DAY_MS, end);
    if (resyncReplay.value && snap.available !== false) {
      resyncReplay.value = false;
      clock.seek(end);
      playing.value = true;
      clock.start();
      nextTick(() => {
        loadChart();
        loadSlow();
        loadSamples();
      });
    }
    if (!bootstrapped.value) {
      bootstrapped.value = true;
      if (!route.query.at) clock.seek(end);
      playing.value = true;
      clock.start();
      nextTick(() => {
        loadChart();
        loadSlow();
        loadSamples();
      });
    }
  }
  if (snap.window && snap.window.startMs && snap.window.stopMs) {
    events.value = mergeFindings(events.value, snap.findings || [], snap.window.startMs, snap.window.stopMs);
  }
});

watch(() => [ui.entity, ui.param], () => {
  const device = focus.value;
  if (!device) return;
  if (!(device.points || []).some((p) => p.param === ui.param)) {
    const bp = (device.points || []).find((p) => p.param === 'bearing_temp_c');
    ui.param = (bp && bp.param) || (device.points[0] && device.points[0].param) || ui.param;
    return;
  }
  if (!bootstrapped.value) return;
  events.value = events.value.filter((e) => e.origin === 'live');
  // 切换测点时旧段不能继续挂在时间轴上；加载中显示明确状态
  slow.value = null;
  slowError.value = '';
  selectedSegment.value = null;
  hoverSegment.value = null;
  loadChart();
  loadSlow();
  loadSamples();
  syncQuery();
});

watch(() => ui.win, () => {
  if (bootstrapped.value) loadChart();
  syncQuery();
});

watch(() => [ui.mode, speed.value], () => {
  scan.poll();
  syncQuery();
});

watch(cursor, () => {
  if (ui.mode === 'live') return;
  nowText.value = fmtClock(Date.now());
});

watch(lang, () => {
  renderChart();
});

onMounted(async () => {
  window.addEventListener('keydown', onKey);
  document.addEventListener('visibilitychange', onVisibility);
  await loadPoints();
  hydrateFromQuery();
  scan.start();
  loadRules();
  chartTimer = window.setInterval(() => {
    if (!document.hidden && ui.mode === 'replay' && playing.value) loadChart();
  }, 3500);
  samplesTimer = window.setInterval(() => {
    if (!document.hidden) loadSamples();
  }, 10_000);
  clockTicker = window.setInterval(() => {
    nowText.value = fmtClock(Date.now());
  }, 1000);
  queryTimer = window.setInterval(() => {
    if (!document.hidden && ui.mode === 'replay' && playing.value) syncQuery();
  }, 5000);
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey);
  document.removeEventListener('visibilitychange', onVisibility);
  window.clearInterval(chartTimer);
  window.clearInterval(samplesTimer);
  window.clearInterval(clockTicker);
  window.clearInterval(queryTimer);
  window.clearTimeout(syncTimer);
  if (scrubTimer) window.clearTimeout(scrubTimer);
  if (scrubFrame) cancelAnimationFrame(scrubFrame);
  scan.stop();
  clock.stop();
});
</script>

<template>
  <div class="tsa-page">
    <section class="tsa-hero">
      <div class="tsa-hero__main">
        <div class="tsa-eyebrow">TDengine · 60s {{ t('采样') }} · {{ t('只读') }} · {{ t('检测建议') }}</div>
        <h2>{{ t('设备时序异常实时识别') }}</h2>
        <p>{{ t('以数据末端为起点回放，逐窗检测越限、野值、抖动、漂移与卡滞；点击事件可下钻证据。') }}</p>
      </div>
      <div class="tsa-clock" :class="{ live: ui.mode === 'live', stale: !!banner }">
        <span class="tsa-clock__dot" />
        <div>
          <b>{{ dataClock }}</b>
          <small>{{ modeLabel }} · {{ clockDetail }}</small>
        </div>
      </div>
      <div class="tsa-hero__actions">
        <button type="button" class="btn btn-sm" @click="refreshAll">{{ t('刷新') }}</button>
      </div>
    </section>

    <div v-if="replayNote" class="tsa-note">
      <span class="tsa-note__badge">{{ t('仿真') }}</span>{{ replayNote }}
    </div>
    <div v-if="banner" class="tsa-banner" :class="`is-${banner.tone}`">
      <span>{{ banner.text }}</span>
      <button type="button" class="btn btn-sm" @click="refreshAll">{{ t('重试') }}</button>
    </div>

    <section class="panel tsa-toolbar">
      <div class="tsa-field tsa-picker">
        <label>{{ t('设备') }}</label>
        <button type="button" class="tsa-select" :class="{ open: ui.pickerOpen }" @click.stop="ui.pickerOpen = !ui.pickerOpen">
          <span>{{ focus ? (focus.name || focus.deviceCode) : t('加载中…') }}</span>
          <small>{{ focus ? `${focus.deviceCode} · ${focus.station || t('未标注工段')}` : '' }}</small>
          <i>▾</i>
        </button>
        <div v-if="ui.pickerOpen" class="tsa-picker__pop" @click.stop>
          <input v-model="ui.search" class="tsa-input" :placeholder="t('搜索设备名或编码')" />
          <div class="tsa-picker__list">
            <div v-for="g in filteredGroups" :key="g.group" class="tsa-picker__group">
              <div class="tsa-picker__gname">{{ g.group }}</div>
              <button
                v-for="d in g.devices"
                :key="d.entity"
                type="button"
                class="tsa-picker__item"
                :class="{ on: d.entity === ui.entity }"
                @click="selectDevice(d)"
              >
                <b>{{ d.name || d.deviceCode }}</b>
                <small>{{ d.deviceCode }} · {{ d.station || '—' }}</small>
              </button>
            </div>
            <div v-if="!filteredGroups.length" class="tsa-empty tsa-empty--sm">{{ t('没有匹配设备') }}</div>
          </div>
        </div>
      </div>

      <div class="tsa-field tsa-params">
        <label>{{ t('测点') }}</label>
        <div class="tsa-chips">
          <button
            v-for="p in points"
            :key="p.param"
            type="button"
            class="tsa-chip"
            :class="{ on: p.param === ui.param, muted: p.guard && p.guard.skip }"
            @click="ui.param = p.param"
          >
            <i :style="{ background: pointColor(p) }" />
            <span>{{ t(pointLabel(p)) }}</span>
            <em v-if="verdictOf(p.param)" :class="`v-${levelClass(verdictOf(p.param))}`">{{ verdictLabel(verdictOf(p.param)) }}</em>
          </button>
        </div>
      </div>

      <div class="tsa-field">
        <label>{{ t('窗口') }}</label>
        <div class="tsa-seg">
          <button
            v-for="w in WINDOWS"
            :key="w.v"
            type="button"
            :class="{ on: ui.win === w.v }"
            @click="ui.win = w.v"
          >{{ t(w.label) }}</button>
        </div>
      </div>

      <div class="tsa-field tsa-transport">
        <label>{{ t('回放控制') }}</label>
        <div class="tsa-transport__row">
          <button type="button" class="tsa-play" :aria-label="playing ? t('暂停') : t('播放')" @click="togglePlay">
            {{ playing ? '❚❚' : '▶' }}
          </button>
          <div class="tsa-seg">
            <button
              v-for="s in SPEEDS"
              :key="s"
              type="button"
              :class="{ on: speed === s }"
              @click="clock.setSpeed(s)"
            >{{ s }}×</button>
          </div>
          <div class="tsa-seg">
            <button type="button" :class="{ on: ui.mode === 'replay' }" @click="setMode('replay')">{{ t('回放') }}</button>
            <button type="button" :class="{ on: ui.mode === 'live' }" @click="setMode('live')">{{ t('实时') }}</button>
          </div>
        </div>
      </div>
    </section>

    <section class="tsa-kpis">
      <article class="tsa-kpi" :class="`is-${levelClass(focusVerdict.level)}`">
        <div class="tsa-kpi__label">{{ t('当前判定') }}</div>
        <div class="tsa-kpi__value">
          <b>{{ verdictLabel(focusVerdict.level) }}</b>
          <small>{{ focusVerdict.label }}</small>
        </div>
        <div class="tsa-kpi__foot">{{ focus ? focus.deviceCode : '—' }} · {{ t(paramMeta.label) }}</div>
      </article>
      <article class="tsa-kpi">
        <div class="tsa-kpi__label">{{ t('窗口异常占比') }}</div>
        <div class="tsa-kpi__ring-row">
          <div class="tsa-ring" :style="{ background: `conic-gradient(#CC000C 0 ${abnormalPct}%, #F3F3F3 ${abnormalPct}% 100%)` }">
            <span>{{ abnormalPct }}%</span>
          </div>
          <div class="tsa-kpi__ring-copy">
            <b>{{ scanWindow }} min</b>
            <small>{{ t('事件并集覆盖') }}</small>
          </div>
        </div>
        <div class="tsa-kpi__foot">{{ t('活跃') }} {{ activeCount }} · {{ t('历史段') }} {{ slowSegments.length }}</div>
      </article>
      <article class="tsa-kpi">
        <div class="tsa-kpi__label">{{ t('活跃事件') }}</div>
        <div class="tsa-kpi__value">
          <b>{{ activeCount }}</b>
          <small>{{ t('共') }} {{ events.length }} {{ t('条') }}</small>
        </div>
        <div class="tsa-kpi__foot">{{ t('全厂') }} {{ scanned }} {{ t('序列') }}</div>
      </article>
      <article class="tsa-kpi">
        <div class="tsa-kpi__label">{{ t('检测时延') }}</div>
        <div class="tsa-kpi__value">
          <b>{{ latency == null ? '—' : latency }}</b>
          <small>ms</small>
        </div>
        <div class="tsa-kpi__foot">{{ snapshot && snapshot.cached ? t('缓存命中') : t('实时计算') }} · {{ dataClock }}</div>
      </article>
    </section>

    <section class="tsa-main">
      <article class="panel tsa-scope">
        <header class="tsa-panel-head">
          <div>
            <h3>{{ focus ? `${focus.deviceCode} · ${t(paramMeta.label)}` : t('时序曲线') }}</h3>
            <p>
              {{ fmtClock(chartStartMs) }} ~ {{ fmtClock(chartEndMs) }}
              · {{ chartPointCount }} {{ t('点') }} · {{ chartProfile }}
            </p>
          </div>
          <div class="tsa-scope__meta">
            <span>{{ t('判定') }} <b :class="`v-${levelClass(chartVerdict)}`">{{ verdictLabel(chartVerdict) }}</b></span>
            <span>{{ t('异常段') }} <b>{{ chartSegments.length }}</b></span>
            <span v-if="focusScanPoints.length">{{ t('扫描命中') }} <b class="v-red">{{ focusScanPoints.length }}</b></span>
          </div>
        </header>
        <div class="tsa-scope__stage">
          <div ref="chartEl" class="tsa-scope__canvas" />
          <div v-if="chartBusy && !chart" class="tsa-scope__hint">{{ t('检测中…') }}</div>
          <div v-if="snapshot && snapshot.available === false" class="tsa-scope__empty">{{ t('当前时间窗无数据，切换到回放查看历史') }}</div>
          <div v-if="chartError" class="tsa-scope__error">{{ chartError }}</div>
          <div v-if="chart && chart.summary && chart.summary.insufficient" class="tsa-scope__hint">
            {{ t('窗口内样本不足，无法判定') }}
          </div>
        </div>
        <footer class="tsa-scope__foot">
          <span><i class="tsa-legend-line" />{{ t('实测') }}</span>
          <span><i class="tsa-legend-dot red" />{{ t('越限点') }}</span>
          <span><i class="tsa-legend-dot orange" />{{ t('野值点') }}</span>
          <span><i class="tsa-legend-area" />{{ t('异常区间') }}</span>
          <em>{{ t('游标') }} {{ fmtClock(cursor) }}</em>
        </footer>
      </article>

      <article class="panel tsa-feed-panel">
        <TsEventFeed
          :events="events"
          :focus-entity="focus ? focus.entity : ''"
          :scope="ui.scope"
          :loading="scan.busy.value && !snapshot"
          :active-id="drawer.event ? drawer.event.id : ''"
          @update:scope="ui.scope = $event"
          @select="openEvent"
        />
      </article>
    </section>

    <section class="tsa-secondary">
      <article class="panel tsa-timeline">
        <header class="tsa-panel-head tsa-timeline__head">
          <div>
            <h3>{{ t('近 7 天异常时间轴') }}</h3>
            <p>{{ timelineHint() }}</p>
          </div>
          <div class="tsa-timeline__meta">
            <span class="tsa-mode-pill" :class="ui.mode === 'live' ? 'is-live' : 'is-replay'">
              {{ ui.mode === 'live' ? t('实时') : t('回放') }}
            </span>
            <span v-if="slowSource" class="tag tag-gray">{{ slowSource === 'snapshot' ? t('快照') : t('实时') }}</span>
            <span class="tsa-muted">{{ slowSegments.length }} {{ t('段') }}</span>
          </div>
        </header>
        <div v-if="timelineLegend.length || timelineCoarse || timelineWindowBand" class="tsa-timeline__legend">
          <span v-for="item in timelineLegend" :key="item.key" class="tsa-timeline__legend-item">
            <i :class="timelineLegendClass(item.key)" />
            {{ timelineLegendLabel(item.key) }}<b>{{ item.count }}</b>
          </span>
          <span v-if="timelineWindowBand" class="tsa-timeline__legend-item">
            <i class="tsa-timeline__window-swatch" />{{ t('当前图表窗口') }}
          </span>
          <span v-if="timelineCoarse" class="tsa-timeline__coarse">{{ t('小时聚合：抖动/野值未参与判定') }}</span>
        </div>
        <div v-if="selectedSegment" class="tsa-timeline__selection">
          <span>{{ t('已选检测段') }}：{{ segLabel(selectedSegment.type) }} · {{ segmentRange(selectedSegment) }}</span>
          <button type="button" :aria-label="t('清除选择')" @click="selectedSegment = null">×</button>
        </div>
        <div class="tsa-timeline__wrap">
          <div
            ref="trackEl"
            class="tsa-timeline__track"
            :class="{ 'is-dragging': scrub.active, 'is-disabled': !timelineValid }"
            tabindex="0"
            role="slider"
            aria-orientation="horizontal"
            :aria-label="t('近 7 天异常时间轴')"
            :aria-valuemin="timelineStart"
            :aria-valuemax="timelineEnd"
            :aria-valuenow="cursor"
            :aria-valuetext="fmtClock(cursor)"
            :aria-disabled="!timelineValid"
            @pointerenter="onTimelineEnter"
            @pointermove="onTimelineMove"
            @pointerdown="onTimelineDown"
            @pointerup="onTimelineUp"
            @pointercancel="onTimelineCancel"
            @pointerleave="onTimelineLeave"
            @keydown="onTimelineKey"
          >
            <div class="tsa-timeline__cursor-tag" :style="cursorTagStyle">
              {{ fmtClock(cursor).slice(5, 16) }}
            </div>
            <svg viewBox="0 0 1000 100" preserveAspectRatio="none" class="tsa-timeline__svg" role="img" :aria-label="t('近 7 天异常时间轴')">
              <rect v-if="timelineWindowBand" :x="timelineWindowBand.x" y="10" :width="timelineWindowBand.width" height="80" rx="2" class="tsa-timeline__window-band" />
              <line v-for="(tick, i) in timelineTicks" :key="'g' + i" :x1="xOnTimeline(tick)" y1="10" :x2="xOnTimeline(tick)" y2="90" class="tsa-timeline__grid" />
              <line
                v-if="scrub.visible"
                :x1="scrub.ratio * 1000"
                y1="10"
                :x2="scrub.ratio * 1000"
                y2="90"
                class="tsa-timeline__hover"
              />
              <g
                v-for="bar in timelineBars"
                :key="bar.key"
                class="tsa-timeline__seg"
                :class="[
                  `tsa-seg-${bar.type || 'limit_high'}`,
                  { 'is-selected': bar.selected, 'is-tiny': bar.tiny },
                ]"
                tabindex="0"
                role="button"
                :aria-label="`${segLabel(bar.type)} ${segmentRange(bar)}`"
                @click.stop="seekToSegment(bar)"
                @pointerdown.stop
                @pointerenter="hoverSegment = bar"
                @pointerleave="hoverSegment = null"
                @keydown.enter.stop.prevent="seekToSegment(bar)"
                @keydown.space.stop.prevent="seekToSegment(bar)"
              >
                <title>{{ segLabel(bar.type) }} · {{ segmentRange(bar) }} · {{ t('峰值') }} {{ fmtNum(bar.peak) }}</title>
                <rect :x="bar.hitX" :y="bar.top" :width="bar.hitWidth" height="16" class="tsa-timeline__hit" />
                <rect v-if="!bar.tiny" :x="bar.x" :y="bar.top" :width="bar.visualWidth" height="16" rx="2" class="tsa-timeline__seg-fill" />
                <template v-else>
                  <rect :x="Math.max(0, bar.x - 0.6)" :y="bar.top + 3" width="1.2" height="10" class="tsa-timeline__seg-fill" />
                  <circle :cx="bar.x" :cy="bar.top + 8" r="2.7" class="tsa-timeline__seg-marker" />
                </template>
              </g>
              <g
                v-for="point in timelineMarkers"
                :key="point.key"
                class="tsa-timeline__point"
                :class="pointMarkerClass(point.type)"
                tabindex="0"
                role="button"
                :aria-label="`${segLabel(point.type)} ${fmtClock(point.tsMs)}`"
                @click.stop="seekToPoint(point)"
                @pointerdown.stop
                @keydown.enter.stop.prevent="seekToPoint(point)"
                @keydown.space.stop.prevent="seekToPoint(point)"
              >
                <path :d="`M${point.x},${point.y - 3} L${point.x + 3},${point.y} L${point.x},${point.y + 3} L${point.x - 3},${point.y}Z`" />
              </g>
              <rect :x="xOnTimeline(cursor) - 5" y="2" width="10" height="14" rx="4" class="tsa-timeline__knob" />
              <line :x1="xOnTimeline(cursor)" y1="10" :x2="xOnTimeline(cursor)" y2="94" class="tsa-timeline__cursor" />
            </svg>
            <div v-if="scrub.visible && !selectedSegment" class="tsa-timeline__tip" :style="scrubTipStyle">
              <b>{{ fmtClock(scrubMs).slice(5, 16) }}</b>
              <span v-if="scrubSegment" :class="`v-${levelClass(scrubSegment.level)}`">
                {{ segLabel(scrubSegment.type) }} · {{ segmentRange(scrubSegment) }}
              </span>
              <span v-if="scrubSegment">{{ t('峰值') }} {{ fmtNum(scrubSegment.peak) }}</span>
              <span v-else-if="scrubPoint" :class="`v-${levelClass(scrubPoint.level)}`">
                {{ t('孤立点') }} · {{ segLabel(scrubPoint.type) }} · {{ fmtNum(scrubPoint.value) }}
              </span>
              <span v-else>{{ t('无检测段') }}</span>
            </div>
            <div v-if="!timelineBars.length" class="tsa-timeline__empty">{{ timelineEmptyText() }}</div>
          </div>
          <div class="tsa-timeline__labels">
            <span v-for="(tick, i) in timelineTicks" :key="'t' + i" :style="timelineTickStyle(tick)">{{ timelineTickText(tick) }}</span>
          </div>
          <ul v-if="recentSegments.length" class="tsa-timeline__list">
            <li
              v-for="(seg, i) in recentSegments"
              :key="'s' + i"
              role="button"
              tabindex="0"
              :class="{ 'is-selected': sameSegment(seg, selectedSegment) }"
              :title="`${t('回放至此')} ${fmtClock(seg.startMs)}`"
              @click="seekToSegment(seg)"
              @keydown.enter.prevent="seekToSegment(seg)"
              @keydown.space.prevent="seekToSegment(seg)"
            >
              <i :class="`tsa-seg-${seg.type || 'limit_high'}`" />
              <b>{{ segLabel(seg.type) }}</b>
              <span>{{ segmentRange(seg) }}</span>
              <em>{{ fmtNum(seg.peak) }}</em>
            </li>
          </ul>
        </div>
      </article>

      <article class="panel tsa-radar-panel">
        <header class="tsa-panel-head">
          <div>
            <h3>{{ t('全厂测点矩阵') }}</h3>
            <p>{{ t('按测点分组；点击色点定位设备与测点') }}</p>
          </div>
          <span class="tsa-muted">{{ scanned }} {{ t('序列') }}</span>
        </header>
        <TsFleetRadar :series="snapshot ? snapshot.series : []" :focus-entity="focus ? focus.entity : ''" @select="selectCell" />
      </article>
    </section>

    <section class="panel tsa-beat-panel">
      <header class="tsa-panel-head">
        <div>
          <h3>{{ t('测点心跳') }}</h3>
          <p>{{ t('近 60 分钟降采样 · 10s 刷新') }}</p>
        </div>
        <span class="tsa-muted">{{ points.length }} {{ t('测点') }}</span>
      </header>
      <div class="tsa-beats">
        <button
          v-for="p in points"
          :key="p.param"
          type="button"
          class="tsa-beat"
          :class="{ on: p.param === ui.param }"
          @click="ui.param = p.param"
        >
          <div class="tsa-beat__top">
            <span><i :style="{ background: pointColor(p) }" />{{ t(pointLabel(p)) }}</span>
            <em :class="`v-${levelClass(verdictOf(p.param) || '正常')}`">{{ verdictLabel(verdictOf(p.param)) }}</em>
          </div>
          <div class="tsa-beat__value">{{ lastValue(p) }} <small>{{ p.unit }}</small></div>
          <svg viewBox="0 0 132 34" preserveAspectRatio="none" class="tsa-beat__spark">
            <path :d="sparkAreaOf(p)" class="tsa-beat__area" />
            <path :d="sparkOf(p)" class="tsa-beat__line" />
          </svg>
        </button>
      </div>
    </section>

    <section class="panel tsa-rules">
      <header class="tsa-panel-head">
        <div>
          <h3>{{ t('规则与阈值') }}</h3>
          <p>{{ t('规则字典为建议口径，阈值以 conf/ts_anomaly_rules.json 为准') }}</p>
        </div>
        <span class="tsa-muted">{{ rules.length }} {{ t('条') }} · v{{ ruleMeta.version || '—' }}</span>
      </header>
      <div class="tsa-rules__grid">
        <article v-for="r in rules.slice(0, 9)" :key="r.code" class="tsa-rule">
          <div class="tsa-rule__top"><b>{{ t(r.name) }}</b><code>{{ r.code }}</code></div>
          <div v-if="lang === 'zh-CN'" class="tsa-rule__meta">{{ r.detector }} · {{ r.algorithm }}</div>
          <div v-else class="tsa-rule__meta">{{ r.detector }} · {{ t('阈值规则由服务端规则字典配置') }}</div>
          <div class="tsa-rule__metrics">{{ Object.keys(r.metrics || {}).join(' / ') }}</div>
        </article>
      </div>
    </section>

    <TsEvidenceDrawer
      :open="drawer.open"
      :event="drawer.event"
      :evidence="drawer.evidence"
      :rule="drawer.event ? ruleOf(drawer.event.ruleCode) : null"
      :loading="drawer.loading"
      @close="drawer.open = false"
    />
  </div>
</template>
