<script setup>
import {
  computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch,
} from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import {
  getTsAnomalies, getTsAnomalyRules, getTsChart, getTsLiveScan, getTsPoints, getTsSamples,
} from '@/api';
import { disposeChart, mountChart, useChartCleanup } from '@/utils/chart';
import {
  PARAM_META, buildScopeOption, sparkAreaPath, sparkPath,
} from '@/utils/tsChart';
import {
  coverageMinutes, fmtClock, levelClass, mergeFindings, parseClock, seedSlowEvents,
} from '@/utils/tsEvents';
import {
  buildSegmentBars, buildTimelinePoints, dedupeSegments, ratioAt, resolveSegmentAt,
  segmentGroup, tickLabel, timelineBounds,
} from '@/utils/tsTimeline';
import { fmtNum } from '@/utils/format';
import { useReplayClock } from '@/composables/useReplayClock';
import { useTsStream } from '@/composables/useTsStream';
import AppModal from '@/components/ui/AppModal.vue';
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
const CHART_LAYERS = ['measured', 'limit', 'outlier', 'segments'];
const LEVELS = ['红灯', '判异', '预警'];

const SECTION_KEY = 'jac.tsanomaly.sections';
const DEFAULT_SECTIONS = { timeline: true, radar: false, heartbeat: true, rules: false };
function readSections() {
  try {
    const saved = JSON.parse(localStorage.getItem(SECTION_KEY) || '{}');
    return { ...DEFAULT_SECTIONS, ...(saved && typeof saved === 'object' ? saved : {}) };
  } catch {
    return { ...DEFAULT_SECTIONS };
  }
}

const ui = reactive({
  entity: '',
  param: 'temp_c',
  mode: 'replay',
  win: 60,
  scope: 'all',
  feedTab: 'live',
  level: '',
  auto: true,
  pickerOpen: false,
  search: '',
});
const clock = useReplayClock({ initial: Date.now(), speed: 60, playing: true });
const { cursor, playing, speed } = clock;

const sections = reactive(readSections());
const chartHidden = reactive({ measured: false, limit: false, outlier: false, segments: false });

const groups = ref([]);
const groupsLoading = ref(true);
const pointsError = ref('');
const chart = ref(null);
const chartError = ref('');
const chartBusy = ref(false);
const chartStartMs = ref(null);
const chartEndMs = ref(null);
const slow = ref(null);
const slowError = ref('');
const slowLoading = ref(false);
const trackEl = ref(null);
const selectedSegment = ref(null);
const hoverSegment = ref(null);
const chartCursorMs = ref(0);
const chartHoverMs = ref(null);
const rules = ref([]);
const ruleMeta = ref({ nature: '', version: '', tuningNote: '' });
const rulesLoading = ref(false);
const rulesError = ref('');
const rulesExpanded = ref(false);
const ruleModal = ref(null);
const samplesMap = ref({});
const samplesLoading = ref(false);
const events = ref([]);
const chartInst = ref(null);
const chartEl = ref(null);
const pickerEl = ref(null);
const pickerTriggerEl = ref(null);
const searchEl = ref(null);
const pickerActive = ref(0);
const shortcutsEl = ref(null);
const shortcutsOpen = ref(false);
const chartPanelEl = ref(null);
const refreshing = ref(false);
const lastRefresh = ref('');
const showingAllRecent = ref(false);
const drawer = reactive({ open: false, event: null, evidence: null, loading: false, error: '' });
const bootstrapped = ref(false);
const resyncReplay = ref(false);
const nowText = ref(fmtClock(Date.now()));

useChartCleanup(chartInst);

/**
 * 业务数据请求并发闸门：后端默认账号并发上限为 4（scan 轮询另占 1 个），
 * 心跳需要同时拉多个测点，必须限流，否则会触发 429「并发请求数已达上限」。
 */
function createLimiter(limit) {
  let active = 0;
  const queue = [];
  const next = () => {
    if (active >= limit || !queue.length) return;
    active += 1;
    const task = queue.shift();
    Promise.resolve().then(task.fn).then(task.resolve, task.reject).finally(() => {
      active -= 1;
      next();
    });
  };
  return (fn) => new Promise((resolve, reject) => {
    queue.push({ fn, resolve, reject });
    next();
  });
}
const dataLimit = createLimiter(2);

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
const currentPoint = computed(() => {
  const list = points.value;
  return list.find((p) => p.param === ui.param)
    || list.find((p) => p.param === 'temp_c')
    || list.find((p) => p.param !== 'bearing_temp_c')
    || list[0]
    || null;
});

/** 默认测点：优先温度（temp_c），不把恒空的 bearing_temp_c 作为默认/兜底。 */
function defaultParamOf(device) {
  const pts = (device && device.points) || [];
  if (pts.some((p) => p.param === 'temp_c')) return 'temp_c';
  const other = pts.find((p) => p.param !== 'bearing_temp_c');
  return (other && other.param) || (pts[0] && pts[0].param) || 'temp_c';
}
const paramMeta = computed(() => PARAM_META.find((m) => m.param === (currentPoint.value && currentPoint.value.param)) || { label: ui.param, unit: '', color: '#52779E' });
const focusSeries = computed(() => {
  const entity = focus.value && focus.value.entity;
  return (snapshot.value && snapshot.value.series ? snapshot.value.series : []).filter((s) => s.entity === entity);
});

const scan = useTsStream(async (opts = {}) => {
  const params = {
    window_minutes: scanWindow.value,
    baseline_hours: 2,
    methods: FAST_METHODS,
    include_series: 1,
    max_series: 800,
    max_findings: 200,
    anchor: ui.mode === 'live' ? 'now' : 'data_end',
  };
  if (ui.mode === 'replay' && bootstrapped.value && !resyncReplay.value) params.cursor = fmtClock(anchorMs.value);
  if (opts && opts.refresh) params.refresh = 1;
  return getTsLiveScan(params, { timeout: 45_000 });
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

const flatDevices = computed(() => filteredGroups.value.flatMap((g) => g.devices || []));
const deviceIndex = (entity) => flatDevices.value.findIndex((d) => d.entity === entity);
const activeOptionId = computed(() => {
  const d = flatDevices.value[pickerActive.value];
  return d ? `tsa-picker-opt-${d.entity}` : undefined;
});

const dataEndMs = computed(() => parseClock(snapshot.value && snapshot.value.dataEnd) || null);
// 只有 live 模式下拿到的快照（anchor=now）才能作为实时曲线的锚点，
// 否则会误用回放游标处的旧 dataEnd。
const liveSnapshot = computed(() => (ui.mode === 'live' && snapshot.value && snapshot.value.anchor === 'now'
  ? snapshot.value : null));
const liveUnavailable = computed(() => !!(liveSnapshot.value && liveSnapshot.value.available === false));
const liveEndMs = computed(() => {
  if (!liveSnapshot.value) return dataEndMs.value || null;
  return parseClock(liveSnapshot.value.dataEnd) || parseClock(liveSnapshot.value.cursor) || null;
});
const datasetEndMs = ref(0);
const replayEndMs = computed(() => datasetEndMs.value || dataEndMs.value || cursor.value);
const anchorMs = computed(() => (ui.mode === 'live'
  ? (liveEndMs.value || cursor.value || Date.now())
  : cursor.value));
const displayCursorMs = anchorMs;
const atLatest = computed(() => ui.mode === 'live' || anchorMs.value >= replayEndMs.value - 60_000);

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
  if (snapError.value) {
    const timeout = /超时|timed out|timeout/i.test(String(snapError.value));
    if (timeout && snapshot.value) {
      return { tone: 'warn', text: t('数据刷新超时，已保留上一批结果，正在重试') };
    }
    return { tone: 'error', text: `${t('数据加载失败')}：${snapError.value}` };
  }
  if (pointsError.value && !groups.value.length) {
    return { tone: 'error', text: `${t('设备列表加载失败')}：${pointsError.value}` };
  }
  if (snapshot.value && snapshot.value.stale) {
    return { tone: 'warn', text: snapshot.value.reason || t('检测降级：显示上一批成功结果') };
  }
  // live 无数据由曲线区空态说明（含“切回回放”入口），不再重复弹降级条
  if (snapshot.value && snapshot.value.available === false && !liveUnavailable.value) {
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
  const rows = ((snapshot.value && snapshot.value.findings) || [])
    .filter((f) => f.entity === entity && f.param === ui.param);
  const rank = { 红灯: 3, 判异: 2, 预警: 1, 正常: 0 };
  let worst = null;
  for (const f of rows) {
    if (!worst || (rank[f.level] || 0) > (rank[worst.level] || 0)) worst = f;
  }
  if (worst) return { level: worst.level, label: worst.ruleName ? t(worst.ruleName) : worst.ruleCode, param: worst.param };
  const s = focusSeries.value.find((x) => x.param === ui.param);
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
  const end = anchorMs.value;
  const start = end - scanWindow.value * 60_000;
  const entity = focus.value && focus.value.entity;
  const segs = chartSegments.value.length
    ? chartSegments.value
    : events.value.filter((e) => e.origin === 'live' && e.entity === entity && e.param === ui.param);
  const mins = coverageMinutes(segs, start, end);
  return Math.max(0, Math.min(100, Math.round((mins / scanWindow.value) * 100)));
});
const ringStyle = computed(() => ({
  background: `conic-gradient(#CC000C 0 ${abnormalPct.value}%, #F3F3F3 ${abnormalPct.value}% 100%)`,
}));

const metricsReady = computed(() => !!(snapshot.value && snapshot.value.available !== false));
const activeCount = computed(() => events.value.filter((e) => e.origin === 'live' && e.status === 'ongoing').length);
const latency = computed(() => (metricsReady.value ? snapshot.value.computeMs : null));
const scanned = computed(() => (snapshot.value ? snapshot.value.scanned : 0));

const VERDICT_RANK = { normal: 0, warning: 1, abnormal: 2, alarm: 3 };
const LEVEL_VERDICT = { 预警: 'warning', 判异: 'abnormal', 红灯: 'alarm' };
const chartVerdict = computed(() => {
  let level = (chart.value && chart.value.summary && chart.value.summary.verdict) || 'normal';
  const s = focusSeries.value.find((x) => x.param === ui.param);
  const scannedVerdict = (s && s.verdict) || 'normal';
  if ((VERDICT_RANK[scannedVerdict] || 0) > (VERDICT_RANK[level] || 0)) level = scannedVerdict;
  for (const p of focusScanPoints.value) {
    const hit = LEVEL_VERDICT[p.level];
    if (hit && (VERDICT_RANK[hit] || 0) > (VERDICT_RANK[level] || 0)) level = hit;
  }
  return level;
});
const chartPointCount = computed(() => (chart.value && chart.value.count) || 0);
const chartProfile = computed(() => {
  if (!chart.value) return '—';
  return chart.value.profile === 'decimated' ? t('降采样') : t('原始');
});
const chartRangeText = computed(() => {
  if (chartError.value || liveUnavailable.value) return '—';
  if (!chartStartMs.value || !chartEndMs.value) return t('加载中…');
  return `${fmtClock(chartStartMs.value)} ~ ${fmtClock(chartEndMs.value)}`;
});
const chartAriaLabel = computed(() => {
  const dev = focus.value ? (focus.value.name || focus.value.deviceCode) : '';
  return t('{device} {param} 时序曲线，判定 {verdict}，异常段 {n} 个', {
    device: dev,
    param: t(paramMeta.value.label),
    verdict: verdictLabel(chartVerdict.value),
    n: chartSegments.value.length,
  });
});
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
const hasAnySamples = computed(() => Object.values(samplesMap.value || {}).some((s) => (s.samples || []).length));

const timelineRange = computed(() => timelineBounds(
  slow.value,
  (ui.mode === 'live' ? liveEndMs.value : (datasetEndMs.value || dataEndMs.value))
    || anchorMs.value || null,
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
function segQueryKey(seg) {
  return seg ? `${seg.startMs}-${seg.endMs}-${seg.type || ''}` : '';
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
const scrubMs = computed(() => scrub.ms || anchorMs.value);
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
const cursorRatio = computed(() => ratioAt(anchorMs.value, timelineStart.value, timelineEnd.value));
const cursorX = computed(() => cursorRatio.value * 1000);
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
  if (slowLoading.value && !slow.value) return t('加载检测段…');
  if (slowError.value) return `${t('检测段加载失败')}：${slowError.value}`;
  return t('点击或拖动定位回放；点击色块回放整段；悬停查看详情');
}
function timelineEmptyText() {
  if (slowLoading.value && !slow.value) return t('加载检测段…');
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
function seekToPoint(point) {
  seekTo(point.tsMs, { center: true });
}

const SEG_LABELS = {
  limit_high: '越上限', limit_low: '越下限', drift: '趋势漂移', jitter: '抖动',
  abnormal_jitter: '异常抖动', outlier: '野值', stuck: '卡滞', shift: '台阶突变',
};
const allRecentSegments = computed(() => slowSegments.value
  .slice()
  .sort((a, b) => b.startMs - a.startMs));
const recentSegments = computed(() => (showingAllRecent.value
  ? allRecentSegments.value
  : allRecentSegments.value.slice(0, 8)));
const segLabel = (type) => t(SEG_LABELS[type] || type);
const selectedSegmentEvent = computed(() => {
  const seg = selectedSegment.value;
  if (!seg) return null;
  return events.value.find((e) => e.origin === 'slow'
    && e.startMs === seg.startMs && e.endMs === seg.endMs
    && (!seg.type || !e.segmentType || e.segmentType === seg.type)) || null;
});

const ruleOf = (code) => (rules.value || []).find((r) => r.code === code) || null;
const visibleRules = computed(() => (rulesExpanded.value ? rules.value : rules.value.slice(0, 9)));
const metricLabel = (code) => {
  const m = PARAM_META.find((x) => x.metric === code);
  return m ? t(m.label) : code;
};
const ruleDetailRows = computed(() => {
  const r = ruleModal.value;
  if (!r || !r.metrics) return [];
  const rows = [];
  for (const [metric, spec] of Object.entries(r.metrics || {})) {
    if (!spec || typeof spec !== 'object') {
      rows.push({ metric, key: '', value: String(spec) });
      continue;
    }
    for (const [k, v] of Object.entries(spec)) {
      rows.push({ metric, key: k, value: typeof v === 'object' ? JSON.stringify(v) : String(v) });
    }
  }
  return rows;
});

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
  const s = sampleOf(p.param);
  if (s.error) return '—';
  const rows = s.samples || [];
  return rows.length ? fmtNum(rows[rows.length - 1].value) : '—';
}

function beatTitle(p) {
  const s = sampleOf(p.param);
  const name = t(pointLabel(p));
  if (s.error) return `${name} · ${t('读数加载失败')}`;
  const rows = s.samples || [];
  if (!rows.length) return `${name} · ${t('暂无原始读数')}`;
  const stats = s.stats || {};
  const last = rows[rows.length - 1];
  return `${name} · ${t('最新')} ${lastValue(p)} ${p.unit || ''} · ${t('最小')} ${fmtNum(stats.min)} · ${t('最大')} ${fmtNum(stats.max)} · ${fmtClock(last.tsMs).slice(11, 16)}`;
}

function sparkOf(p) {
  return sparkPath((sampleOf(p.param).samples || []).map((x) => x.value), 132, 34, 3);
}

function sparkAreaOf(p) {
  return sparkAreaPath((sampleOf(p.param).samples || []).map((x) => x.value), 132, 34, 3);
}

function clearChart() {
  disposeChart(chartInst.value);
  chartInst.value = null;
  if (chartEl.value) chartEl.value.innerHTML = '';
  chart.value = null;
  chartStartMs.value = null;
  chartEndMs.value = null;
}

function renderChart() {
  if (!chartEl.value) return;
  const option = buildScopeOption({
    rows: (chart.value && chart.value.series) || [],
    chart: chart.value || {},
    unit: (chart.value && chart.value.unit) || paramMeta.value.unit,
    cursorMs: chartCursorMs.value || anchorMs.value,
    selectedSegment: selectedSegment.value,
    scanPoints: focusScanPoints.value,
    hidden: chartHidden,
    t,
  });
  chartInst.value = mountChart(chartEl.value, option, { notMerge: true });
  bindChartEvents();
}

let zrMoveHandler = null;
let zrOutHandler = null;
function onChartClick(params) {
  if (!params || params.componentType !== 'series') return;
  const v = Array.isArray(params.value) ? params.value : null;
  const ts = Number(v && v[0]);
  if (!Number.isFinite(ts)) return;
  seekTo(ts, { center: true });
}

function bindChartEvents() {
  const inst = chartInst.value;
  if (!inst) return;
  inst.off('click');
  inst.on('click', onChartClick);
  // 悬停联动：updateAxisPointer 的 value 直接是时间轴毫秒值
  inst.off('updateAxisPointer');
  inst.on('updateAxisPointer', (ev) => {
    const info = ev && ev.axesInfo && ev.axesInfo[0];
    const ms = info ? Number(info.value) : NaN;
    chartHoverMs.value = Number.isFinite(ms) ? ms : null;
  });
  inst.off('globalout');
  inst.on('globalout', () => { chartHoverMs.value = null; });
  const zr = inst.getZr();
  if (!zr) return;
  if (zrMoveHandler) zr.off('mousemove', zrMoveHandler);
  if (zrOutHandler) zr.off('globalout', zrOutHandler);
  zrMoveHandler = (e) => {
    try {
      const pt = [e.offsetX, e.offsetY];
      if (!inst.containPixel({ gridIndex: 0 }, pt)) {
        chartHoverMs.value = null;
        return;
      }
      // 笛卡尔网格取像素必须用 gridIndex：xAxisIndex 只接受一维值，会返回 null
      const res = inst.convertFromPixel({ gridIndex: 0 }, pt);
      const ms = Array.isArray(res) ? res[0] : res;
      chartHoverMs.value = Number.isFinite(Number(ms)) ? Number(ms) : null;
    } catch (err) {
      chartHoverMs.value = null;
    }
  };
  zrOutHandler = () => { chartHoverMs.value = null; };
  zr.on('mousemove', zrMoveHandler);
  zr.on('globalout', zrOutHandler);
}

function toggleChartLayer(key) {
  if (!CHART_LAYERS.includes(key)) return;
  chartHidden[key] = !chartHidden[key];
  renderChart();
}

function exportChart() {
  const inst = chartInst.value;
  if (!inst) return;
  try {
    const url = inst.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#FFFFFF' });
    const code = focus.value ? (focus.value.deviceCode || focus.value.entity) : 'device';
    const stamp = fmtClock(displayCursorMs.value).replace(/[^0-9]/g, '');
    const a = document.createElement('a');
    a.href = url;
    a.download = `tsa-${code}-${ui.param}-${stamp}.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } catch (err) {
    /* 导出失败不影响页面 */
  }
}

async function loadPoints() {
  groupsLoading.value = true;
  pointsError.value = '';
  try {
    const data = await dataLimit(() => getTsPoints({ source: 'equip', live: 0 }, { timeout: 20_000 }));
    groups.value = (data && data.groups) || [];
    if (!groups.value.length) return;
    const all = deviceList.value;
    const current = all.find((d) => d.entity === ui.entity);
    if (current) {
      if (!(current.points || []).some((p) => p.param === ui.param)) {
        ui.param = defaultParamOf(current);
      }
      return;
    }
    const preferred = all.find((d) => d.entity === 'd_spmt02_eau102fan061_ma1')
      || all.find((d) => (d.points || []).some((p) => p.param === 'temp_c'))
      || all[0];
    ui.entity = preferred.entity;
    ui.param = defaultParamOf(preferred);
  } catch (e) {
    pointsError.value = e.message || String(e);
  } finally {
    groupsLoading.value = false;
  }
}

async function loadChart({ center = false, spanMs = null } = {}) {
  const device = focus.value;
  const point = currentPoint.value;
  if (!device || !point) return;
  if (liveUnavailable.value) {
    clearChart();
    chartError.value = '';
    return;
  }
  const anchor = anchorMs.value;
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
    const data = await dataLimit(() => getTsChart({
      entity: device.entity,
      param: point.param,
      start: fmtClock(start),
      end: fmtClock(end),
      run_state: 1,
      methods: FAST_METHODS,
      max_points: 1200,
    }, { timeout: 30_000 }));
    if (mine !== loadChart.seq) return;
    chartStartMs.value = start;
    chartEndMs.value = end;
    chartCursorMs.value = anchor;
    chart.value = data;
    await nextTick();
    renderChart();
  } catch (e) {
    if (mine === loadChart.seq) {
      clearChart();
      chartError.value = e.message || String(e);
    }
  } finally {
    if (mine === loadChart.seq) chartBusy.value = false;
  }
}

async function switchChartContext() {
  clearChart();
  chartError.value = '';
  await loadChart();
}

async function loadSlow() {
  const device = focus.value;
  const point = currentPoint.value;
  if (!device || !point) return;
  const mine = (loadSlow.seq || 0) + 1;
  loadSlow.seq = mine;
  slowLoading.value = !slow.value;
  try {
    const data = await dataLimit(() => getTsAnomalies({
      entity: device.entity,
      param: point.param,
      days: 7,
      run_state: 1,
      methods: SLOW_METHODS,
      include_samples: 0,
      mode: ui.mode === 'live' ? 'live' : 'auto',
    }, { timeout: 30_000 }));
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
      limit: 500,
    });
    events.value = [...events.value.filter((e) => e.origin === 'live'), ...seeded];
    applySegQuery(route.query);
    applyEventQuery(route.query);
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
  rulesLoading.value = true;
  rulesError.value = '';
  try {
    const data = await dataLimit(() => getTsAnomalyRules({}));
    rules.value = (data && data.rules) || [];
    ruleMeta.value = {
      nature: (data && data.nature) || '',
      version: (data && data.version) || '',
      tuningNote: (data && data.tuningNote) || '',
    };
  } catch (e) {
    rulesError.value = e.message || String(e);
  } finally {
    rulesLoading.value = false;
  }
}

async function loadSamples() {
  const device = focus.value;
  if (!device) return;
  if (liveUnavailable.value) {
    samplesMap.value = {};
    return;
  }
  const end = Math.floor(anchorMs.value / 1000) * 1000;
  const start = end - 60 * 60_000;
  const mine = (loadSamples.seq || 0) + 1;
  loadSamples.seq = mine;
  samplesLoading.value = true;
  const rows = await Promise.all((device.points || []).map(async (p) => {
    try {
      const data = await dataLimit(() => getTsSamples({
        entity: device.entity,
        param: p.param,
        start: fmtClock(start),
        end: fmtClock(end),
        profile: 'decimated',
        max_points: 32,
      }, { timeout: 20_000 }));
      return [p.param, { samples: (data && data.samples) || [], stats: (data && data.stats) || {} }];
    } catch (e) {
      return [p.param, { samples: [], stats: {}, error: e.message || String(e) }];
    }
  }));
  if (mine === loadSamples.seq) {
    samplesMap.value = Object.fromEntries(rows);
    samplesLoading.value = false;
  }
}

async function refreshAll() {
  if (refreshing.value) return;
  refreshing.value = true;
  try {
    if (!groups.value.length || pointsError.value) await loadPoints();
    await scan.poll({ refresh: 1 });
    await Promise.all([loadChart(), loadSlow(), loadSamples()]);
    lastRefresh.value = new Date().toLocaleTimeString(lang.value === 'en-US' ? 'en-US' : 'zh-CN', { hour12: false });
  } finally {
    refreshing.value = false;
  }
}

function toggleAuto(on) {
  ui.auto = !!on;
  applyAuto();
  syncQuery();
}

function applyAuto() {
  if (ui.auto) {
    scan.start();
    scan.poll();
    if (ui.mode === 'replay' && playing.value) clock.start();
  } else {
    scan.stop();
    clock.stop();
    playing.value = false;
  }
}

function openPicker() {
  if (!groups.value.length && !groupsLoading.value) loadPoints();
  ui.pickerOpen = true;
  pickerActive.value = Math.max(0, deviceIndex(ui.entity));
  nextTick(() => {
    if (searchEl.value) searchEl.value.focus();
  });
}

function closePicker({ restoreFocus = false } = {}) {
  if (!ui.pickerOpen) return;
  ui.pickerOpen = false;
  ui.search = '';
  if (restoreFocus && pickerTriggerEl.value) pickerTriggerEl.value.focus();
}

function togglePicker() {
  if (ui.pickerOpen) closePicker();
  else openPicker();
}

function onPickerKey(event) {
  const list = flatDevices.value;
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    if (list.length) pickerActive.value = (pickerActive.value + 1) % list.length;
  } else if (event.key === 'ArrowUp') {
    event.preventDefault();
    if (list.length) pickerActive.value = (pickerActive.value - 1 + list.length) % list.length;
  } else if (event.key === 'Enter') {
    event.preventDefault();
    const d = list[pickerActive.value];
    if (d) selectDevice(d);
  } else if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closePicker({ restoreFocus: true });
  }
}

function selectDevice(device) {
  ui.entity = device.entity;
  const has = (device.points || []).some((p) => p.param === ui.param);
  if (!has) {
    ui.param = defaultParamOf(device);
  }
  ui.pickerOpen = false;
  ui.search = '';
  nextTick(() => {
    if (pickerTriggerEl.value) pickerTriggerEl.value.focus();
  });
}

function togglePlay() {
  if (!ui.auto) {
    ui.auto = true;
    scan.start();
    scan.poll();
  }
  if (ui.mode === 'live') {
    ui.mode = 'replay';
    resyncReplay.value = false;
    clock.seek(replayEndMs.value);
    playing.value = false;
  }
  const end = replayEndMs.value;
  if (!playing.value && end && cursor.value >= end - 1000) {
    clock.seek(end - ui.win * 60_000);
  }
  clock.toggle();
  if (playing.value) clock.start();
  else clock.stop();
  loadChart();
  loadSlow();
  loadSamples();
  syncQuery();
}

function setMode(mode, { fromQuery = false } = {}) {
  if (ui.mode === mode) return;
  ui.mode = mode;
  selectedSegment.value = null;
  if (mode === 'live') {
    playing.value = false;
    clock.stop();
    resyncReplay.value = false;
    loadChart();
    loadSlow();
    loadSamples();
  } else {
    if (replayEndMs.value) clock.seek(replayEndMs.value);
    resyncReplay.value = true;
    playing.value = true;
    clock.start();
    scan.poll();
    loadChart();
    loadSlow();
    loadSamples();
  }
  scan.poll();
  if (!fromQuery) syncQuery();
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

function clearSelectedSegment() {
  selectedSegment.value = null;
  syncQuery();
}

function goLatest() {
  if (ui.mode === 'live') {
    refreshAll();
    return;
  }
  const end = replayEndMs.value;
  if (!end) return;
  playing.value = false;
  clock.stop();
  clock.seek(end);
  selectedSegment.value = null;
  loadChart();
  syncQuery();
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
  let target = anchorMs.value;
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
  nextTick(() => {
    if (chartPanelEl.value && chartPanelEl.value.scrollIntoView) {
      const reduce = typeof window.matchMedia === 'function'
        && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      chartPanelEl.value.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    }
  });
}

let evidenceSeq = 0;

async function fetchEvidence(event, mine) {
  const device = deviceByEntity.value.get(event.entity) || focus.value;
  const start = event.startMs - 5 * 60_000;
  const end = event.endMs + 5 * 60_000;
  try {
    const data = await dataLimit(() => getTsSamples({
      entity: event.entity || (device && device.entity),
      param: event.param || ui.param,
      start: fmtClock(start),
      end: fmtClock(end),
      profile: 'decimated',
      max_points: 60,
    }, { timeout: 20_000 }));
    if (mine !== evidenceSeq) return;
    drawer.evidence = data;
    drawer.error = '';
  } catch (e) {
    if (mine !== evidenceSeq) return;
    drawer.evidence = null;
    drawer.error = e.message || String(e);
  } finally {
    if (mine === evidenceSeq) drawer.loading = false;
  }
}

async function openEvent(event, { fromQuery = false } = {}) {
  if (!event) return;
  dismissedEventId = '';
  drawer.open = true;
  drawer.event = event;
  drawer.evidence = null;
  drawer.error = '';
  drawer.loading = true;
  evidenceSeq += 1;
  const mine = evidenceSeq;
  const device = deviceByEntity.value.get(event.entity) || focus.value;
  if (device) {
    ui.entity = device.entity;
    if (event.param) ui.param = event.param;
  }
  if (!fromQuery) syncQuery();
  await fetchEvidence(event, mine);
}

function retryEvidence() {
  if (!drawer.event) return;
  drawer.error = '';
  drawer.loading = true;
  evidenceSeq += 1;
  fetchEvidence(drawer.event, evidenceSeq);
}

function closeDrawer() {
  if (!drawer.open) return;
  evidenceSeq += 1;
  drawer.open = false;
  drawer.loading = false;
  // URL 的同步是防抖的：先记住已关闭的事件 id，避免快照轮询在 URL 清掉前又把它打开
  const curId = str(route.query.event);
  if (curId) dismissedEventId = curId;
  if (drawer.event) dismissedEventId = String(drawer.event.id);
  syncQuery();
}

function locateEvent(event) {
  if (!event) return;
  drawer.open = false;
  evidenceSeq += 1;
  const dur = Math.max(0, (event.endMs || event.startMs) - event.startMs);
  seekTo(event.startMs + dur / 2, {
    center: true,
    spanMs: Math.max(ui.win * 60_000, dur + 10 * 60_000),
  });
}

function toggleSection(key) {
  if (!(key in sections)) return;
  sections[key] = !sections[key];
  saveSections();
}
function saveSections() {
  try { localStorage.setItem(SECTION_KEY, JSON.stringify(sections)); } catch (err) { /* 隐私模式 */ }
}
function expandAllSections() {
  for (const key of Object.keys(DEFAULT_SECTIONS)) sections[key] = true;
  saveSections();
}
function collapseAllSections() {
  for (const key of Object.keys(DEFAULT_SECTIONS)) sections[key] = false;
  saveSections();
}

let syncTimer = 0;
let lastWrittenQuery = '';
const str = (v) => (Array.isArray(v) ? String(v[0] || '') : String(v || ''));
function normQuery(q) {
  const out = {};
  for (const [k, v] of Object.entries(q || {})) {
    const val = str(v);
    if (val !== '') out[k] = val;
  }
  return out;
}
function buildQuery() {
  const query = {
    entity: ui.entity,
    param: ui.param,
    mode: ui.mode,
    speed: String(speed.value),
    win: String(ui.win),
  };
  if (ui.mode === 'replay') query.at = fmtClock(anchorMs.value);
  if (ui.scope !== 'all') query.scope = ui.scope;
  if (ui.feedTab !== 'live') query.tab = ui.feedTab;
  if (ui.level) query.level = ui.level;
  if (!ui.auto) query.auto = '0';
  if (selectedSegment.value) query.seg = segQueryKey(selectedSegment.value);
  if (drawer.open && drawer.event) query.event = String(drawer.event.id);
  return query;
}
function queryKey(q) {
  return JSON.stringify(Object.keys(q).sort().map((k) => [k, q[k]]));
}
function syncQuery() {
  if (!bootstrapped.value) return;
  window.clearTimeout(syncTimer);
  syncTimer = window.setTimeout(() => {
    const cur = normQuery(route.query);
    const query = buildQuery();
    const next = normQuery(query);
    if (queryKey(cur) === queryKey(next)) return;
    lastWrittenQuery = queryKey(next);
    router.replace({ query }).catch(() => { lastWrittenQuery = ''; });
  }, 500);
}

function applySegQuery(q) {
  const raw = str(q && q.seg);
  if (!raw) {
    if (selectedSegment.value) selectedSegment.value = null;
    return;
  }
  if (selectedSegment.value && segQueryKey(selectedSegment.value) === raw) return;
  const parts = raw.split('-');
  const startMs = Number(parts[0]);
  const endMs = Number(parts[1]);
  const type = parts.slice(2).join('-');
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs)) return;
  const target = slowSegments.value.find((seg) => seg.startMs === startMs
    && seg.endMs === endMs && String(seg.type || '') === type);
  if (target) {
    selectedSegment.value = target;
    seekToSegment(target);
  }
}

let dismissedEventId = '';
function applyEventQuery(q) {
  const id = str(q && q.event);
  if (!id) {
    dismissedEventId = '';
    return;
  }
  if (id === dismissedEventId) return;
  if (drawer.open && drawer.event && String(drawer.event.id) === id) return;
  const ev = events.value.find((e) => String(e.id) === id);
  if (ev) openEvent(ev, { fromQuery: true });
}

function hydrateFromQuery(q = route.query, { initial = false } = {}) {
  const query = q || {};
  const device = deviceList.value.find((d) => d.entity === str(query.entity));
  if (device) {
    if (ui.entity !== device.entity) ui.entity = device.entity;
    const param = str(query.param);
    if (param && (device.points || []).some((p) => p.param === param) && ui.param !== param) {
      ui.param = param;
    }
  }
  if (SPEEDS.includes(Number(query.speed)) && Number(query.speed) !== speed.value) {
    clock.setSpeed(Number(query.speed));
  }
  if (WINDOWS.some((w) => w.v === Number(query.win)) && Number(query.win) !== ui.win) {
    ui.win = Number(query.win);
  }
  const mode = query.mode === 'live' || query.mode === 'replay' ? query.mode : null;
  if (mode && mode !== ui.mode) {
    if (bootstrapped.value) {
      setMode(mode, { fromQuery: true });
      if (mode === 'replay' && parseClock(query.at)) resyncReplay.value = false;
    } else {
      ui.mode = mode;
    }
  }
  const at = parseClock(query.at);
  if (ui.mode === 'replay' && at && Math.abs(at - cursor.value) > 2000) {
    clock.seek(at);
    if (bootstrapped.value) loadChart();
  }
  const scope = query.scope === 'focus' ? 'focus' : 'all';
  if (ui.scope !== scope) ui.scope = scope;
  const tab = query.tab === 'history' ? 'history' : 'live';
  if (ui.feedTab !== tab) ui.feedTab = tab;
  const level = LEVELS.includes(str(query.level)) ? str(query.level) : '';
  if (ui.level !== level) ui.level = level;
  const auto = str(query.auto) !== '0';
  if (!initial && ui.auto !== auto) {
    ui.auto = auto;
    applyAuto();
  }
  applySegQuery(query);
  applyEventQuery(query);
  if (!initial && !str(query.event) && drawer.open) closeDrawer();
}

function onDocPointerDown(event) {
  const target = event.target;
  if (ui.pickerOpen && pickerEl.value && !pickerEl.value.contains(target)) closePicker();
  if (shortcutsOpen.value && shortcutsEl.value && !shortcutsEl.value.contains(target)) {
    shortcutsOpen.value = false;
  }
}

const INTERACTIVE_SELECTOR = 'input, textarea, select, button, a, [contenteditable="true"], [role="button"], [role="slider"], [role="tab"], [role="option"], [role="combobox"]';
function onKey(event) {
  if (event.key === 'Escape') {
    if (drawer.open) { closeDrawer(); return; }
    if (ruleModal.value) { ruleModal.value = null; return; }
    if (ui.pickerOpen) { closePicker({ restoreFocus: true }); return; }
    if (shortcutsOpen.value) { shortcutsOpen.value = false; return; }
    return;
  }
  const target = event.target;
  if (target && typeof target.closest === 'function' && target.closest(INTERACTIVE_SELECTOR)) return;
  if (ui.pickerOpen || drawer.open || ruleModal.value || shortcutsOpen.value) return;
  if (event.code === 'Space') {
    event.preventDefault();
    togglePlay();
    return;
  }
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    event.preventDefault();
    const stepMs = event.shiftKey ? 3_600_000 : 300_000;
    seekTo(anchorMs.value + (event.key === 'ArrowLeft' ? -stepMs : stepMs), { center: true });
    return;
  }
  if (event.key === '1') clock.setSpeed(60);
  if (event.key === '2') clock.setSpeed(600);
  if (event.key === '3') clock.setSpeed(3600);
  if (event.key === 'r' || event.key === 'R') refreshAll();
  if (event.key === '?') shortcutsOpen.value = !shortcutsOpen.value;
}

let chartTimer = 0;
let liveSlowTimer = 0;
let samplesTimer = 0;
let clockTicker = 0;
let queryTimer = 0;
let chartTick = 0;
let liveEndSeen = 0;

function onVisibility() {
  if (document.hidden) {
    scan.stop();
    clock.stop();
  } else {
    scan.poll();
    if (ui.auto) {
      scan.start();
      if (ui.mode === 'replay' && playing.value) clock.start();
    }
    if (bootstrapped.value && ui.auto) {
      loadChart();
      loadSamples();
    }
  }
}

watch(snapshot, (snap) => {
  if (!snap) return;
  if (snap.available === false) {
    clearChart();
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
      if (ui.mode === 'replay') {
        playing.value = true;
        clock.start();
      }
      nextTick(() => {
        loadChart();
        loadSlow();
        loadSamples();
      });
    }
    if (!bootstrapped.value) {
      bootstrapped.value = true;
      if (!route.query.at) clock.seek(end);
      liveEndSeen = liveEndMs.value || end;
      if (ui.mode === 'replay') {
        playing.value = true;
        clock.start();
      } else {
        playing.value = false;
        clock.stop();
      }
      nextTick(() => {
        loadChart();
        loadSlow();
        loadSamples();
      });
    }
  }
  const liveEnd = liveEndMs.value;
  if (ui.mode === 'live' && bootstrapped.value && liveEnd && snap.available !== false
    && liveEndSeen && liveEnd !== liveEndSeen) {
    liveEndSeen = liveEnd;
    loadChart();
    loadSamples();
  }
  if (snap.window && snap.window.startMs && snap.window.stopMs) {
    events.value = mergeFindings(events.value, snap.findings || [], snap.window.startMs, snap.window.stopMs);
    applyEventQuery(route.query);
  }
});

watch(() => [ui.entity, ui.param], ([entity], [oldEntity]) => {
  const device = focus.value;
  if (!device) return;
  if (!(device.points || []).some((p) => p.param === ui.param)) {
    ui.param = defaultParamOf(device);
    return;
  }
  if (!bootstrapped.value) return;
  events.value = events.value.filter((e) => e.origin === 'live');
  if (entity !== oldEntity) samplesMap.value = {};
  // 切换测点时旧段不能继续挂在时间轴上；加载中显示明确状态
  slow.value = null;
  slowError.value = '';
  selectedSegment.value = null;
  hoverSegment.value = null;
  switchChartContext();
  loadSlow();
  loadSamples();
  syncQuery();
});

watch(() => ui.win, () => {
  if (bootstrapped.value) switchChartContext();
  syncQuery();
});

watch(() => [ui.mode, speed.value], () => {
  scan.poll();
  syncQuery();
});

watch(() => [ui.scope, ui.feedTab, ui.level], () => {
  syncQuery();
});

watch(() => ui.search, () => {
  pickerActive.value = 0;
});

watch(cursor, () => {
  if (ui.mode === 'live') return;
  nowText.value = fmtClock(Date.now());
});

watch(lang, () => {
  renderChart();
});

watch(() => route.query, (q) => {
  if (!groups.value.length) return;
  if (queryKey(normQuery(q)) === lastWrittenQuery) return;
  lastWrittenQuery = '';
  hydrateFromQuery(q);
});

onMounted(async () => {
  window.addEventListener('keydown', onKey);
  document.addEventListener('visibilitychange', onVisibility);
  document.addEventListener('pointerdown', onDocPointerDown, true);
  await loadPoints();
  hydrateFromQuery(route.query, { initial: true });
  if (ui.auto) scan.start();
  else scan.poll();
  loadRules();
  chartTimer = window.setInterval(() => {
    if (document.hidden || !ui.auto) return;
    chartTick += 1;
    if (ui.mode === 'replay' && playing.value) {
      loadChart();
    } else if (ui.mode === 'live' && chartTick % 3 === 0) {
      loadChart();
      loadSamples();
    }
  }, 3500);
  liveSlowTimer = window.setInterval(() => {
    if (!document.hidden && ui.auto && ui.mode === 'live') loadSlow();
  }, 60_000);
  samplesTimer = window.setInterval(() => {
    if (!document.hidden && ui.auto) loadSamples();
  }, 10_000);
  clockTicker = window.setInterval(() => {
    nowText.value = fmtClock(Date.now());
  }, 1000);
  queryTimer = window.setInterval(() => {
    if (!document.hidden && ui.auto && ui.mode === 'replay' && playing.value) syncQuery();
  }, 5000);
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey);
  document.removeEventListener('visibilitychange', onVisibility);
  document.removeEventListener('pointerdown', onDocPointerDown, true);
  window.clearInterval(chartTimer);
  window.clearInterval(liveSlowTimer);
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
    <section class="panel tsa-opsbar">
      <div class="tsa-opsbar__main">
        <div class="tsa-eyebrow">TDengine · 60s {{ t('采样') }} · {{ t('只读') }} · {{ t('检测建议') }}</div>
        <p>{{ t('以数据末端为起点回放，逐窗检测越限、野值、抖动、漂移与卡滞；点击事件可下钻证据。') }}</p>
      </div>
      <div class="tsa-clock" :class="{ live: ui.mode === 'live', stale: !!banner }">
        <span class="tsa-clock__dot" />
        <div>
          <b>{{ dataClock }}</b>
          <small>{{ modeLabel }} · {{ clockDetail }}</small>
        </div>
      </div>
      <div class="tsa-opsbar__actions">
        <span v-if="lastRefresh" class="tsa-last-refresh">{{ t('最近刷新 {time}', { time: lastRefresh }) }}</span>
        <label class="tsa-auto" :title="t('关闭后停止后台轮询与周期刷新；手动刷新仍可用')">
          <input type="checkbox" :checked="ui.auto" @change="toggleAuto($event.target.checked)" />
          <span>{{ t('自动刷新') }}</span>
        </label>
        <button type="button" class="btn btn-sm" :disabled="refreshing" @click="refreshAll">
          {{ refreshing ? t('刷新中…') : t('刷新') }}
        </button>
        <div ref="shortcutsEl" class="tsa-shortcuts-wrap">
          <button
            type="button"
            class="btn btn-sm"
            aria-haspopup="dialog"
            :aria-expanded="shortcutsOpen"
            @click="shortcutsOpen = !shortcutsOpen"
          >{{ t('快捷键') }}</button>
          <div v-if="shortcutsOpen" class="tsa-pop tsa-shortcuts" role="dialog" :aria-label="t('快捷键')">
            <div class="tsa-shortcuts__title">{{ t('快捷键') }}</div>
            <ul>
              <li><kbd>Space</kbd><span>{{ t('播放 / 暂停') }}</span></li>
              <li><kbd>← / →</kbd><span>{{ t('后退 / 前进 5 分钟') }}</span></li>
              <li><kbd>Shift + ← / →</kbd><span>{{ t('后退 / 前进 1 小时') }}</span></li>
              <li><kbd>Home / End</kbd><span>{{ t('数据起点 / 数据末端') }}</span></li>
              <li><kbd>1 / 2 / 3</kbd><span>{{ t('切换倍速 60× / 600× / 3600×') }}</span></li>
              <li><kbd>R</kbd><span>{{ t('手动刷新') }}</span></li>
              <li><kbd>?</kbd><span>{{ t('打开 / 关闭快捷键') }}</span></li>
              <li><kbd>Esc</kbd><span>{{ t('关闭弹层') }}</span></li>
            </ul>
            <p>{{ t('焦点位于输入框、按钮或时间轴上时不触发全局快捷键。') }}</p>
          </div>
        </div>
      </div>
    </section>

    <div v-if="replayNote" class="tsa-note">
      <span class="tsa-note__badge">{{ t('仿真') }}</span>{{ replayNote }}
    </div>
    <div
      v-if="banner"
      class="tsa-banner"
      :class="`is-${banner.tone}`"
      :role="banner.tone === 'error' ? 'alert' : 'status'"
    >
      <span>{{ banner.text }}</span>
      <button type="button" class="btn btn-sm" :disabled="refreshing" @click="refreshAll">{{ t('重试') }}</button>
    </div>

    <section class="panel tsa-toolbar">
      <div ref="pickerEl" class="tsa-field tsa-picker">
        <label>{{ t('设备') }}</label>
        <button
          ref="pickerTriggerEl"
          type="button"
          class="tsa-select"
          :class="{ open: ui.pickerOpen }"
          aria-haspopup="listbox"
          :aria-expanded="ui.pickerOpen"
          aria-controls="tsa-picker-list"
          @click.stop="togglePicker"
        >
          <span>{{ focus ? (focus.name || focus.deviceCode) : (pointsError ? t('设备加载失败') : t('加载中…')) }}</span>
          <small>{{ focus ? `${focus.deviceCode} · ${focus.station || t('未标注工段')}` : '' }}</small>
          <i>▾</i>
        </button>
        <div v-if="ui.pickerOpen" class="tsa-picker__pop" @click.stop>
          <div class="tsa-picker__search">
            <input
              ref="searchEl"
              v-model="ui.search"
              class="tsa-input"
              type="text"
              role="combobox"
              aria-autocomplete="list"
              :aria-expanded="true"
              aria-controls="tsa-picker-list"
              :aria-activedescendant="activeOptionId"
              :aria-label="t('搜索设备名或编码')"
              :placeholder="t('搜索设备名或编码')"
              @keydown="onPickerKey"
            />
            <button
              v-if="ui.search"
              type="button"
              class="tsa-picker__clear"
              :aria-label="t('清除搜索')"
              @click="ui.search = ''"
            >×</button>
          </div>
          <div v-if="groupsLoading" class="tsa-picker__status">{{ t('加载中…') }}</div>
          <div v-else-if="pointsError" class="tsa-picker__err">
            <span>{{ t('设备列表加载失败') }}：{{ pointsError }}</span>
            <button type="button" class="btn btn-sm" @click="loadPoints">{{ t('重试') }}</button>
          </div>
          <template v-else>
            <div v-if="flatDevices.length" class="tsa-picker__count">
              {{ t('共 {n} 台设备', { n: flatDevices.length }) }}
            </div>
            <div id="tsa-picker-list" class="tsa-picker__list" role="listbox" :aria-label="t('设备')">
              <div v-for="g in filteredGroups" :key="g.group" class="tsa-picker__group">
                <div class="tsa-picker__gname" role="presentation">{{ g.group }}</div>
                <button
                  v-for="d in g.devices"
                  :id="`tsa-picker-opt-${d.entity}`"
                  :key="d.entity"
                  type="button"
                  class="tsa-picker__item"
                  :class="{ on: d.entity === ui.entity, active: deviceIndex(d.entity) === pickerActive }"
                  role="option"
                  :aria-selected="d.entity === ui.entity"
                  @mouseenter="pickerActive = deviceIndex(d.entity)"
                  @click="selectDevice(d)"
                >
                  <b>{{ d.name || d.deviceCode }}</b>
                  <small>{{ d.deviceCode }} · {{ d.station || '—' }}</small>
                </button>
              </div>
              <div v-if="!filteredGroups.length" class="tsa-empty tsa-empty--sm">{{ t('没有匹配设备') }}</div>
            </div>
          </template>
        </div>
      </div>

      <div class="tsa-field tsa-params">
        <label>{{ t('测点') }}</label>
        <div class="tsa-chips" role="group" :aria-label="t('测点')">
          <button
            v-for="p in points"
            :key="p.param"
            type="button"
            class="tsa-chip"
            :class="{ on: p.param === ui.param, muted: p.guard && p.guard.skip }"
            :aria-pressed="p.param === ui.param"
            @click="ui.param = p.param"
          >
            <i :style="{ background: pointColor(p) }" />
            <span>{{ t(pointLabel(p)) }}</span>
            <em v-if="verdictOf(p.param)" :class="`v-${levelClass(verdictOf(p.param))}`">{{ verdictLabel(verdictOf(p.param)) }}</em>
          </button>
        </div>
      </div>

      <div class="tsa-field">
        <label>{{ t('曲线窗口') }}</label>
        <div
          class="tsa-seg"
          role="group"
          :aria-label="t('曲线窗口')"
          :title="t('仅改变曲线范围；事件检测固定取近 {n} 分钟', { n: scanWindow })"
        >
          <button
            v-for="w in WINDOWS"
            :key="w.v"
            type="button"
            :class="{ on: ui.win === w.v }"
            :aria-pressed="ui.win === w.v"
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
          <div class="tsa-seg" role="group" :aria-label="t('回放速度')">
            <button
              v-for="s in SPEEDS"
              :key="s"
              type="button"
              :class="{ on: speed === s }"
              :aria-pressed="speed === s"
              :title="t('每秒回放 {n} 分钟', { n: s })"
              @click="clock.setSpeed(s)"
            >{{ s }}×</button>
          </div>
          <div class="tsa-seg" role="group" :aria-label="t('时钟模式')">
            <button type="button" :class="{ on: ui.mode === 'replay' }" :aria-pressed="ui.mode === 'replay'" @click="setMode('replay')">{{ t('回放') }}</button>
            <button type="button" :class="{ on: ui.mode === 'live' }" :aria-pressed="ui.mode === 'live'" @click="setMode('live')">{{ t('实时') }}</button>
          </div>
          <button
            v-if="ui.mode === 'replay'"
            type="button"
            class="btn btn-sm tsa-jump-latest"
            :disabled="atLatest"
            :title="t('回到数据末端')"
            @click="goLatest"
          >{{ t('回到最新') }}</button>
        </div>
      </div>
    </section>

    <section class="tsa-kpis">
      <article class="tsa-kpi" :class="metricsReady ? `is-${levelClass(focusVerdict.level)}` : ''">
        <div class="tsa-kpi__label">{{ t('当前判定') }}</div>
        <div class="tsa-kpi__value">
          <template v-if="metricsReady">
            <b>{{ verdictLabel(focusVerdict.level) }}</b>
            <small>{{ focusVerdict.label }}</small>
          </template>
          <b v-else>—</b>
        </div>
        <div class="tsa-kpi__foot">{{ focus ? focus.deviceCode : '—' }} · {{ t(paramMeta.label) }}</div>
      </article>
      <article class="tsa-kpi">
        <div class="tsa-kpi__label">{{ t('窗口异常占比') }}</div>
        <div class="tsa-kpi__ring-row">
          <div class="tsa-ring" :class="{ 'is-empty': !metricsReady }" :style="metricsReady ? ringStyle : undefined">
            <span>{{ metricsReady ? `${abnormalPct}%` : '—' }}</span>
          </div>
          <div class="tsa-kpi__ring-copy">
            <b>{{ scanWindow }} min</b>
            <small>{{ t('检测窗口 · 事件并集覆盖') }}</small>
          </div>
        </div>
        <div class="tsa-kpi__foot">{{ t('活跃') }} {{ metricsReady ? activeCount : '—' }} · {{ t('历史段') }} {{ slowSegments.length }}</div>
      </article>
      <article class="tsa-kpi">
        <div class="tsa-kpi__label">{{ t('活跃事件') }}</div>
        <div class="tsa-kpi__value">
          <template v-if="metricsReady">
            <b>{{ activeCount }}</b>
            <small>{{ t('共 {n} 条', { n: events.length }) }}</small>
          </template>
          <b v-else>—</b>
        </div>
        <div class="tsa-kpi__foot">{{ t('全厂') }} {{ metricsReady ? scanned : '—' }} {{ t('序列') }}</div>
      </article>
      <article class="tsa-kpi">
        <div class="tsa-kpi__label">{{ t('检测时延') }}</div>
        <div class="tsa-kpi__value">
          <b>{{ latency == null ? '—' : latency }}</b>
          <small>ms</small>
        </div>
        <div class="tsa-kpi__foot">{{ metricsReady ? (snapshot.cached ? t('缓存命中') : t('实时计算')) : '—' }} · {{ dataClock }}</div>
      </article>
    </section>

    <div class="tsa-view-tools">
      <span>{{ t('视图') }}</span>
      <button type="button" class="tsa-link" @click="expandAllSections">{{ t('全部展开') }}</button>
      <button type="button" class="tsa-link" @click="collapseAllSections">{{ t('全部收起') }}</button>
      <span class="tsa-view-tools__hint">{{ t('折叠只隐藏内容，数据仍保留') }}</span>
    </div>

    <section class="tsa-main">
      <article ref="chartPanelEl" class="panel tsa-scope">
        <header class="tsa-panel-head">
          <div>
            <h3>{{ focus ? `${focus.deviceCode} · ${t(paramMeta.label)}` : t('时序曲线') }}</h3>
            <p>
              {{ chartRangeText }}
              · {{ chartPointCount }} {{ t('点') }} · {{ chartProfile }}
            </p>
          </div>
          <div class="tsa-scope__meta">
            <span>{{ t('判定') }} <b :class="`v-${levelClass(chartVerdict)}`">{{ verdictLabel(chartVerdict) }}</b></span>
            <span>{{ t('异常段') }} <b>{{ chartSegments.length }}</b></span>
            <span v-if="focusScanPoints.length">{{ t('扫描命中') }} <b class="v-red">{{ focusScanPoints.length }}</b></span>
            <button
              type="button"
              class="tsa-panel-btn"
              :disabled="!chart"
              :title="t('导出图片')"
              @click="exportChart"
            >{{ t('导出图片') }}</button>
          </div>
        </header>
        <div class="tsa-scope__stage">
          <div ref="chartEl" class="tsa-scope__canvas" role="img" :aria-label="chartAriaLabel" />
          <div
            v-if="!chart && !chartError && !(snapshot && snapshot.available === false)"
            class="tsa-scope__hint"
          >{{ chartBusy ? t('检测中…') : t('加载中…') }}</div>
          <div v-if="snapshot && snapshot.available === false" class="tsa-scope__empty">
            <span>{{ t('当前时间窗无数据，切换到回放查看历史') }}</span>
            <button v-if="ui.mode === 'live'" type="button" class="btn btn-sm" @click="setMode('replay')">{{ t('切回回放') }}</button>
          </div>
          <div v-if="chartError" class="tsa-scope__error" role="alert">
            <span>{{ chartError }}</span>
            <button type="button" class="btn btn-sm" @click="refreshAll">{{ t('重试') }}</button>
          </div>
          <div v-if="chart && chart.summary && chart.summary.insufficient" class="tsa-scope__hint">
            {{ t('窗口内样本不足，无法判定') }}
          </div>
        </div>
        <footer class="tsa-scope__foot">
          <button
            v-for="layer in [['measured', t('实测'), 'tsa-legend-line'], ['limit', t('越限点'), 'tsa-legend-dot red'], ['outlier', t('野值点'), 'tsa-legend-dot orange'], ['segments', t('异常区间'), 'tsa-legend-area']]"
            :key="layer[0]"
            type="button"
            class="tsa-legend-btn"
            :class="{ off: chartHidden[layer[0]] }"
            :aria-pressed="!chartHidden[layer[0]]"
            @click="toggleChartLayer(layer[0])"
          >
            <i :class="layer[2]" />{{ layer[1] }}
          </button>
          <em>{{ t('游标') }} {{ fmtClock(displayCursorMs) }}</em>
        </footer>
      </article>

      <article class="panel tsa-feed-panel">
        <TsEventFeed
          :events="events"
          :focus-entity="focus ? focus.entity : ''"
          :scope="ui.scope"
          :tab="ui.feedTab"
          :level="ui.level"
          :detect-minutes="scanWindow"
          :loading="scan.busy.value && !snapshot"
          :active-id="drawer.event ? drawer.event.id : ''"
          :highlight-start="selectedSegment ? selectedSegment.startMs : null"
          :highlight-end="selectedSegment ? selectedSegment.endMs : null"
          @update:scope="ui.scope = $event"
          @update:tab="ui.feedTab = $event"
          @update:level="ui.level = $event"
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
            <button
              type="button"
              class="tsa-collapse"
              :aria-expanded="sections.timeline"
              @click="toggleSection('timeline')"
            >{{ sections.timeline ? t('收起') : t('展开') }}<span class="tsa-chevron" :class="{ open: sections.timeline }">⌄</span></button>
          </div>
        </header>
        <div v-show="sections.timeline">
          <div class="tsa-timeline__inner">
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
              <button
                v-if="selectedSegmentEvent"
                type="button"
                class="tsa-timeline__selection-view"
                @click="openEvent(selectedSegmentEvent)"
              >{{ t('查看证据') }}</button>
              <button
                type="button"
                class="tsa-timeline__selection-clear"
                :aria-label="t('清除选择')"
                @click="clearSelectedSegment"
              >×</button>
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
                :aria-valuenow="Math.round(anchorMs)"
                :aria-valuetext="fmtClock(anchorMs)"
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
                  {{ fmtClock(displayCursorMs).slice(5, 16) }}
                </div>
                <svg viewBox="0 0 1000 100" preserveAspectRatio="none" class="tsa-timeline__svg" role="img" :aria-label="t('近 7 天异常时间轴')">
                  <rect v-if="timelineWindowBand" :x="timelineWindowBand.x" y="10" :width="timelineWindowBand.width" height="80" rx="2" class="tsa-timeline__window-band" />
                  <line v-for="(tick, i) in timelineTicks" :key="'g' + i" :x1="xOnTimeline(tick)" y1="10" :x2="xOnTimeline(tick)" y2="90" class="tsa-timeline__grid" />
                  <line
                    v-if="chartHoverMs && timelineValid"
                    :x1="xOnTimeline(chartHoverMs)"
                    y1="10"
                    :x2="xOnTimeline(chartHoverMs)"
                    y2="90"
                    class="tsa-timeline__chart-hover"
                  />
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
                    <rect :x="bar.hitX" :y="bar.top" :width="bar.hitWidth" height="20" class="tsa-timeline__hit" />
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
                  <rect :x="cursorX - 5" y="2" width="10" height="14" rx="4" class="tsa-timeline__knob" />
                  <line :x1="cursorX" y1="10" :x2="cursorX" y2="94" class="tsa-timeline__cursor" />
                </svg>
                <div v-if="scrub.visible" class="tsa-timeline__tip" :style="scrubTipStyle">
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
                <div v-if="!timelineBars.length" class="tsa-timeline__empty">
                  <span>{{ timelineEmptyText() }}</span>
                  <button
                    v-if="slowError"
                    type="button"
                    class="btn btn-sm tsa-timeline__retry"
                    @click="loadSlow"
                  >{{ t('重试') }}</button>
                </div>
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
              <button
                v-if="allRecentSegments.length > 8"
                type="button"
                class="tsa-link tsa-timeline__more"
                @click="showingAllRecent = !showingAllRecent"
              >{{ showingAllRecent ? t('收起') : t('展开全部 {n} 段', { n: allRecentSegments.length }) }}</button>
            </div>
          </div>
        </div>
      </article>

      <article class="panel tsa-radar-panel">
        <header class="tsa-panel-head">
          <div>
            <h3>{{ t('全厂测点矩阵') }}</h3>
            <p>{{ t('按测点分组；点击色点定位设备与测点') }}</p>
          </div>
          <div class="tsa-timeline__meta">
            <span class="tsa-muted">{{ scanned }} {{ t('序列') }}</span>
            <button
              type="button"
              class="tsa-collapse"
              :aria-expanded="sections.radar"
              @click="toggleSection('radar')"
            >{{ sections.radar ? t('收起') : t('展开') }}<span class="tsa-chevron" :class="{ open: sections.radar }">⌄</span></button>
          </div>
        </header>
        <div v-show="sections.radar">
          <TsFleetRadar
            :series="snapshot ? snapshot.series : []"
            :focus-entity="focus ? focus.entity : ''"
            :focus-param="ui.param"
            :loading="!snapshot && !snapError"
            @select="selectCell"
          />
        </div>
      </article>
    </section>

    <section class="panel tsa-beat-panel">
      <header class="tsa-panel-head">
        <div>
          <h3>{{ t('测点心跳') }}</h3>
          <p>{{ t('近 60 分钟降采样 · 10s 刷新') }}</p>
        </div>
        <div class="tsa-timeline__meta">
          <span class="tsa-muted">{{ points.length }} {{ t('测点') }}</span>
          <button
            type="button"
            class="tsa-collapse"
            :aria-expanded="sections.heartbeat"
            @click="toggleSection('heartbeat')"
          >{{ sections.heartbeat ? t('收起') : t('展开') }}<span class="tsa-chevron" :class="{ open: sections.heartbeat }">⌄</span></button>
        </div>
      </header>
      <div v-show="sections.heartbeat">
        <div v-if="samplesLoading && !hasAnySamples" class="tsa-beats tsa-beats--loading">
          <div v-for="n in Math.max(points.length, 4)" :key="'bsk' + n" class="tsa-skeleton-card tsa-skeleton-beat" />
        </div>
        <div v-else class="tsa-beats">
          <button
            v-for="p in points"
            :key="p.param"
            type="button"
            class="tsa-beat"
            :class="{ on: p.param === ui.param, error: !!sampleOf(p.param).error }"
            :aria-pressed="p.param === ui.param"
            :title="beatTitle(p)"
            :aria-label="beatTitle(p)"
            @click="ui.param = p.param"
          >
            <div class="tsa-beat__top">
              <span><i :style="{ background: pointColor(p) }" />{{ t(pointLabel(p)) }}</span>
              <em :class="`v-${levelClass(verdictOf(p.param) || '正常')}`">{{ verdictLabel(verdictOf(p.param)) }}</em>
            </div>
            <div class="tsa-beat__value">{{ lastValue(p) }} <small>{{ p.unit }}</small></div>
            <svg viewBox="0 0 132 34" preserveAspectRatio="none" class="tsa-beat__spark" aria-hidden="true">
              <path :d="sparkAreaOf(p)" class="tsa-beat__area" />
              <path :d="sparkOf(p)" class="tsa-beat__line" />
            </svg>
          </button>
        </div>
      </div>
    </section>

    <section class="panel tsa-rules">
      <header class="tsa-panel-head">
        <div>
          <h3>{{ t('规则与阈值') }}</h3>
          <p>{{ t('规则字典为建议口径，阈值以 conf/ts_anomaly_rules.json 为准') }}</p>
        </div>
        <div class="tsa-timeline__meta">
          <span class="tsa-muted">{{ rules.length }} {{ t('条') }} · v{{ ruleMeta.version || '—' }}</span>
          <button
            type="button"
            class="tsa-collapse"
            :aria-expanded="sections.rules"
            @click="toggleSection('rules')"
          >{{ sections.rules ? t('收起') : t('展开') }}<span class="tsa-chevron" :class="{ open: sections.rules }">⌄</span></button>
        </div>
      </header>
      <div v-show="sections.rules">
        <div v-if="rulesLoading && !rules.length" class="tsa-rules__state">
          <div v-for="n in 3" :key="'rsk' + n" class="tsa-skeleton-card tsa-skeleton-rule" />
        </div>
        <div v-else-if="rulesError" class="tsa-empty tsa-empty--sm" role="alert">
          {{ t('规则加载失败') }}：{{ rulesError }}
          <button type="button" class="btn btn-sm" @click="loadRules">{{ t('重试') }}</button>
        </div>
        <template v-else>
          <div class="tsa-rules__grid">
            <button
              v-for="r in visibleRules"
              :key="r.code"
              type="button"
              class="tsa-rule"
              @click="ruleModal = r"
            >
              <div class="tsa-rule__top"><b>{{ t(r.name) }}</b><code>{{ r.code }}</code></div>
              <div v-if="lang === 'zh-CN'" class="tsa-rule__meta">{{ r.detector }} · {{ r.algorithm }}</div>
              <div v-else class="tsa-rule__meta">{{ t('阈值规则由服务端规则字典配置') }}</div>
              <div class="tsa-rule__metrics">{{ Object.keys(r.metrics || {}).join(' / ') }}</div>
            </button>
          </div>
          <div v-if="rules.length > 9 || ruleMeta.tuningNote" class="tsa-rules__foot">
            <button
              v-if="rules.length > 9"
              type="button"
              class="tsa-link"
              @click="rulesExpanded = !rulesExpanded"
            >{{ rulesExpanded ? t('收起') : t('展开全部 {n} 条', { n: rules.length }) }}</button>
            <span v-if="ruleMeta.nature" class="tsa-rules__nature">{{ ruleMeta.nature }}</span>
            <span v-if="ruleMeta.tuningNote" class="tsa-rules__note">{{ ruleMeta.tuningNote }}</span>
          </div>
        </template>
      </div>
    </section>

    <TsEvidenceDrawer
      :open="drawer.open"
      :event="drawer.event"
      :evidence="drawer.evidence"
      :rule="drawer.event ? ruleOf(drawer.event.ruleCode) : null"
      :loading="drawer.loading"
      :error="drawer.error"
      @close="closeDrawer"
      @locate="locateEvent"
      @retry="retryEvidence"
    />

    <AppModal :open="!!ruleModal" :title="ruleModal ? t(ruleModal.name) : t('规则详情')" @close="ruleModal = null">
      <div v-if="ruleModal" class="tsa-rule-modal">
        <div class="tsa-rule-modal__head">
          <code>{{ ruleModal.code }}</code>
          <span v-if="lang === 'zh-CN'">{{ ruleModal.detector }} · {{ ruleModal.algorithm }}</span>
          <span v-else>{{ t('阈值规则由服务端规则字典配置') }}</span>
        </div>
        <p v-if="ruleMeta.nature" class="tsa-rule-modal__note">{{ ruleMeta.nature }}</p>
        <table v-if="ruleDetailRows.length" class="tsa-rule-table">
          <thead>
            <tr>
              <th>{{ t('测点类型') }}</th>
              <th>{{ t('参数') }}</th>
              <th>{{ t('取值') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in ruleDetailRows" :key="`${row.metric}|${row.key}`">
              <td>{{ metricLabel(row.metric) }}</td>
              <td><code>{{ row.key || '—' }}</code></td>
              <td>{{ row.value }}</td>
            </tr>
          </tbody>
        </table>
        <p v-else class="tsa-rule-modal__note">{{ t('该规则未配置细分阈值参数') }}</p>
        <p v-if="ruleMeta.tuningNote" class="tsa-rule-modal__note">{{ ruleMeta.tuningNote }}</p>
      </div>
    </AppModal>
  </div>
</template>
