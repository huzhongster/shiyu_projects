<template>
  <div class="df-trend">
    <div v-if="!embedded" class="search-bar df-trend-head">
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
        :class="{ 'is-on': !startLocal && !endLocal && days === p.days }"
        type="button"
        @click="setPreset(p.days)"
      >{{ t(p.label) }}</button>
      <span class="df-window" v-if="D">
        {{ t('窗口') }} {{ D.window.start }} ~ {{ D.window.stop }}{{ t('（{h} 小时）', { h: D.window.spanHours }) }}
      </span>
    </div>

    <div class="search-bar">
      <span class="tag tag-gray">{{ t('自定义区间') }}</span>
      <label class="df-field">{{ t('开始') }}
        <input class="df-input" type="datetime-local" v-model="startLocal" />
      </label>
      <label class="df-field">{{ t('结束') }}
        <input class="df-input" type="datetime-local" v-model="endLocal" />
      </label>
      <button class="btn btn-sm btn-primary" type="button" :disabled="loading" @click="applyRange">{{ loading ? t('检测中…') : t('应用区间并检测') }}</button>
      <button class="btn btn-sm" type="button" @click="resetRange">{{ t('回到最近') }}</button>
      <label class="df-check"><input type="checkbox" v-model="autoRefresh" /> {{ t('实时刷新（60s）') }}</label>
    </div>

    <div class="search-bar">
      <span class="tag tag-gray">{{ t('检测方法') }}</span>
      <template v-if="canDetect">
        <label v-for="m in METHOD_OPTIONS" :key="m.value" class="df-check">
          <input type="checkbox" v-model="methods" :value="m.value" /> {{ t(m.label) }}
        </label>
      </template>
      <span v-else class="df-window">{{ t('该测点不在六测点白名单内，仅展示曲线') }}</span>
      <span class="df-window" v-if="canDetect && point.param === 'bearing_index'">{{ t('bearing_index 语义待确认：仅野值/漂移/卡滞规则生效') }}</span>
      <span class="df-window" v-if="detectErr" style="color:var(--warn)">{{ t('检测失败：') }}{{ detectErr }}</span>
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

      <div class="grid df-kpis mb14" v-if="A">
        <div class="kpi-card" v-for="k in detectKpis" :key="'d'+k.label" :class="k.cls">
          <div class="kpi-label">{{ k.label }}</div>
          <div class="kpi-value" style="font-size:var(--fs-lg)">{{ k.value }}<span class="unit" v-if="k.unit">{{ k.unit }}</span></div>
          <div class="kpi-foot">{{ k.foot }}</div>
        </div>
      </div>

      <div class="panel mb14 df-seg-panel" v-if="A && segmentRows.length">
        <div class="panel-title">
          {{ t('异常段与越限段（本次检测）') }}
          <span class="tag tag-gray" style="margin-left:8px">{{ t('共 {n} 段', { n: segmentRows.length }) }}</span>
        </div>
        <div class="df-seg-group" v-if="limitSegments.length">
          <div
            class="df-seg-group-title is-limit is-toggle"
            role="button"
            tabindex="0"
            :aria-expanded="segOpen('limit')"
            :title="segOpen('limit') ? t('点击收起') : t('点击展开')"
            @click="toggleSegGroup('limit')"
            @keydown.enter.prevent="toggleSegGroup('limit')"
            @keydown.space.prevent="toggleSegGroup('limit')"
          >
            <span class="df-group-caret" :class="{ 'is-open': segOpen('limit') }">▸</span>
            <span>{{ t('越限段') }}</span>
            <span class="tag tag-red">{{ t('{n} 段', { n: limitSegments.length }) }}</span>
            <span class="df-seg-group-hint">{{ segOpen('limit') ? t('点击收起') : t('点击展开') }} · {{ t('连续越限达到 dwell 门槛，红色区域已在图上高亮') }}</span>
          </div>
          <transition name="df-fold">
          <div v-if="segOpen('limit')" class="df-seg-list">
            <div v-for="s in limitSegments" :key="s.key" class="df-seg-card is-limit">
              <div class="df-seg-head">
                <span class="tag tag-red">{{ s.typeLabel }}</span>
                <span class="tag" :class="s.tagCls">{{ s.level }}</span>
                <span class="df-seg-time">{{ s.start }} ~ {{ s.end }}</span>
                <span class="df-seg-dur">{{ t('持续 {m} 分钟', { m: s.duration }) }}</span>
              </div>
              <div class="df-seg-meta">
                <span>{{ t('峰值') }} <b>{{ s.peak }}</b></span>
                <span>{{ t('均值') }} {{ s.mean }}</span>
                <span>{{ t('规则') }} <button class="df-rule-link" type="button" @click.stop="openRule(s.rule, s)">{{ s.rule }}</button></span>
              </div>
              <div class="df-seg-detail">{{ s.detail }}</div>
            </div>
          </div>
          </transition>
        </div>
        <div class="df-seg-group" v-if="anomalySegments.length">
          <div
            class="df-seg-group-title is-anomaly is-toggle"
            role="button"
            tabindex="0"
            :aria-expanded="segOpen('anomaly')"
            :title="segOpen('anomaly') ? t('点击收起') : t('点击展开')"
            @click="toggleSegGroup('anomaly')"
            @keydown.enter.prevent="toggleSegGroup('anomaly')"
            @keydown.space.prevent="toggleSegGroup('anomaly')"
          >
            <span class="df-group-caret" :class="{ 'is-open': segOpen('anomaly') }">▸</span>
            <span>{{ t('异常段') }}</span>
            <span class="tag tag-yellow">{{ t('{n} 段', { n: anomalySegments.length }) }}</span>
            <span class="df-seg-group-hint">{{ segOpen('anomaly') ? t('点击收起') : t('点击展开') }} · {{ t('抖动/异常抖动/漂移/卡滞/缺测/台阶按段列出') }}</span>
          </div>
          <transition name="df-fold">
          <div v-if="segOpen('anomaly')" class="df-seg-list">
            <div v-for="s in anomalySegments" :key="s.key" class="df-seg-card" :class="s.cls">
              <div class="df-seg-head">
                <span class="tag" :class="['is-abnormal', 'is-shift'].includes(s.cls) ? 'tag-red' : (s.cls === 'is-jitter' ? 'tag-yellow' : 'tag-blue')">{{ s.typeLabel }}</span>
                <span class="tag" :class="s.tagCls">{{ s.level }}</span>
                <span class="df-seg-time">{{ s.start }} ~ {{ s.end }}</span>
                <span class="df-seg-dur">{{ t('持续 {m} 分钟', { m: s.duration }) }}</span>
              </div>
              <div class="df-seg-meta">
                <span>{{ t('峰值') }} <b>{{ s.peak }}</b></span>
                <span>{{ t('均值') }} {{ s.mean }}</span>
                <span>{{ t('规则') }} <button class="df-rule-link" type="button" @click.stop="openRule(s.rule, s)">{{ s.rule }}</button></span>
              </div>
              <div class="df-seg-detail">{{ s.detail }}</div>
            </div>
          </div>
          </transition>
        </div>
      </div>

      <div class="panel mb14">
        <div class="panel-title">
          {{ t('实测曲线') }}{{ D && D.profile === 'decimated' ? t('（{b} 均值降采样）', { b: bucketText }) : '' }}
        </div>
        <div ref="chartEl" class="chart chart-lg"></div>
        <div class="df-note" v-if="D && D.count === 0">
          {{ t('该区间没有读数；数据窗口为 {a} ~ {b}，请选择窗口内的区间', {
            a: (D.dataWindow && D.dataWindow.firstAt) || '—',
            b: (D.dataWindow && D.dataWindow.lastAt) || '—' }) }}
        </div>
        <div class="df-note" v-if="loading">{{ t('数据加载中…') }}</div>
      </div>

      <div class="panel mb14" v-if="A && pointRows.length">
        <div
          class="panel-title df-panel-toggle"
          role="button"
          tabindex="0"
          :aria-expanded="pointPanelOpen"
          :title="pointPanelOpen ? t('点击收起') : t('点击展开')"
          @click="pointPanelOpen = !pointPanelOpen"
          @keydown.enter.prevent="pointPanelOpen = !pointPanelOpen"
          @keydown.space.prevent="pointPanelOpen = !pointPanelOpen"
        >
          <span class="df-group-caret" :class="{ 'is-open': pointPanelOpen }">▸</span>
          <span>{{ t('异常点（即时检测，不写告警池）') }}</span>
          <span class="tag tag-gray">{{ t('共 {n} 个', { n: pointTotal }) }}</span>
          <span class="df-seg-group-hint">{{ pointPanelOpen ? t('点击收起') : t('点击展开') }} · {{ t('仅展示最近 50 条') }}</span>
        </div>
        <transition name="df-fold">
          <div v-if="pointPanelOpen">
            <table class="tbl">
              <thead><tr><th>{{ t('时间') }}</th><th>{{ t('类型') }}</th><th>{{ t('等级') }}</th><th>{{ t('规则') }}</th><th>{{ t('值/峰值') }}</th><th>{{ t('说明') }}</th></tr></thead>
              <tbody>
                <tr v-for="(r, i) in pointRows" :key="'e' + i" :class="r.rowCls">
                  <td>{{ r.time }}</td><td>{{ r.type }}</td>
                  <td><span class="tag" :class="r.tagCls">{{ r.level }}</span></td>
                  <td><button class="df-rule-link" type="button" @click="openRule(r.rule, r)">{{ r.rule }}</button></td>
                  <td style="font-family:var(--font-num)">{{ r.value }}</td><td>{{ r.detail }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </transition>
      </div>

      <div class="panel mb14" v-if="alarms.length">
        <div class="panel-title">{{ t('已入库的周期巡检告警（ts_limit / ts_anomaly）') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('告警') }}</th><th>{{ t('等级') }}</th><th>{{ t('状态') }}</th><th>{{ t('次数') }}</th><th>{{ t('最近触发') }}</th></tr></thead>
          <tbody>
            <tr v-for="a in alarms" :key="a.alarmId || a.id">
              <td>{{ a.title }}</td><td>{{ a.level }}</td><td>{{ a.status }}</td>
              <td>{{ a.occurCount }}</td><td>{{ a.lastSeen || a.time }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="panel" v-if="caveats.length">
        <div class="panel-title">{{ t('口径与限制（后端 notes 原样透出）') }}</div>
        <div class="df-caveat" v-for="(n, i) in caveats" :key="'c' + i">{{ plain(n) }}</div>
      </div>
    </template>

    <teleport to="body">
      <div v-if="ruleOpen" class="modal-mask" @click.self="closeRule">
        <div class="modal df-rule-modal" role="dialog" aria-modal="true" aria-labelledby="df-rule-title">
          <div class="modal-head">
            <h3 id="df-rule-title">
              {{ t('规则详情') }} · <span class="df-rule-code">{{ ruleCode }}</span>
            </h3>
            <button class="modal-close" type="button" :aria-label="t('关闭')" @click="closeRule">✕</button>
          </div>
          <div class="modal-body">
            <div v-if="ruleLoading" class="df-note">{{ t('规则加载中…') }}</div>
            <div v-else-if="ruleErr" class="df-note" style="color:var(--danger)">{{ ruleErr }}</div>
            <template v-else-if="rule">
              <div class="detail-section">
                <h4><span class="sec-icon">▣</span>{{ rule.name }} · {{ ruleCode }}</h4>
                <p class="df-rule-desc">{{ rule.algorithm }}</p>
                <div class="df-rule-meta">
                  <span>{{ t('规则来源') }}：{{ (ruleCatalog && ruleCatalog.source) || 'conf/ts_anomaly_rules.json' }}</span>
                  <span>{{ t('规则性质') }}：{{ (ruleCatalog && ruleCatalog.nature) || t('建议') }}</span>
                  <span v-if="ruleCatalog && ruleCatalog.version">{{ t('版本') }}：{{ ruleCatalog.version }}</span>
                </div>
              </div>

              <div class="detail-section" v-if="ruleContextRows.length">
                <h4><span class="sec-icon">◎</span>{{ t('本次命中证据') }}</h4>
                <table class="tbl df-rule-table">
                  <tbody>
                    <tr v-for="r in ruleContextRows" :key="r.label">
                      <th>{{ r.label }}</th><td>{{ r.value }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div class="detail-section" v-if="ruleParamRows.length">
                <h4><span class="sec-icon">⚙</span>{{ t('当前测点生效阈值') }}</h4>
                <table class="tbl df-rule-table">
                  <tbody>
                    <tr v-for="p in ruleParamRows" :key="p.key">
                      <th class="mono">{{ p.key }}</th><td class="mono">{{ p.value }}</td>
                    </tr>
                  </tbody>
                </table>
                <div class="df-note" v-if="A">
                  {{ t('当前测点') }}：{{ A.param }}（{{ A.label }}，{{ A.metric }}） · {{ t('阈值来自') }} conf/ts_anomaly_rules.json
                </div>
                <div class="df-note">{{ t('规则性质为【建议】，未标定前不得直接作为停机判据。') }}</div>
              </div>
            </template>
            <div v-else class="df-note">{{ t('暂未加载到该规则') }}</div>
          </div>
        </div>
      </div>
    </teleport>
  </div>
</template>

<script setup>
/**
 * 数据底座第 3 层：单点位曲线 + 窗口统计。
 *
 * ## 三个必须遵守的后端契约
 *
 * 1. **时间窗锚点是"数据末端"，不是"今天"**。演示库（TDengine）的数据末端以实际查询结果为准
 *    （`dataEnd` / `dataWindow`），而演示发生在之后。所以预设按钮只传 `days`，让后端从数据末端往前推；
 *    前端**绝不用 `Date.now()` 算起止**，否则页面打开就是一片空白。
 * 2. **超额不静默截断**。`profile=raw` 且点数超过 `max_points` 时后端返回 400，
 *    这里捕获那个 400 自动换 `profile=decimated` 重试，并用"已自动降采样"标签
 *    告知用户看到的不是原始点；KPI 仍取后端全量统计（`stats.n` 是窗口内总数）。
 * 3. **统计值全部来自后端**。`n/mean/sd/min/max/cv/nok` 一个都不在前端重算 ——
 *    前端抽样后自己算标准差，会因为"降采样后只剩 200 点"而算出完全不同的 σ。
 */
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import { getInspectAlarms, getTsAnomalies, getTsAnomalyRules, getTsSamples } from '@/api';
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
  /** 数据源逻辑名：equip（TDengine 宽表设备测点） */
  source: { type: String, required: true },
  /** 当前点位行（来自 /ts/points 的 points[]） */
  point: { type: Object, required: true },
  /** 同组点位列，用于上一个/下一个 */
  siblings: { type: Array, default: () => [] },
  /** 内嵌在设备诊断折叠卡片内时隐藏顶部返回/上一个/下一个栏 */
  embedded: { type: Boolean, default: false },
});
const emit = defineEmits(['back', 'select']);

/** 单次请求点数上限（后端 `max_points` 的默认值，也在这里显式声明） */
const MAX_POINTS = 2000;

const days = ref(7);
const D = ref(null);
const A = ref(null);
const err = ref('');
const detectErr = ref('');
const alarms = ref([]);
const loading = ref(false);
const ruleOpen = ref(false);
const ruleCode = ref('');
const ruleContext = ref(null);
const ruleCatalog = ref(null);
const ruleLoading = ref(false);
const ruleErr = ref('');
// 异常段/越限段列表默认折叠，点击分组标题展开
const openSegGroups = ref(new Set());
const pointPanelOpen = ref(false);
const autoThinned = ref(false);
const startLocal = ref('');
const endLocal = ref('');
const autoRefresh = ref(false);
let refreshTimer = null;

const METHOD_OPTIONS = [
  { value: 'limit', label: '越限' },
  { value: 'jitter', label: '抖动' },
  { value: 'ajit', label: '异常抖动' },
  { value: 'outlier', label: '野值' },
  { value: 'drift', label: '漂移' },
  { value: 'stuck', label: '卡滞' },
];
/** 后端六测点白名单：其它列（如 bearing_index）只能看曲线，不能做异常检测 */
const DETECTABLE_PARAMS = new Set([
  'temp_c', 'current_a', 'speed_rpm', 'vib_mm_s', 'unbalance_um', 'bearing_temp_c',
  // bearing_index 语义待确认，但后端 BRG_INDEX 规则支持野值/漂移/卡滞；
  // 越限/抖动/异常抖动在规则里是 disabled，勾选也不会产生结果。
  'bearing_index',
]);
const canDetect = computed(() => DETECTABLE_PARAMS.has(props.point.param));
const methods = ref(['limit', 'jitter', 'ajit', 'outlier', 'drift', 'stuck']);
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

const verdictText = computed(() => {
  const v = (A.value && A.value.summary && A.value.summary.verdict) || '';
  return { normal: t('正常'), warning: t('关注'), abnormal: t('异常'), insufficient: t('数据不足') }[v] || t('—');
});
const verdictCls = computed(() => {
  const v = (A.value && A.value.summary && A.value.summary.verdict) || '';
  return v === 'abnormal' ? 'kpi-danger' : (v === 'warning' ? 'kpi-warn' : (v === 'normal' ? 'kpi-ok' : ''));
});
const DETECTOR_BY_RULE = {
  'TS-LIMIT-HIGH': 'limit', 'TS-LIMIT-LOW': 'limit',
  'TS-JITTER': 'jitter', 'TS-JITTER-ABN': 'ajit',
  'TS-OUTLIER': 'outlier', 'TS-DRIFT': 'drift',
  'TS-STUCK': 'stuck', 'TS-MISSING': 'missing', 'TS-SHIFT': 'outlier',
};
const rule = computed(() => {
  const cat = ruleCatalog.value;
  return ((cat && cat.rules) || []).find((r) => r.code === ruleCode.value) || null;
});
const ruleDetector = computed(() => {
  const key = (rule.value && rule.value.detector) || DETECTOR_BY_RULE[ruleCode.value];
  const live = key && A.value && A.value.detectors && A.value.detectors[key];
  if (live) return live;
  const metric = A.value && A.value.metric;
  return (rule.value && metric && rule.value.metrics && rule.value.metrics[metric]) || null;
});
const ruleParamRows = computed(() => {
  const det = ruleDetector.value;
  if (!det || typeof det !== 'object') return [];
  return Object.entries(det).map(([key, value]) => ({
    key,
    value: typeof value === 'object' ? JSON.stringify(value) : String(value),
  }));
});
const ruleContextRows = computed(() => {
  const c = ruleContext.value;
  if (!c) return [];
  const rows = [];
  if (c.typeLabel) rows.push({ label: t('类型'), value: c.typeLabel });
  if (c.start && c.end) rows.push({ label: t('时间'), value: `${c.start} ~ ${c.end}` });
  else if (c.time) rows.push({ label: t('时间'), value: c.time });
  if (c.duration != null) rows.push({ label: t('持续'), value: t('{m} 分钟', { m: c.duration }) });
  if (c.peak != null) rows.push({ label: t('峰值/值'), value: c.peak });
  if (c.mean != null) rows.push({ label: t('均值'), value: c.mean });
  if (c.level) rows.push({ label: t('等级'), value: c.level });
  if (c.detail) rows.push({ label: t('说明'), value: c.detail });
  return rows;
});

async function ensureRuleCatalog() {
  if (ruleCatalog.value || ruleLoading.value) return;
  ruleLoading.value = true;
  ruleErr.value = '';
  try {
    ruleCatalog.value = await getTsAnomalyRules();
  } catch (e) {
    ruleErr.value = describeError(e);
  } finally {
    ruleLoading.value = false;
  }
}

function openRule(code, context = null) {
  if (!code) return;
  ruleCode.value = code;
  ruleContext.value = context || null;
  ruleOpen.value = true;
  ensureRuleCatalog();
}

function closeRule() {
  ruleOpen.value = false;
}

const segOpen = (key) => openSegGroups.value.has(key);
function toggleSegGroup(key) {
  const next = new Set(openSegGroups.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  openSegGroups.value = next;
}

function onRuleKey(e) {
  if (e.key === 'Escape' && ruleOpen.value) closeRule();
}

const detectKpis = computed(() => {
  const a = A.value;
  if (!a) return [];
  const s = a.summary || {};
  const c = s.counts || {};
  const counts = [
    { label: t('越限点'), value: count(c.limitPoints), unit: t('个'), foot: t('静态阈值/相对基线') },
    { label: t('越限段'), value: count(c.limitSegments), unit: t('段'), foot: t('连续越限（≥ dwell）') },
    { label: t('野值点'), value: count(c.outliers), unit: t('个'), foot: t('稳健 Z / Hampel 投票') },
    { label: t('抖动段'), value: count(c.jitterSegments), unit: t('段'), foot: t('JI / 滚动 σ') },
    { label: t('异常抖动段'), value: count(c.abnormalJitterSegments), unit: t('段'), foot: t('AJI + 幅度 + 持续') },
    { label: t('漂移/卡滞/缺测'), value: `${num(c.driftSegments, 0)}/${num(c.stuckSegments, 0)}/${num(c.missingSegments, 0)}`, unit: t('段'), foot: t('斜率 / 极差 / 间隔') },
  ];
  return [
    { label: t('检测结论'), value: verdictText.value, foot: t('样本 {n} · 基线 {b}', { n: count(s.n), b: (a.baseline && a.baseline.n) || 0 }), cls: verdictCls.value },
    ...counts.map((x) => ({ ...x, cls: '' })),
  ];
});

function segTypeLabel(type) {
  return {
    limit_high: t('越上限'), limit_low: t('越下限'), outlier: t('野值'),
    jitter: t('抖动段'), abnormal_jitter: t('异常抖动段'), drift: t('漂移段'),
    stuck: t('卡滞段'), missing: t('缺测段'), shift: t('台阶突变'),
  }[type] || type;
}
function segTypeClass(type) {
  if (type === 'limit_high' || type === 'limit_low') return 'is-limit';
  if (type === 'abnormal_jitter') return 'is-abnormal';
  if (type === 'jitter') return 'is-jitter';
  if (type === 'drift') return 'is-drift';
  if (type === 'stuck' || type === 'missing') return 'is-stuck';
  return 'is-shift';
}
function levelClass(level) {
  return level === '红灯' ? 'tag-red' : (level === '判异' ? 'tag-yellow' : 'tag-gray');
}

/** 异常段逐条展开：越限段/抖动段/异常抖动段/漂移段/卡滞段/缺测段/台阶。 */
const segmentRows = computed(() => {
  const a = A.value;
  if (!a) return [];
  const unit = a.unit || '';
  const val = (v) => (v == null ? '—' : `${num(v, 3)}${unit ? ' ' + unit : ''}`);
  return (a.segments || []).map((s, i) => ({
    key: `${s.type}-${s.startMs}-${i}`,
    type: s.type,
    typeLabel: segTypeLabel(s.type),
    cls: segTypeClass(s.type),
    level: s.level || '预警',
    tagCls: levelClass(s.level || '预警'),
    start: s.start || toLocalText(s.startMs) || '—',
    end: s.end || toLocalText(s.endMs) || '—',
    duration: s.minutes == null ? '—' : num(s.minutes, 1),
    peak: val(s.peak),
    mean: val(s.mean),
    rule: s.ruleCode || '',
    detail: s.detail || '',
  })).sort((x, y) => String(x.start).localeCompare(String(y.start)));
});
const limitSegments = computed(() => segmentRows.value.filter((s) => s.cls === 'is-limit'));
const anomalySegments = computed(() => segmentRows.value.filter((s) => s.cls !== 'is-limit'));

/** 异常点（越限点/野值点）单独列；异常段由上方卡片展示，避免被 50 条截断。 */
const pointRows = computed(() => {
  const a = A.value;
  if (!a) return [];
  const rows = [];
  for (const p of a.points || []) {
    rows.push({
      time: p.time || toLocalText(p.tsMs),
      type: segTypeLabel(p.type),
      level: p.level || '预警',
      tagCls: levelClass(p.level || '预警'),
      rowCls: String(p.type || '').startsWith('limit') ? 'df-row-limit' : 'df-row-outlier',
      rule: p.ruleCode || '',
      value: num(p.value, 3) + (a.unit ? ' ' + a.unit : ''),
      detail: p.type === 'outlier' ? t('robustZ {z}', { z: num(p.robustZ, 2) }) : t('阈值 {t}', { t: num(p.threshold, 3) }),
    });
  }
  return rows.sort((x, y) => String(y.time).localeCompare(String(x.time))).slice(0, 50);
});

const pointTotal = computed(() => ((A.value && A.value.points) || []).length);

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
  const det = A.value || {};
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
  // 检测阈值线（绝对阈值才画；相对阈值在 segment 详情里给）
  const lim = (det.detectors && det.detectors.limit) || {};
  if (lim.mode === 'absolute') {
    if (lim.high != null) marks.push({ yAxis: lim.high, lineStyle: { color: '#EB6100', type: 'dashed', width: 1 }, label: { formatter: t('检测上限') + ' ' + num(lim.high, 3), color: '#EB6100', position: 'insideEndTop' } });
    if (lim.low != null) marks.push({ yAxis: lim.low, lineStyle: { color: '#EB6100', type: 'dashed', width: 1 }, label: { formatter: t('检测下限') + ' ' + num(lim.low, 3), color: '#EB6100', position: 'insideEndBottom' } });
  }

  const areaStyle = {
    limit_high: { color: 'rgba(204,0,12,0.22)', border: '#CC000C' },
    limit_low: { color: 'rgba(204,0,12,0.22)', border: '#CC000C' },
    jitter: { color: 'rgba(235,97,0,0.20)', border: '#EB6100' },
    abnormal_jitter: { color: 'rgba(204,0,12,0.26)', border: '#CC000C' },
    drift: { color: 'rgba(82,119,158,0.18)', border: '#52779E' },
    stuck: { color: 'rgba(153,153,153,0.20)', border: '#666666' },
    missing: { color: 'rgba(153,153,153,0.14)', border: '#999999' },
    shift: { color: 'rgba(204,0,12,0.16)', border: '#CC000C' },
  };
  const segs = det.segments || [];
  const showAreaLabel = segs.length <= 8;
  const areas = [];
  for (const seg of segs) {
    if (seg.startMs == null || seg.endMs == null) continue;
    const meta = areaStyle[seg.type] || { color: 'rgba(153,153,153,0.12)', border: '#999999' };
    const first = {
      xAxis: seg.startMs,
      itemStyle: { color: meta.color, borderColor: meta.border, borderWidth: 1 },
    };
    if (showAreaLabel) {
      first.label = {
        show: true,
        // 低越限放底部、其余放顶部，相邻的 low/high 段标签不会叠在一起
        position: (seg.type === 'limit_low' || seg.type === 'missing' || seg.type === 'stuck') ? 'insideBottom' : 'insideTop',
        formatter: `${segTypeLabel(seg.type)}\n${num(seg.peak, 2)}${d.unit ? d.unit : ''}`,
        color: '#FFFFFF',
        backgroundColor: meta.border,
        padding: [2, 5],
        borderRadius: 2,
        fontSize: 10,
      };
    }
    areas.push([first, { xAxis: seg.endMs }]);
  }

  const limitPts = (det.points || []).filter((p) => String(p.type || '').startsWith('limit'))
    .map((p) => [p.tsMs, p.value]);
  const outlierPts = (det.points || []).filter((p) => p.type === 'outlier')
    .map((p) => [p.tsMs, p.value]);

  const series = [
    {
      name: (d.label || props.point.label) + (d.unit ? '（' + d.unit + '）' : ''),
      type: 'line',
      showSymbol: rows.length <= 200,
      symbolSize: 4,
      data,
      lineStyle: { color: '#52779E', width: 1.4 },
      itemStyle: { color: withStatus ? undefined : '#52779E' },
      markLine: marks.length ? { symbol: 'none', silent: true, data: marks } : undefined,
      markArea: areas.length ? { silent: true, data: areas } : undefined,
    },
  ];
  if (limitPts.length) {
    series.push({ name: t('越限点'), type: 'scatter', data: limitPts, symbolSize: 9,
      itemStyle: { color: '#CC000C', borderColor: '#FFFFFF', borderWidth: 1 }, z: 5 });
  }
  if (outlierPts.length) {
    series.push({ name: t('野值点'), type: 'scatter', data: outlierPts, symbolSize: 8,
      itemStyle: { color: '#EB6100' }, z: 5 });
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
        if (p.seriesType === 'scatter') {
          const v = p.value || [];
          return `${toLocalText(v[0])}<br/>${p.seriesName} ${num(v[1], 4)} ${d.unit || ''}`;
        }
        const raw = rows[p.dataIndex] || {};
        return `${toLocalText(raw.tsMs)}<br/>${num(raw.value, 4)} ${d.unit || ''}` +
          (raw.status ? `<br/>${t('判定 ')}${raw.status}` : '');
      },
    },
    legend: { textStyle: CHART_TEXT, top: 0 },
    grid: { left: 58, right: 28, top: 38, bottom: 62 },
    dataZoom: [
      { type: 'inside' },
      { type: 'slider', height: 18, bottom: 14, borderColor: 'rgba(82,119,158,0.35)', textStyle: { color: '#666666' } },
    ],
    xAxis: baseAxis({ type: 'time' }),
    yAxis: baseAxis({ type: 'value', scale: true, name: d.unit || '' }),
    series,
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

function rangeParams() {
  if (startLocal.value || endLocal.value) {
    return {
      start: startLocal.value ? startLocal.value.replace('T', ' ') : undefined,
      end: endLocal.value ? endLocal.value.replace('T', ' ') : undefined,
    };
  }
  return { days: days.value };
}

function setPreset(d) {
  days.value = d;
  startLocal.value = '';
  endLocal.value = '';
  load('auto');
}

function applyRange() {
  if (!startLocal.value && !endLocal.value) {
    detectErr.value = t('请先选择开始或结束时间');
    return;
  }
  // 用户显式“应用区间并检测”= 强制实时，不使用历史快照
  load('live');
}

function resetRange() {
  startLocal.value = '';
  endLocal.value = '';
  load('auto');
}

async function load(mode = 'auto') {
  const my = ++seq;
  loading.value = true;
  err.value = '';
  detectErr.value = '';
  const range = rangeParams();
  const base = {
    source: props.source,
    entity: props.point.entity,
    param: props.point.param || undefined,
    ...range,
    max_points: MAX_POINTS,
  };
  // 只在“按天数”模式下用已知密度预判降采样；自定义区间交给后端返回的 400/hint
  if (!startLocal.value && !endLocal.value && density.value && density.value * days.value > MAX_POINTS) {
    base.profile = 'decimated';
  }
  const detBase = {
    source: props.source,
    entity: props.point.entity,
    param: props.point.param,
    ...range,
    run_state: 1,
    methods: methods.value.join(','),
    mode,
  };
  const detPromise = canDetect.value
    ? getTsAnomalies(detBase)
    : Promise.resolve(null);
  const fetchSamples = async (params) => {
    try {
      return await getTsSamples(params);
    } catch (e) {
      if (e && e.code === 40001 && /超过单次上限/.test(e.message || '') && params.profile !== 'decimated') {
        return await getTsSamples({ ...params, profile: 'decimated' });
      }
      throw e;
    }
  };
  try {
    const [sampleRes, detRes, limitRes, anomalyRes] = await Promise.allSettled([
      fetchSamples(base),
      detPromise,
      getInspectAlarms({ kind: 'ts_limit', subject: props.point.key, page_size: 10 }),
      getInspectAlarms({ kind: 'ts_anomaly', subject: props.point.key, page_size: 10 }),
    ]);
    if (my !== seq) return;
    if (sampleRes.status === 'rejected') throw sampleRes.reason;
    const payload = sampleRes.value;
    autoThinned.value = payload.profile === 'decimated';
    const spanH = payload.window && payload.window.spanHours;
    if (spanH > 0 && payload.totalCount > 0) rowsPerDay.value = payload.totalCount / (spanH / 24);
    D.value = payload;
    A.value = detRes.status === 'fulfilled' ? detRes.value : null;
    if (detRes.status === 'rejected') detectErr.value = describeError(detRes.reason);
    // 检测窗口被后端裁到实际数据范围（用户选的范围大于可用窗口）时，
    // 曲线也要跟着裁，否则 241 个异常点会被压进 4 个月 x 轴的一小段里看不见。
    const aw = A.value && A.value.window;
    const reqSpan = payload.window ? (payload.window.stopMs || 0) - (payload.window.startMs || 0) : 0;
    const detSpan = aw ? (aw.stopMs || 0) - (aw.startMs || 0) : 0;
    // 只在检测窗口明显窄于请求窗口时重拉曲线（请求范围大于实际可用窗口）。
    // 默认窗口首尾可能差 1 分钟，不能因此多打一次请求、把首屏拖慢。
    const muchNarrower = reqSpan > 0 && detSpan > 0 && detSpan < reqSpan * 0.9;
    if (aw && aw.startMs != null && aw.stopMs != null && payload.window && muchNarrower) {
      try {
        const clamped = await fetchSamples({
          ...base,
          start: aw.start,
          end: aw.stop,
          days: undefined,
        });
        if (my !== seq) return;
        D.value = clamped;
        autoThinned.value = clamped.profile === 'decimated';
        const spanH2 = clamped.window && clamped.window.spanHours;
        if (spanH2 > 0 && clamped.totalCount > 0) rowsPerDay.value = clamped.totalCount / (spanH2 / 24);
      } catch {
        // 裁剪窗口拉取失败就保留原图，检测 KPI 仍以 A 为准
      }
    }
    const alarmsOut = [];
    for (const r of [limitRes, anomalyRes]) {
      if (r.status !== 'fulfilled') continue;
      // /inspect/alarms 的 data 是数组（分页元信息挂在 meta/pagination），不是 {items}
      alarmsOut.push(...(Array.isArray(r.value) ? r.value : ((r.value && r.value.items) || [])));
    }
    alarms.value = alarmsOut.slice(0, 20);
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
  A.value = null;
  alarms.value = [];
  openSegGroups.value = new Set();
  pointPanelOpen.value = false;
  rowsPerDay.value = 0; // 换了点位，密度作废
  load('auto');
});
watch(autoRefresh, (on) => {
  if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = null; }
  if (on) refreshTimer = setInterval(() => load('auto'), 60000);
});
onBeforeUnmount(() => {
  if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = null; }
  window.removeEventListener('keydown', onRuleKey);
});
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

onMounted(() => {
  window.addEventListener('keydown', onRuleKey);
  load('auto');
});
useChartCleanup(chart);
</script>
