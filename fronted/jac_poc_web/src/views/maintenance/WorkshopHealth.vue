<template>
  <div class="pdm-page">
    <!-- 运营条：只放数据时钟与刷新，不重复 App 的页面大标题 -->
    <div class="pdm-toolbar panel">
      <div class="pdm-toolbar-main">
        <div class="pdm-toolbar-copy">
          <div class="pdm-eyebrow">{{ t('涂装车间 · PdM 运营视图') }}</div>
          <div class="pdm-toolbar-sub">{{ t('从健康快照锁定需处置设备，用近 24h 时序越限交叉验证。') }}</div>
        </div>
        <div class="pdm-clock">
          <span class="pdm-live-dot" :class="{ stale: O && O.freshness && O.freshness.stale }"></span>
          <span v-if="O">{{ t('健康快照') }} <b>{{ O.asOf }}</b> · {{ t('距业务当前时间 {n} 天', { n: O.freshness.ageDays }) }}</span>
          <span v-else>{{ t('健康快照加载中…') }}</span>
        </div>
      </div>
      <div class="pdm-filters">
        <label class="pdm-field">
          <span>{{ t('快照日') }}</span>
          <select v-model="filters.asof" class="pdm-select">
            <option value="">{{ t('最新快照') }}</option>
            <option v-for="d in (O && O.dates) || []" :key="d" :value="d">{{ d }}</option>
          </select>
        </label>
        <label class="pdm-field">
          <span>{{ t('区域') }}</span>
          <select v-model="filters.area" class="pdm-select">
            <option value="">{{ t('全部区域') }}</option>
            <option v-for="a in (O && O.options.areas) || []" :key="a" :value="a">{{ a }}</option>
          </select>
        </label>
        <label class="pdm-field">
          <span>{{ t('产线') }}</span>
          <select v-model="filters.line" class="pdm-select">
            <option value="">{{ t('全部产线') }}</option>
            <option v-for="l in (O && O.options.lines) || []" :key="l" :value="l">{{ l }}</option>
          </select>
        </label>
        <div class="pdm-filter-actions">
          <label class="pdm-auto">
            <input v-model="filters.auto" type="checkbox" />
            <span>{{ t('自动刷新 60s') }}</span>
          </label>
          <button class="btn btn-sm" :disabled="loading || tsLoading" @click="refreshAll">
            {{ loading || tsLoading ? t('刷新中…') : t('刷新') }}
          </button>
        </div>
      </div>
      <div class="pdm-filter-state">
        <span class="tag tag-gray">{{ t('共 {n} 台设备', { n: (O && O.scope.equipmentCount) || 0 }) }}</span>
        <span v-if="filters.area" class="tag tag-blue">{{ filters.area }}</span>
        <span v-if="filters.line" class="tag tag-blue">{{ filters.line }}</span>
        <button v-if="filters.area || filters.line" class="btn btn-sm" type="button" @click="clearFilters">{{ t('清除筛选') }}</button>
        <span class="pdm-refresh-note" v-if="lastRefresh">{{ t('最近刷新 {time}', { time: lastRefresh }) }}</span>
      </div>
      <div v-if="err" class="pdm-error">{{ t('加载失败：') }}{{ err }} <button class="btn btn-sm" type="button" @click="refreshAll">{{ t('重试') }}</button></div>
    </div>

    <div v-if="!O && loading" class="grid grid-3 pdm-kpi-grid">
      <div v-for="n in 6" :key="'sk' + n" class="panel pdm-skeleton"></div>
    </div>

    <template v-if="O">
      <!-- 六个 KPI -->
      <div class="pdm-kpi-grid">
        <article v-for="k in kpis" :key="k.key" class="panel kpi-card pdm-kpi" :class="k.tone">
          <div class="pdm-kpi-head">
            <span class="kpi-label">{{ k.label }}</span>
            <span class="pdm-kpi-mark" aria-hidden="true">{{ k.mark }}</span>
          </div>
          <div class="kpi-value">{{ k.value }}<span class="unit" v-if="k.unit">{{ k.unit }}</span></div>
          <div class="kpi-foot">{{ k.foot }}</div>
        </article>
      </div>

      <div class="pdm-view-tools">
        <span>{{ t('视图') }}</span>
        <button class="pdm-link" @click="expandAll">{{ t('全部展开') }}</button>
        <button class="pdm-link" @click="collapseAll">{{ t('全部收起') }}</button>
        <span class="pdm-view-hint">{{ t('折叠只隐藏内容，数据仍保留') }}</span>
      </div>

      <!-- 区域矩阵 -->
      <section class="panel mb14 pdm-matrix-panel">
        <div class="pdm-panel-head">
          <div>
            <div class="panel-title">{{ t('区域健康矩阵') }}</div>
            <div class="pdm-panel-sub">{{ t('按区域最低健康分着色；点击区域筛选风险设备。') }}</div>
          </div>
          <div class="pdm-head-actions">
            <span v-if="!sections.matrix" class="tag tag-gray">{{ t('{n} 区域 · {m} 个窗口', { n: O.matrix.length, m: O.kpis.failureWindows }) }}</span>
            <div class="pdm-legend">
              <span v-for="l in bands" :key="l.key" class="pdm-legend-item">
                <i :class="'band-dot band-' + l.key"></i>{{ l.label }}
              </span>
            </div>
            <button class="pdm-collapse" :aria-expanded="sections.matrix" @click="toggleSection('matrix')">
              {{ sections.matrix ? t('收起') : t('展开') }}<span class="pdm-chevron" :class="{ open: sections.matrix }">⌄</span>
            </button>
          </div>
        </div>
        <div class="pdm-matrix" v-show="sections.matrix">
          <button
            v-for="a in O.matrix"
            :key="a.area"
            class="pdm-matrix-cell"
            :class="['band-' + a.band, { active: filters.area === a.area }]"
            :aria-pressed="filters.area === a.area"
            @click="toggleArea(a.area)"
          >
            <span class="pdm-matrix-name">{{ a.area }}</span>
            <span class="pdm-matrix-score">{{ a.minHealth == null ? '—' : a.minHealth }}<small>{{ t('分') }}</small></span>
            <span class="pdm-matrix-meta">
              {{ t('{n} 台', { n: a.equipmentCount }) }} · {{ t('窗口 {n}', { n: a.failureWindows }) }} · {{ t('越限 {n}', { n: a.exceeded }) }}
            </span>
          </button>
        </div>
      </section>

      <div class="pdm-lower">
        <!-- TopN 风险设备 -->
        <section class="panel pdm-risk-panel">
          <div class="pdm-panel-head">
            <div>
              <div class="panel-title">{{ t('风险设备 Top {n}', { n: O.topRisks.length }) }}</div>
              <div class="pdm-panel-sub">{{ t('活跃窗口优先，其次健康分、越限与置信度。') }}</div>
            </div>
            <div class="pdm-head-actions">
              <span v-if="!sections.risk && O.topRisks.length" class="tag tag-gray">{{ t('Top {n} · 最高风险 {name} {score}', { n: O.topRisks.length, name: O.topRisks[0].name, score: O.topRisks[0].score }) }}</span>
              <span class="tag tag-gray">{{ t('按风险排序') }}</span>
              <button class="pdm-collapse" :aria-expanded="sections.risk" @click="toggleSection('risk')">
                {{ sections.risk ? t('收起') : t('展开') }}<span class="pdm-chevron" :class="{ open: sections.risk }">⌄</span>
              </button>
            </div>
          </div>
          <div class="pdm-table-wrap" v-show="sections.risk">
            <table class="tbl pdm-risk-table">
              <thead>
                <tr>
                  <th style="width:48px">{{ t('排名') }}</th>
                  <th>{{ t('设备') }}</th>
                  <th style="width:150px">{{ t('健康度 / 近 7 日') }}</th>
                  <th>{{ t('故障窗口') }}</th>
                  <th style="width:82px">{{ t('提前量') }}</th>
                  <th style="width:88px">{{ t('风险') }}</th>
                  <th style="width:66px">{{ t('操作') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in O.topRisks" :key="r.equipment" :class="{ 'row-alarm': r.riskLevel === 'high' }">
                  <td><span class="pdm-rank" :class="'rank-' + r.riskLevel">{{ r.rank }}</span></td>
                  <td>
                    <button class="pdm-device" :title="r.equipment" @click="openDrawer(r)">
                      <span class="pdm-device-name">{{ r.name }}</span>
                      <span class="pdm-device-code">{{ r.equipment }}</span>
                      <span class="pdm-device-meta">{{ r.station || '—' }} · {{ r.metric || '—' }}</span>
                    </button>
                  </td>
                  <td>
                    <div class="pdm-score-cell">
                      <b :class="scoreTone(r.score)">{{ r.score == null ? '—' : r.score }}</b>
                      <svg class="pdm-spark" viewBox="0 0 92 26" preserveAspectRatio="none" aria-hidden="true">
                        <polyline :points="sparkline(r.scoreHistory)" fill="none" :stroke="sparkColor(r.score)" stroke-width="1.7" />
                      </svg>
                      <span class="pdm-delta" :class="deltaTone(r.scoreDelta1d)">
                        {{ deltaText(r.scoreDelta1d) }}
                      </span>
                    </div>
                  </td>
                  <td>
                    <span class="tag" :class="windowCls(r.failureWindow)">{{ windowTag(r.failureWindow) }}</span>
                    <div class="pdm-window-text">{{ windowText(r.failureWindow) }}</div>
                  </td>
                  <td><span class="pdm-lead">{{ r.leadDays == null ? '—' : t('{n} 天', { n: r.leadDays }) }}</span></td>
                  <td><span class="tag" :class="riskCls(r.riskLevel)">{{ riskLabel(r.riskLevel) }}</span></td>
                  <td><button class="btn btn-sm" type="button" @click="openDrawer(r)">{{ t('查看') }}</button></td>
                </tr>
                <tr v-if="!O.topRisks.length">
                  <td colspan="7" class="pdm-empty">{{ t('暂无风险设备') }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- 近 24h 测点异常密度 -->
        <section class="panel pdm-anomaly">
          <div class="pdm-panel-head">
            <div>
              <div class="panel-title">{{ t('近 24h 测点异常密度') }}</div>
              <div class="pdm-panel-sub">{{ t('TDengine 运行态 · 只读巡检，不写告警池') }}</div>
            </div>
            <div class="pdm-head-actions">
              <span v-if="!sections.anomaly" class="tag tag-gray">{{ t('展开查看 24h 明细') }}</span>
              <span v-if="S && S.source" class="tag tag-gray">{{ S.source === 'snapshot' ? t('快照') : t('实时') }}</span>
              <span class="tag tag-yellow">24h</span>
              <button class="btn btn-sm" type="button" v-if="S && S.source === 'snapshot'" @click="loadTs(true)">{{ t('实时重算') }}</button>
              <button class="pdm-collapse" :aria-expanded="sections.anomaly" @click="toggleSection('anomaly')">
                {{ sections.anomaly ? t('收起') : t('展开') }}<span class="pdm-chevron" :class="{ open: sections.anomaly }">⌄</span>
              </button>
            </div>
          </div>
          <div v-show="sections.anomaly">
          <div v-if="tsErr" class="pdm-error">{{ t('加载失败：') }}{{ tsErr }}</div>
          <div v-else-if="!S" class="pdm-ts-loading">{{ t('时序汇总加载中…') }}</div>
          <div v-else-if="S.available === false || !S.summary || !S.window" class="pdm-ts-loading">{{ t('24h 快照尚未生成') }} <button class="btn btn-sm" type="button" @click="loadTs(true)">{{ t('实时重算') }}</button></div>
          <template v-else>
            <div class="pdm-anomaly-kpis">
              <div class="pdm-anomaly-kpi">
                <span>{{ t('24h 越限点') }}</span>
                <b>{{ fmtNum(S.summary.limit.points) }}</b>
              </div>
              <div class="pdm-anomaly-kpi">
                <span>{{ t('异常事件') }}</span>
                <b>{{ fmtNum((S.summary.anomaly.segments || 0) + (S.summary.anomaly.outliers || 0)) }}</b>
              </div>
              <div class="pdm-anomaly-kpi">
                <span>{{ t('涉及系列') }}</span>
                <b>{{ fmtNum(S.summary.limit.subjects) }}<small>/{{ fmtNum(S.seriesScanned) }}</small></b>
              </div>
            </div>
            <div ref="densityEl" class="pdm-density"></div>
            <div class="pdm-series-head">
              <span>{{ t('测点排行') }}</span>
              <span class="pdm-series-clock">{{ t('数据末端 {t}', { t: S.dataEnd.lastRunSample || '—' }) }}</span>
            </div>
            <div class="pdm-series-list" v-if="S.topSeries.length">
              <button v-for="s in S.topSeries.slice(0, 4)" :key="s.entity + '|' + s.param" class="pdm-series-row" @click="goSeries(s)">
                <span class="pdm-series-main">
                  <b>{{ s.deviceCode || s.entity }}</b>
                  <small>{{ s.label }} · {{ s.area || '—' }}</small>
                </span>
                <span class="pdm-series-tags">
                  <span v-if="s.limitPoints" class="tag tag-red">{{ t('越限点 {n}', { n: s.limitPoints }) }}</span>
                  <span v-if="s.anomalyEvents" class="tag tag-yellow">{{ t('异常 {n}', { n: s.anomalyEvents }) }}</span>
                  <span v-if="s.peak != null" class="pdm-series-peak">{{ t('峰值 {v} {unit}', { v: s.peak, unit: s.unit || '' }) }}</span>
                </span>
                <span class="pdm-series-arrow" aria-hidden="true">›</span>
              </button>
            </div>
            <div v-else class="pdm-empty pdm-ts-empty">{{ t('近 24h 没有测点越限或异常') }}</div>
            <div class="pdm-ts-foot">
              <span>{{ S.window.start }} ~ {{ S.window.stop }}</span>
              <span>{{ t('样本末端 {t}', { t: S.dataEnd.lastSample || '—' }) }}</span>
            </div>
          </template>
          </div>
        </section>
      </div>

      <!-- 指标口径 -->
      <section class="panel pdm-footnotes">
        <div class="pdm-footnotes-head">
          <div class="pdm-footnotes-title">{{ t('指标口径') }}</div>
          <div class="pdm-head-actions">
            <span v-if="!sections.notes" class="tag tag-gray">{{ t('评分 / 告警 / 时间口径') }}</span>
            <button class="pdm-collapse" :aria-expanded="sections.notes" @click="toggleSection('notes')">
              {{ sections.notes ? t('收起') : t('展开') }}<span class="pdm-chevron" :class="{ open: sections.notes }">⌄</span>
            </button>
          </div>
        </div>
        <div v-show="sections.notes">
        <dl class="pdm-defs">
          <div><dt>{{ t('在线设备') }}</dt><dd>{{ t('当日可评分设备数 / 台账在用设备数（每日 ETL 例行重算并覆盖）；未覆盖到的设备不计在线。') }}</dd></div>
          <div><dt>{{ t('平均健康度') }}</dt><dd>{{ t('最新快照内所有设备健康分的算术平均，满分 100。') }}</dd></div>
          <div><dt>{{ t('需处置 / 故障窗口') }}</dt><dd>{{ t('健康分 < 70 或 failure_window 为未处置窗口（含预测型）；窗口文本含“暂不预警”的不计。') }}</dd></div>
          <div><dt>{{ t('未闭环告警') }}</dt><dd>{{ t('报警中心全池未闭环（含巡检产生的告警）；两项分别展示，不重复相加。') }}</dd></div>
          <div><dt>{{ t('平均预警提前量') }}</dt><dd>{{ t('预测型窗口开始日 − 首次预警快照日，仅统计有活跃预测窗口的设备。') }}</dd></div>
          <div><dt>{{ t('区域与时间口径') }}</dt><dd>{{ t('矩阵取区域最低健康分，不冒充真实工位；健康快照截止 {d}，TDengine 数据截止 {t}。', { d: O.asOf, t: (S && S.dataEnd && S.dataEnd.lastSample) || '—' }) }}</dd></div>
        </dl>
        <div class="pdm-disclaimer">{{ t('本页只读，不修改告警、工单或阈值；快照为历史数据，不代表设备此刻在线。') }}</div>
        </div>
      </section>
    </template>

    <div v-else-if="err" class="panel pdm-fatal">
      <div class="panel-title">{{ t('车间健康总览加载失败') }}</div>
      <div>{{ err }}</div>
      <button class="btn btn-sm" style="margin-top:12px" @click="refreshAll">{{ t('重试') }}</button>
    </div>

    <!-- 设备风险详情抽屉 -->
    <Teleport to="body">
      <div v-if="drawer" class="modal-mask pdm-drawer-mask" @click.self="drawer = null">
        <div class="modal pdm-drawer" role="dialog" aria-modal="true" :aria-label="t('设备风险详情')">
          <div class="modal-head">
            <div>
              <h3>{{ t('设备风险详情') }}</h3>
              <div class="pdm-drawer-code">{{ drawer.equipment }}</div>
            </div>
            <button class="modal-close" :aria-label="t('关闭')" @click="drawer = null">×</button>
          </div>
          <div class="modal-body">
            <div class="pdm-drawer-hero">
              <div>
                <div class="pdm-drawer-name">{{ drawer.name }}</div>
                <div class="pdm-drawer-meta">{{ drawer.station || '—' }} · {{ drawer.line || '—' }}</div>
              </div>
              <div class="pdm-drawer-score">
                <b :class="scoreTone(drawer.score)">{{ drawer.score == null ? '—' : drawer.score }}</b>
                <span>{{ t('健康度') }}</span>
                <span class="tag" :class="riskCls(drawer.riskLevel)">{{ riskLabel(drawer.riskLevel) }}</span>
              </div>
            </div>

            <div class="pdm-drawer-grid">
              <div><span>{{ t('当前退化指标') }}</span><b>{{ drawer.metric || '—' }}</b></div>
              <div><span>{{ t('当前值 / 阈值') }}</span><b>{{ drawer.current == null ? '—' : drawer.current }} / {{ drawer.threshold == null ? '—' : drawer.threshold }} {{ drawer.unit }}</b></div>
              <div><span>{{ t('根因分类') }}</span><b>{{ drawer.cause || '—' }}</b></div>
              <div><span>{{ t('置信度') }}</span><b>{{ drawer.confidence == null ? '—' : drawer.confidence }}</b></div>
              <div><span>{{ t('预警提前量') }}</span><b>{{ drawer.leadDays == null ? '—' : t('{n} 天', { n: drawer.leadDays }) }}</b></div>
              <div><span>{{ t('较上一快照') }}</span><b :class="deltaTone(drawer.scoreDelta1d)">{{ deltaText(drawer.scoreDelta1d) }}</b></div>
              <div><span>{{ t('首次预警') }}</span><b>{{ drawer.firstAlert || '—' }}</b></div>
              <div><span>{{ t('快照日') }}</span><b>{{ drawer.date || '—' }}</b></div>
            </div>

            <div class="detail-section">
              <h4>{{ t('故障窗口') }}</h4>
              <div class="pdm-drawer-window">
                <span class="tag" :class="windowCls(drawer.failureWindow)">{{ windowTag(drawer.failureWindow) }}</span>
                <span>{{ windowText(drawer.failureWindow) }}</span>
              </div>
              <div v-if="drawer.failureWindow.predictive && drawer.failureWindow.days" class="pdm-drawer-note">
                {{ t('预测窗口 {start} ~ {end} · 持续 {n} 天', { start: drawer.failureWindow.start, end: drawer.failureWindow.end, n: drawer.failureWindow.days }) }}
              </div>
              <div v-else-if="drawer.failureWindow.state !== 'window'" class="pdm-drawer-note">
                {{ t('该设备当前没有活跃故障窗口。') }}
              </div>
            </div>

            <div class="detail-section">
              <h4>{{ t('近 7 次健康分') }}</h4>
              <div class="pdm-history" v-if="drawer.scoreHistory.length">
                <div v-for="h in drawer.scoreHistory" :key="h.date" class="pdm-history-row">
                  <span>{{ h.date }}</span>
                  <div class="pdm-history-track"><i :style="{ width: Math.max(2, h.score) + '%' }" :class="scoreTone(h.score)"></i></div>
                  <b :class="scoreTone(h.score)">{{ h.score }}</b>
                </div>
              </div>
              <div v-else class="pdm-empty">{{ t('暂无历史健康分') }}</div>
            </div>

            <div class="detail-section">
              <h4>{{ t('维护窗口') }}</h4>
              <div class="pdm-drawer-window">
                <span class="tag" :class="drawer.maintainWindow.done ? 'tag-green' : 'tag-gray'">{{ maintainLabel(drawer.maintainWindow) }}</span>
                <span>{{ drawer.maintain || t('暂无维护安排') }}</span>
              </div>
            </div>

            <div class="pdm-drawer-actions">
              <button class="btn btn-sm btn-primary" @click="goFoundation(drawer)">{{ t('查看时序诊断') }}</button>
              <button class="btn btn-sm" @click="goAlarm">{{ t('告警中心') }}</button>
              <button class="btn btn-sm" @click="drawer = null">{{ t('关闭') }}</button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { getPdmOverview, getPdmTsSummary, getTsPoints } from '@/api';
import { mountChart, baseAxis, CHART_TEXT, useChartCleanup } from '@/utils/chart';
import { useLocale } from '@/i18n';
import {
  flattenEquipDevices, guessHealthTsDevice, guessHealthTsTarget,
  resolveHealthTsDevice, resolveHealthTsTarget,
} from '@/utils/healthTsLink';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const str = (v) => (Array.isArray(v) ? String(v[0] || '') : String(v || ''));
const q = route.query || {};
const filters = reactive({
  asof: str(q.asof),
  area: str(q.area),
  line: str(q.line),
  auto: str(q.auto) !== '0',
});

/** 页面分区折叠：默认展示 Top 风险与 24h 异常密度，矩阵/口径按需展开 */
const SECTION_KEY = 'jac.workshop.sections';
const DEFAULT_SECTIONS = { matrix: false, risk: true, anomaly: true, notes: false };
function readSections() {
  try {
    const saved = JSON.parse(localStorage.getItem(SECTION_KEY) || '{}');
    return { ...DEFAULT_SECTIONS, ...(saved && typeof saved === 'object' ? saved : {}) };
  } catch {
    return { ...DEFAULT_SECTIONS };
  }
}
const sections = reactive(readSections());
function saveSections() {
  try { localStorage.setItem(SECTION_KEY, JSON.stringify(sections)); } catch { /* 隐私模式 */ }
}
function toggleSection(key) {
  sections[key] = !sections[key];
  saveSections();
  if (key === 'anomaly' && sections.anomaly) {
    nextTick(() => { renderDensity(); densityChart.value?.resize(); });
  }
}
function expandAll() {
  for (const key of Object.keys(sections)) sections[key] = true;
  saveSections();
  nextTick(() => { renderDensity(); densityChart.value?.resize(); });
}
function collapseAll() {
  for (const key of Object.keys(sections)) sections[key] = false;
  saveSections();
}
watch(sections, saveSections, { deep: true });

const O = ref(null);
const S = ref(null);
const err = ref('');
const tsErr = ref('');
const loading = ref(false);
const tsLoading = ref(false);
const lastRefresh = ref('');
const drawer = ref(null);
const densityEl = ref(null);
const densityChart = ref(null);
let timer = null;
let reqSeq = 0;

const bands = computed(() => [
  { key: 'normal', label: t('正常') },
  { key: 'watch', label: t('关注') },
  { key: 'warning', label: t('预警') },
  { key: 'fault', label: t('故障') },
]);

const kpis = computed(() => {
  if (!O.value) return [];
  const k = O.value.kpis;
  const online = k.online || {};
  const alarm = O.value.alarms || {};
  const rd = (alarm.byLevel && alarm.byLevel['红灯']) || 0;
  return [
    {
      key: 'online', label: t('在线设备'), mark: '◉', tone: 'kpi-ok',
      value: fmtNum(online.value), unit: t('/ {n} 台', { n: online.totalDevices }),
      foot: t('台账 {a} 个资源 · {b} 个工位未纳入监测', { a: online.ledgerActive, b: online.unmonitoredStations }),
    },
    {
      key: 'health', label: t('平均健康度'), mark: '◍',
      tone: k.avgHealth == null ? '' : (k.avgHealth < 70 ? 'kpi-danger' : (k.avgHealth < 85 ? 'kpi-warn' : 'kpi-ok')),
      value: k.avgHealth == null ? '—' : k.avgHealth, unit: t('分'),
      foot: t('满分 100 · {n} 台设备参与平均', { n: online.value }),
    },
    {
      key: 'disposal', label: t('需处置'), mark: '△',
      tone: k.needDisposal > 0 ? 'kpi-danger' : 'kpi-ok',
      value: fmtNum(k.needDisposal), unit: t('台'),
      foot: t('健康分 < 70 或存在活跃故障窗口'),
    },
    {
      key: 'window', label: t('故障窗口'), mark: '⌁',
      tone: k.failureWindows > 0 ? 'kpi-warn' : 'kpi-ok',
      value: fmtNum(k.failureWindows), unit: t('个'),
      foot: t('预测型窗口，需安排停机检修'),
    },
    {
      key: 'alarm', label: t('未闭环告警'), mark: '!',
      tone: k.openAlarms > 0 ? 'kpi-danger' : 'kpi-ok',
      value: fmtNum(k.openAlarms), unit: t('条'),
      foot: t('巡检 {n} 条待处置 · 红灯 {m} 条', { n: alarm.inspectPending || 0, m: rd }),
    },
    {
      key: 'lead', label: t('平均预警提前量'), mark: '↗',
      tone: 'kpi-ok',
      value: k.avgLeadDays == null ? '—' : k.avgLeadDays, unit: t('天'),
      foot: t('首次预警 → 窗口开始 · 样本 {n} 台', { n: k.leadSampleN || 0 }),
    },
  ];
});

function fmtNum(n) {
  if (n == null || Number.isNaN(Number(n))) return '—';
  return Number(n).toLocaleString('zh-CN');
}
function scoreTone(score) {
  if (score == null) return '';
  if (score < 55) return 'tone-red';
  if (score < 70) return 'tone-orange';
  if (score < 85) return 'tone-yellow';
  return 'tone-green';
}
function sparkColor(score) {
  if (score == null) return '#999999';
  if (score < 70) return '#CC000C';
  if (score < 85) return '#EB6100';
  return '#1BA86E';
}
function sparkline(history) {
  const vals = (history || []).map((h) => Number(h.score)).filter((v) => !Number.isNaN(v));
  if (vals.length < 2) return '';
  const w = 92;
  const h = 26;
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const span = max - min || 1;
  return vals.map((v, i) => `${(i / (vals.length - 1)) * w},${h - 3 - ((v - min) / span) * (h - 6)}`).join(' ');
}
function deltaText(v) {
  if (v == null) return '—';
  if (v === 0) return '0.0';
  return (v > 0 ? '+' : '') + Number(v).toFixed(1);
}
function deltaTone(v) {
  if (v == null || v === 0) return '';
  return v > 0 ? 'tone-green' : 'tone-red';
}
function riskLabel(level) {
  return { high: t('高风险'), medium: t('中风险'), low: t('低风险') }[level] || t('低风险');
}
function riskCls(level) {
  return { high: 'tag-red', medium: 'tag-yellow', low: 'tag-green' }[level] || 'tag-gray';
}
function windowCls(w) {
  if (!w) return 'tag-gray';
  if (w.state === 'window') return w.predictive ? 'tag-yellow' : 'tag-red';
  if (w.state === 'resolved') return 'tag-green';
  return 'tag-gray';
}
function windowTag(w) {
  if (!w) return t('未解析');
  if (w.state === 'window') return w.predictive ? t('预估窗口') : t('活跃窗口');
  if (w.state === 'resolved') return t('已处置');
  if (w.state === 'none') return t('暂不预警');
  return t('未解析');
}
function windowText(w) {
  if (!w) return '—';
  if (w.state === 'window') return `${w.start} ~ ${w.end}`;
  if (w.state === 'resolved') return t('已处置');
  if (w.state === 'none') return t('暂不预警');
  return w.raw || t('未解析');
}
function maintainLabel(m) {
  if (!m || m.state === 'unknown') return t('未安排');
  if (m.done) return t('已完成');
  if (m.state === 'none') return t('计划保养');
  return t('计划维护');
}

function syncQuery() {
  const query = {};
  if (filters.asof) query.asof = filters.asof;
  if (filters.area) query.area = filters.area;
  if (filters.line) query.line = filters.line;
  if (!filters.auto) query.auto = '0';
  router.replace({ path: route.path, query }).catch(() => {});
}

async function loadOverview() {
  const seq = ++reqSeq;
  loading.value = true;
  err.value = '';
  try {
    const params = { top: 8 };
    if (filters.asof) params.asof = filters.asof;
    if (filters.area) params.area = filters.area;
    if (filters.line) params.line = filters.line;
    const data = await getPdmOverview(params);
    if (seq !== reqSeq) return;
    O.value = data;
    lastRefresh.value = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    if (drawer.value) {
      const next = data.topRisks.find((r) => r.equipment === drawer.value.equipment);
      drawer.value = next || null;
    }
  } catch (e) {
    if (seq === reqSeq) err.value = (e && e.message) || String(e);
  } finally {
    if (seq === reqSeq) loading.value = false;
  }
}

async function loadTs(live = false) {
  tsLoading.value = true;
  tsErr.value = '';
  try {
    const params = { hours: 24, anchor: 'data_end', methods: 'limit', run_state: 1, top: 10 };
    let data = await getPdmTsSummary({ ...params, mode: live ? 'live' : 'snapshot' });
    // 快照尚未生成时自动补一次实时计算；用户不用先点“实时重算”才能看到密度图。
    if (!live && data && data.available === false) {
      data = await getPdmTsSummary({ ...params, mode: 'live' });
    }
    S.value = data;
    await nextTick();
    renderDensity();
  } catch (e) {
    tsErr.value = (e && e.message) || String(e);
  } finally {
    tsLoading.value = false;
  }
}

function renderDensity() {
  if (!densityEl.value || !S.value || !S.value.hourly) return;
  const rows = S.value.hourly;
  densityChart.value = mountChart(densityEl.value, {
    backgroundColor: 'transparent',
    textStyle: CHART_TEXT,
    animation: false,
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { top: 0, right: 0, textStyle: CHART_TEXT, itemWidth: 10, itemHeight: 10 },
    grid: { left: 34, right: 12, top: 32, bottom: 28 },
    xAxis: baseAxis({
      type: 'category',
      data: rows.map((x) => String(x.hour || '').slice(11, 16)),
      axisLabel: { color: '#666666', fontSize: 10, interval: 3 },
    }),
    yAxis: baseAxis({ type: 'value', minInterval: 1, name: t('点数'), nameTextStyle: { color: '#999999', fontSize: 10 } }),
    series: [
      {
        name: t('越限点/小时'), type: 'bar', barMaxWidth: 12,
        data: rows.map((x) => x.limitPoints || 0),
        itemStyle: { color: '#EB6100', borderRadius: [2, 2, 0, 0] },
      },
      {
        name: t('异常段/小时'), type: 'line', step: 'middle', symbol: 'none',
        data: rows.map((x) => (x.anomalySegments || 0) + (x.outliers || 0)),
        lineStyle: { color: '#CC000C', width: 1.6 }, itemStyle: { color: '#CC000C' },
      },
    ],
  }, { notMerge: true });
}

function toggleArea(area) {
  filters.area = filters.area === area ? '' : area;
}
function clearFilters() {
  filters.area = '';
  filters.line = '';
  filters.asof = '';
}
function openDrawer(r) {
  drawer.value = r;
}
let tsDeviceCache = null;
let tsDevicePromise = null;
function loadTsDeviceIndex() {
  if (tsDeviceCache) return Promise.resolve(tsDeviceCache);
  if (!tsDevicePromise) {
    tsDevicePromise = getTsPoints({ source: 'equip', live: 0 })
      .then((data) => {
        tsDeviceCache = flattenEquipDevices(data);
        return tsDeviceCache;
      })
      .catch((e) => {
        tsDevicePromise = null;
        throw e;
      });
  }
  return tsDevicePromise;
}
async function goFoundation(r) {
  const row = r || drawer.value;
  drawer.value = null;
  let devices = [];
  try {
    devices = await loadTsDeviceIndex();
  } catch {
    devices = [];
  }
  const device = resolveHealthTsDevice(row, devices) || guessHealthTsDevice(row);
  if (device && device.entity) {
    router.push({ path: '/maintenance/foundation', query: { source: 'equip', entity: device.entity } });
    return;
  }
  let target = null;
  try {
    target = resolveHealthTsTarget(row, devices);
  } catch {
    target = null;
  }
  if (!target) {
    const code = String(row?.equipment || '').split('/').pop();
    const hit = (S.value && S.value.topSeries || []).find((s) => s.deviceCode === code || s.entity === row?.equipment);
    target = hit ? { key: `${hit.entity}|${hit.param}` } : guessHealthTsTarget(row);
  }
  const query = target && target.key
    ? { source: 'equip', key: target.key }
    : { source: 'equip', key: guessHealthTsTarget(row)?.key };
  if (!query.key) delete query.key;
  router.push({ path: '/maintenance/foundation', query });
}
function goSeries(s) {
  router.push({ path: '/maintenance/foundation', query: { source: 'equip', key: `${s.entity}|${s.param}` } });
}
function goAlarm() {
  drawer.value = null;
  router.push('/alarm');
}

async function refreshAll() {
  await Promise.allSettled([loadOverview(), loadTs()]);
}
function armTimer() {
  if (timer) clearInterval(timer);
  timer = null;
  if (filters.auto) {
    timer = setInterval(() => { loadOverview(); loadTs(); }, 60000);
  }
}
function onKey(e) {
  if (e.key === 'Escape' && drawer.value) drawer.value = null;
}

watch(() => [filters.asof, filters.area, filters.line], async () => {
  await loadOverview();
  syncQuery();
});
watch(() => filters.auto, () => { armTimer(); syncQuery(); });

useChartCleanup(densityChart);

onMounted(async () => {
  window.addEventListener('keydown', onKey);
  armTimer();
  loadTsDeviceIndex().catch(() => {});
  await refreshAll();
});
onBeforeUnmount(() => {
  if (timer) clearInterval(timer);
  window.removeEventListener('keydown', onKey);
});
</script>

<style scoped>
.pdm-page { display: flex; flex-direction: column; gap: 12px; }
.pdm-toolbar { padding: 16px 18px; }
.pdm-toolbar-main { display: flex; align-items: flex-start; gap: 20px; flex-wrap: wrap; }
.pdm-toolbar-copy { flex: 1; min-width: 260px; }
.pdm-eyebrow { font-size: var(--fs-xs); letter-spacing: 0.08em; color: var(--c-primary); font-weight: 700; text-transform: uppercase; }
.pdm-toolbar-sub { margin-top: 5px; color: var(--c-text-2); font-size: var(--fs-body); line-height: 22px; }
.pdm-clock { display: flex; align-items: center; gap: 8px; color: var(--c-text-2); font-size: var(--fs-sm); line-height: 20px; padding-top: 2px; }
.pdm-clock b { font-family: var(--font-num); color: var(--c-text-1); }
.pdm-live-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--c-success); box-shadow: 0 0 0 3px var(--c-success-bg); flex-shrink: 0; }
.pdm-live-dot.stale { background: var(--c-warning); box-shadow: 0 0 0 3px var(--c-warning-bg); }
.pdm-filters { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--c-line); }
.pdm-field { display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-xs); color: var(--c-text-3); }
.pdm-select {
  height: 36px; min-width: 146px; padding: 0 30px 0 10px; border-radius: var(--r-md);
  border: 1px solid var(--c-line-strong); background: var(--c-bg); color: var(--c-text-1);
  font-family: var(--ff-body); font-size: var(--fs-body); cursor: pointer;
}
.pdm-select:focus-visible { outline: 2px solid var(--c-primary); outline-offset: 1px; }
.pdm-filter-actions { display: flex; align-items: center; gap: 12px; margin-left: auto; }
.pdm-auto { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-sm); color: var(--c-text-2); cursor: pointer; white-space: nowrap; }
.pdm-auto input { accent-color: var(--c-primary); width: 15px; height: 15px; }
.pdm-filter-state { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
.pdm-refresh-note { margin-left: auto; color: var(--c-text-3); font-size: var(--fs-xs); }
.pdm-link { border: 0; background: var(--c-primary-10); padding: 4px 8px; border-radius: var(--r-small); color: var(--c-primary); font-family: var(--ff-body); font-size: var(--fs-aux); font-weight: var(--fw-medium); cursor: pointer; }
.pdm-link:hover { background: var(--c-primary-20); color: var(--c-text-1); }
.pdm-error { margin-top: 10px; padding: 8px 10px; border-radius: var(--r-sm); background: var(--c-danger-bg); color: var(--c-danger); font-size: var(--fs-sm); }
.pdm-error .pdm-link { color: var(--c-danger); margin-left: 6px; }

.pdm-view-tools {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 0 2px; color: var(--c-text-3); font-size: var(--fs-xs);
}
.pdm-view-tools > span:first-child { font-weight: 500; color: var(--c-text-2); }
.pdm-view-tools .pdm-link {
  min-height: 36px; padding: 0 12px; border: 1px solid var(--c-primary); border-radius: var(--r-card);
  background: var(--c-primary); color: var(--c-on-primary); font-size: var(--fs-body); font-weight: var(--fw-medium);
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.pdm-view-tools .pdm-link:hover {
  background: linear-gradient(rgba(17, 17, 17, 0.10), rgba(17, 17, 17, 0.10)), var(--c-primary);
  border-color: var(--c-primary); color: var(--c-on-primary);
}
.pdm-view-hint { margin-left: auto; color: var(--c-text-3); }
.pdm-head-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
.pdm-collapse {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  min-height: 36px; padding: 0 12px; border: 1px solid var(--c-primary); border-radius: var(--r-card);
  background: var(--c-primary); color: var(--c-on-primary);
  font-family: var(--ff-body); font-size: var(--fs-body); font-weight: var(--fw-medium);
  cursor: pointer; transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.pdm-collapse:hover {
  background: linear-gradient(rgba(17, 17, 17, 0.10), rgba(17, 17, 17, 0.10)), var(--c-primary);
  border-color: var(--c-primary); color: var(--c-on-primary);
}
.pdm-collapse:focus-visible { outline: 2px solid var(--c-primary); outline-offset: 2px; }
.pdm-chevron { display: inline-block; font-size: var(--fs-aux); line-height: var(--lh-note); transition: transform 0.18s ease; }
.pdm-chevron.open { transform: rotate(180deg); }
.pdm-footnotes-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 8px; }
.pdm-footnotes-head .pdm-footnotes-title { margin-bottom: 0; }
.pdm-kpi-grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 12px; }
.pdm-kpi { padding: 14px 16px; min-width: 0; }
.pdm-kpi-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.pdm-kpi-mark { width: 24px; height: 24px; border-radius: var(--r-small); display: inline-flex; align-items: center; justify-content: center; font-size: var(--fs-aux); color: var(--c-primary); background: var(--c-primary-05); flex-shrink: 0; }
.pdm-kpi .kpi-value { font-size: 24px; margin-top: 10px; white-space: nowrap; }
.pdm-kpi .kpi-value .unit { font-size: var(--fs-sm); white-space: nowrap; }
.pdm-kpi .kpi-foot { min-height: 40px; }
.pdm-skeleton { height: 132px; background: linear-gradient(90deg, var(--c-bg-fill) 25%, #F3F3F3 37%, var(--c-bg-fill) 63%); background-size: 400% 100%; animation: pdm-shimmer 1.4s ease infinite; }
@keyframes pdm-shimmer { 0% { background-position: 100% 0; } 100% { background-position: 0 0; } }

.pdm-panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.pdm-panel-head .panel-title { margin-bottom: 2px; }
.pdm-panel-sub { color: var(--c-text-3); font-size: var(--fs-sm); line-height: 20px; }
.pdm-legend { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding-top: 2px; }
.pdm-legend-item { display: inline-flex; align-items: center; gap: 5px; color: var(--c-text-3); font-size: var(--fs-xs); }
.band-dot { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }

.pdm-matrix { display: grid; grid-template-columns: repeat(auto-fill, minmax(156px, 1fr)); gap: 8px; }
.pdm-matrix-cell {
  text-align: left; border: 1px solid var(--c-line); border-radius: var(--r-md);
  padding: 11px 12px 10px; background: var(--c-bg); cursor: pointer;
  display: flex; flex-direction: column; gap: 3px; min-height: 92px;
  transition: border-color 0.15s, transform 0.15s, box-shadow 0.15s;
  font-family: var(--ff-body);
}
.pdm-matrix-cell:hover { border-color: var(--c-primary-light); transform: translateY(-1px); }
.pdm-matrix-cell.active { border-color: var(--c-primary); box-shadow: inset 0 0 0 1px var(--c-primary); }
.pdm-matrix-name { font-size: var(--fs-sm); color: var(--c-text-2); line-height: 20px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pdm-matrix-score { font-family: var(--font-num); font-size: 24px; line-height: 1.1; font-weight: 700; color: var(--c-text-1); }
.pdm-matrix-score small { font-size: var(--fs-xs); font-weight: 400; color: var(--c-text-3); margin-left: 3px; }
.pdm-matrix-meta { font-size: var(--fs-xs); color: var(--c-text-3); line-height: 16px; white-space: normal; }
.pdm-matrix-cell.band-normal { background: linear-gradient(180deg, var(--c-success-bg), var(--c-bg) 72%); }
.pdm-matrix-cell.band-watch { background: linear-gradient(180deg, #F7F5F5, var(--c-bg) 72%); }
.pdm-matrix-cell.band-warning { background: linear-gradient(180deg, #F7F5F5, var(--c-bg) 72%); }
.pdm-matrix-cell.band-fault { background: linear-gradient(180deg, var(--c-danger-bg), var(--c-bg) 72%); }
.pdm-matrix-cell.band-normal .pdm-matrix-score { color: var(--c-success); }
.pdm-matrix-cell.band-watch .pdm-matrix-score { color: #EB6100; }
.pdm-matrix-cell.band-warning .pdm-matrix-score { color: var(--c-warning); }
.pdm-matrix-cell.band-fault .pdm-matrix-score { color: var(--c-danger); }
.band-normal { background-color: var(--c-success); }
.band-watch { background-color: #EB6100; }
.band-warning { background-color: var(--c-warning); }
.band-fault { background-color: var(--c-danger); }

.pdm-lower { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(360px, 0.85fr); gap: 12px; align-items: start; }
.pdm-risk-panel { min-width: 0; }
.pdm-table-wrap { overflow-x: auto; }
.pdm-risk-table { min-width: 760px; }
.pdm-risk-table th, .pdm-risk-table td { padding: 0 10px; }
.pdm-risk-table td { height: 66px; }
.pdm-rank { width: 24px; height: 24px; border-radius: 7px; display: inline-flex; align-items: center; justify-content: center; font-family: var(--font-num); font-size: var(--fs-sm); font-weight: 700; background: var(--c-bg-fill); color: var(--c-text-2); }
.pdm-rank.rank-high { background: var(--c-danger-bg); color: var(--c-danger); }
.pdm-rank.rank-medium { background: var(--c-warning-bg); color: var(--c-warning); }
.pdm-device { border: 0; background: none; padding: 0; text-align: left; cursor: pointer; display: flex; flex-direction: column; gap: 1px; max-width: 260px; font-family: var(--ff-body); }
.pdm-device-name { font-size: var(--fs-body); font-weight: 500; color: var(--c-text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pdm-device-code { font-size: 12px; color: var(--c-text-3); font-family: var(--font-num); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pdm-device-meta { font-size: var(--fs-xs); color: var(--c-text-3); }
.pdm-device:hover .pdm-device-name { color: var(--c-primary); }
.pdm-score-cell { display: grid; grid-template-columns: 34px 92px auto; align-items: center; gap: 5px; }
.pdm-score-cell b { font-family: var(--font-num); font-size: 16px; }
.pdm-spark { width: 92px; height: 26px; overflow: visible; }
.pdm-delta { font-family: var(--font-num); font-size: var(--fs-xs); white-space: nowrap; }
.pdm-window-text { color: var(--c-text-3); font-size: 12px; line-height: 16px; margin-top: 2px; font-family: var(--font-num); }
.pdm-lead { font-family: var(--font-num); font-size: var(--fs-body); font-weight: 500; }
.pdm-empty { text-align: center; color: var(--c-text-3); font-size: var(--fs-sm); padding: 22px 8px; }
.pdm-risk-table .pdm-empty { height: 72px; }

.pdm-anomaly { min-width: 0; }
.pdm-ts-loading { color: var(--c-text-3); font-size: var(--fs-sm); padding: 28px 0; text-align: center; }
.pdm-anomaly-kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.pdm-anomaly-kpi { background: var(--c-bg-fill); border-radius: var(--r-md); padding: 9px 10px; display: flex; flex-direction: column; gap: 2px; }
.pdm-anomaly-kpi span { font-size: var(--fs-xs); color: var(--c-text-3); }
.pdm-anomaly-kpi b { font-family: var(--font-num); font-size: 20px; color: var(--c-text-1); }
.pdm-anomaly-kpi b small { font-size: var(--fs-xs); font-weight: 400; color: var(--c-text-3); }
.pdm-density { width: 100%; height: 136px; margin-top: 6px; }
.pdm-series-head { display: flex; justify-content: space-between; align-items: center; border-top: 1px solid var(--c-line); padding-top: 9px; font-size: var(--fs-sm); font-weight: 500; color: var(--c-text-2); }
.pdm-series-clock { font-family: var(--font-num); font-size: 10px; font-weight: 400; color: var(--c-text-3); }
.pdm-series-list { display: flex; flex-direction: column; gap: 2px; margin-top: 4px; }
.pdm-series-row { border: 0; border-radius: var(--r-sm); background: none; padding: 6px 4px; display: flex; align-items: center; gap: 8px; text-align: left; cursor: pointer; font-family: var(--ff-body); }
.pdm-series-row:hover { background: var(--c-primary-050); }
.pdm-series-main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.pdm-series-main b { font-size: var(--fs-sm); color: var(--c-text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pdm-series-main small { font-size: 12px; color: var(--c-text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pdm-series-tags { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; justify-content: flex-end; }
.pdm-series-tags .tag { min-height: 20px; font-size: 10px; padding: 0 5px; }
.pdm-series-peak { font-size: 10px; color: var(--c-text-3); font-family: var(--font-num); }
.pdm-series-arrow { color: var(--c-text-3); font-size: 16px; }
.pdm-ts-empty { padding: 16px 4px; }
.pdm-ts-foot { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; border-top: 1px solid var(--c-line); margin-top: 6px; padding-top: 8px; color: var(--c-text-3); font-size: 10px; font-family: var(--font-num); }

.pdm-footnotes { padding: 14px 18px; }
.pdm-footnotes-title { font-size: var(--fs-sm); font-weight: 700; color: var(--c-text-2); margin-bottom: 8px; }
.pdm-defs { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px 22px; margin: 0; }
.pdm-defs div { min-width: 0; }
.pdm-defs dt { font-size: var(--fs-xs); color: var(--c-text-2); font-weight: 500; line-height: 20px; }
.pdm-defs dd { margin: 0; font-size: var(--fs-xs); color: var(--c-text-3); line-height: 18px; }
.pdm-disclaimer { margin-top: 10px; padding-top: 9px; border-top: 1px dashed var(--c-line); color: var(--c-text-3); font-size: var(--fs-xs); }

.pdm-fatal { padding: 24px; }
.tone-red { color: var(--c-danger) !important; }
.tone-orange { color: var(--c-warning) !important; }
.tone-yellow { color: #EB6100 !important; }
.tone-green { color: var(--c-success) !important; }

.pdm-drawer { width: 640px; }
.pdm-drawer-code { margin-top: 2px; font-family: var(--font-num); color: var(--c-text-3); font-size: var(--fs-xs); }
.pdm-drawer-hero { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 4px 0 16px; border-bottom: 1px solid var(--c-line); }
.pdm-drawer-name { font-size: var(--fs-lg); font-weight: 700; color: var(--c-text-1); }
.pdm-drawer-meta { margin-top: 3px; color: var(--c-text-3); font-size: var(--fs-sm); }
.pdm-drawer-score { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.pdm-drawer-score b { font-family: var(--font-num); font-size: 40px; line-height: 1; }
.pdm-drawer-score > span:not(.tag) { color: var(--c-text-3); font-size: var(--fs-xs); }
.pdm-drawer-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 14px 0 18px; }
.pdm-drawer-grid > div { background: var(--c-bg-fill); border-radius: var(--r-sm); padding: 8px 10px; display: flex; flex-direction: column; gap: 2px; }
.pdm-drawer-grid span { color: var(--c-text-3); font-size: var(--fs-xs); }
.pdm-drawer-grid b { color: var(--c-text-1); font-size: var(--fs-sm); font-weight: 500; overflow: hidden; text-overflow: ellipsis; }
.pdm-drawer-window { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: var(--fs-sm); color: var(--c-text-1); }
.pdm-drawer-note { margin-top: 6px; color: var(--c-text-3); font-size: var(--fs-xs); }
.pdm-history { display: flex; flex-direction: column; gap: 5px; }
.pdm-history-row { display: grid; grid-template-columns: 88px 1fr 38px; align-items: center; gap: 8px; font-size: var(--fs-xs); color: var(--c-text-3); font-family: var(--font-num); }
.pdm-history-track { height: 7px; background: var(--c-bg-fill); border-radius: 999px; overflow: hidden; }
.pdm-history-track i { display: block; height: 100%; border-radius: 999px; background: var(--c-primary); }
.pdm-history-track i.tone-red { background: var(--c-danger); }
.pdm-history-track i.tone-orange { background: var(--c-warning); }
.pdm-history-track i.tone-yellow { background: #EB6100; }
.pdm-history-track i.tone-green { background: var(--c-success); }
.pdm-history-row b { text-align: right; font-size: var(--fs-sm); }
.pdm-drawer-actions { display: flex; gap: 8px; flex-wrap: wrap; padding-top: 16px; border-top: 1px solid var(--c-line); }

@media (max-width: 1500px) {
  .pdm-kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  /* 1366 笔记本上两栏会把风险表压到横向滚动，直接上下堆叠 */
  .pdm-lower { grid-template-columns: 1fr; }
}
@media (max-width: 760px) {
  .pdm-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .pdm-filter-actions { margin-left: 0; }
  .pdm-refresh-note { margin-left: 0; }
  .pdm-defs { grid-template-columns: 1fr; }
  .pdm-drawer-grid { grid-template-columns: repeat(2, 1fr); }
  .pdm-anomaly-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .pdm-matrix { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .pdm-drawer-score { justify-content: flex-start; }
}
@media (max-width: 480px) {
  .pdm-kpi-grid, .pdm-matrix { grid-template-columns: 1fr; }
}
</style>
