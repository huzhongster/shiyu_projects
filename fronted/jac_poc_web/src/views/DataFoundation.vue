<template>
  <div class="df-page">
    <!-- 源清单加载失败：整个页面只剩这一个面板，避免半截页面误导 -->
    <div v-if="srcErr" class="panel">
      <div class="panel-title">{{ t('数据底座加载失败') }}</div>
      <div style="color: var(--text-dim)">{{ srcErr }}</div>
      <button class="btn btn-sm" style="margin-top: 12px" type="button" @click="loadSources">{{ t('重试') }}</button>
    </div>

    <template v-else>
      <!-- 时序库整体不可用：这是唯一能降级的接口，显示"未连接 + 重试"而不是白屏 -->
      <div v-if="src && !src.available" class="panel mb14 df-down">
        <div class="panel-title">{{ t('时序库未连接') }}</div>
        <div style="color: var(--text-dim)">
          {{ t('后端在 {database} 库里读不到任何时间序列，点位网格与曲线暂时无法展示。检查 TDengine 是否启动（JAC_TDENGINE_URL / JAC_TDENGINE_DATABASE）。', { database: src.database }) }}
        </div>
        <div class="df-caveat" v-for="(s, i) in downReasons" :key="'r' + i">{{ s }}</div>
        <button class="btn btn-sm" style="margin-top: 12px" type="button" @click="loadSources">{{ t('重连') }}</button>
      </div>

      <!-- 第 1 层：数据源（TDengine 超级表） -->
      <div class="grid grid-3 mb14">
        <button
          v-for="s in sourceList"
          :key="s.source"
          type="button"
          class="panel df-source-card"
          :class="{ 'is-active': s.source === source, 'is-off': s.available === false }"
          @click="pickSource(s.source)"
        >
          <div class="df-source-top">
            <span class="df-source-icon" :style="{ color: styleOf(s.source).color }">{{ styleOf(s.source).icon }}</span>
            <span class="df-source-title">{{ t(s.label) }}</span>
            <span class="tag" :class="s.available === false ? 'tag-red' : 'tag-green'">
              {{ s.available === false ? t('不可用') : t('已连接') }}</span>
          </div>
          <div class="df-source-desc">{{ t(sourceDesc(s.source)) }}</div>
          <div class="df-source-facts">
            <span><b>{{ count(s.pointCount) }}</b> {{ t('条序列') }}</span>
            <span><b>{{ count(s.rowCount) }}</b> {{ t('条读数') }}</span>
            <span>{{ t('跨') }} <b>{{ s.spanDays == null ? '—' : s.spanDays }}</b> {{ t('天') }}</span>
            <span>{{ t('平均间隔') }} <b>{{ intervalText(s.intervalMs) }}</b></span>
          </div>
          <div class="df-source-foot">
            {{ s.measurement }} · {{ t('分组键') }} {{ (s.keys || []).join(' + ') }} · {{ s.lastAt || '—' }} {{ t('最新') }}
          </div>
        </button>
      </div>

      <!-- 合计口径条 -->
      <div class="df-totals" v-if="src">
        <span class="tag tag-blue">{{ t('时序合计 {n} 条序列', { n: count(src.totals.pointCount) }) }}</span>
        <span class="tag tag-blue">{{ t('{n} 条读数', { n: count(src.totals.rowCount) }) }}</span>
        <span class="tag tag-gray">{{ t('时间跨度 {n} 天', { n: src.totals.spanDays == null ? '—' : src.totals.spanDays }) }}</span>
        <span class="tag tag-gray">{{ toLocalText(src.totals.firstTsMs) }} ~ {{ toLocalText(src.totals.lastTsMs) }}</span>
        <span class="df-totals-spacer"></span>
          <button class="btn btn-sm btn-primary" type="button" @click="loadSources(true)" :disabled="srcLoading">
          {{ srcLoading ? t('刷新中…') : t('刷新规模') }}
        </button>
      </div>

      <!-- 第 3 层：曲线详情（选中点位后替换掉网格） -->
      <PointTrend
        v-if="mode === 'trend' && curPoint"
        :source="source"
        :point="curPoint"
        :siblings="siblings"
        @back="backToGrid"
        @select="openPoint"
      />

      <!-- 设备时序诊断（从健康页「查看时序诊断」进入：同设备点位折叠卡片） -->
      <DeviceDiagnosis
        v-else-if="mode === 'device' && curDevice"
        :source="source"
        :device="curDevice"
        @back="backToGrid"
      />

      <div v-else-if="mode === 'device'" class="panel">
        <div class="panel-title">{{ t('设备时序诊断') }}</div>
        <div class="df-note" v-if="!pts">{{ t('点位清单加载中…') }}</div>
        <template v-else>
          <div class="df-note">{{ t('未找到该设备的测点清单：') }}{{ curEntity }}</div>
          <button class="btn btn-sm" style="margin-top: 12px" type="button" @click="backToGrid">{{ t('← 返回网格') }}</button>
        </template>
      </div>

      <!-- 第 2 层：点位网格 -->
      <template v-else>
        <div v-if="ptsErr" class="panel">
          <div class="panel-title">{{ t('点位网格加载失败') }}</div>
          <div style="color: var(--text-dim)">{{ ptsErr }}</div>
          <button class="btn btn-sm" style="margin-top: 12px" type="button" @click="loadPoints">{{ t('重试') }}</button>
        </div>
        <div v-else-if="!pts" class="panel" style="color: var(--text-dim)">{{ t('点位清单加载中…') }}</div>
        <div v-else class="panel">
          <div class="panel-title">
            {{ pts.label }}{{ t('点位清单 —— 共 {a} 条序列，可统计 {b}，可算能力 {c}', { a: count(pts.totals.pointCount), b: count(pts.totals.analyzable), c: count(pts.totals.capable) }) }}
          </div>
          <PointGrid :data="pts" :active-key="curKey" @select="openPoint" />
        </div>
      </template>
    </template>
  </div>
</template>

<script setup>
/**
 * 数据底座（时序点位）—— 三层下钻：数据源 → 点位网格 → 单点曲线。
 *
 * 与「多源数据接入 / 数据治理」页签的分工：
 *   `DataHub.vue` 回答"治理得怎么样"（校验通过率、接入规模、服务清单）；
 *   本页回答"到底有哪些点位、每个点位长什么样"，数据直接来自 TDengine 现查。
 *
 * ## 状态全部放在页面本地，不用路由段
 *
 * 路由只保留 `/maintenance/foundation` 一段，选中态写进 `route.query`
 * （`?source=tool&key=PT-011|P-TMT`）。为什么不用 `/maintenance/foundation/tool/xxx`
 * 这种路径段：点位 key 里带 `|` 和中文，做成路径段要反复编码/解码，
 * 而 query 由 vue-router 自动处理；同时刷新页面能回到同一条曲线（可分享链接）。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { getTsPoints, getTsSources } from '@/api';
import PointGrid from './datafoundation/PointGrid.vue';
import PointTrend from './datafoundation/PointTrend.vue';
import DeviceDiagnosis from './datafoundation/DeviceDiagnosis.vue';
import { count, intervalText, toLocalText, SOURCE_STYLE, sourceDesc } from './datafoundation/shared';
import { useLocale } from '@/i18n';

const { t } = useLocale();

const route = useRoute();
const router = useRouter();

const src = ref(null);
const srcErr = ref('');
const srcLoading = ref(false);

const pts = ref(null);
const ptsErr = ref('');
const ptsLoading = ref(false);

const source = ref('equip');
const curKey = ref('');
const curEntity = ref('');
const mode = ref('grid');
let seq = 0;

const sourceList = computed(() => (src.value && src.value.sources) || []);
const styleOf = (k) => SOURCE_STYLE[k] || { icon: '◈', color: '#666666', desc: '' };
const downReasons = computed(() =>
  sourceList.value.filter((s) => s.available === false && s.reason).map((s) => t(s.label) + '：' + s.reason)
);

/** 当前点位行 */
const curPoint = computed(() => {
  if (!pts.value || !curKey.value) return null;
  for (const g of pts.value.groups || []) {
    const hit = (g.points || []).find((p) => p.key === curKey.value);
    if (hit) return hit;
  }
  return null;
});

/** 同组点位列（上一个/下一个只在同一分组内走，避免跨工序/跨区域跳跃） */
const siblings = computed(() => {
  if (!pts.value || !curPoint.value) return [];
  const g = (pts.value.groups || []).find((x) => x.group === curPoint.value.group);
  return (g && g.points) || [];
});

/** 当前设备（设备时序诊断模式） */
const curDevice = computed(() => {
  if (!pts.value || !curEntity.value) return null;
  for (const g of pts.value.groups || []) {
    const hit = (g.devices || []).find((d) => d.entity === curEntity.value);
    if (hit) {
      return {
        ...hit,
        group: g.group,
        groupLabel: g.label || g.group,
        points: hit.points || [],
      };
    }
  }
  return null;
});

async function loadSources(refresh) {
  srcLoading.value = true;
  srcErr.value = '';
  try {
    src.value = await getTsSources(refresh ? { refresh: 1 } : undefined);
  } catch (e) {
    srcErr.value = (e && e.message) || String(e);
  } finally {
    srcLoading.value = false;
  }
}

async function loadPoints() {
  const my = ++seq;
  ptsLoading.value = true;
  ptsErr.value = '';
  pts.value = null;
  try {
    const data = await getTsPoints({ source: source.value });
    if (my !== seq) return;
    pts.value = data;
  } catch (e) {
    if (my !== seq) return;
    const msg = (e && e.message) || String(e);
    ptsErr.value = (e && e.hint) ? `${msg}（${e.hint}）` : msg;
  } finally {
    if (my === seq) ptsLoading.value = false;
  }
}

function syncQuery() {
  const q = { ...route.query, source: source.value };
  if (mode.value === 'trend' && curKey.value) q.key = curKey.value;
  else delete q.key;
  if (mode.value === 'device' && curEntity.value) q.entity = curEntity.value;
  else delete q.entity;
  // 用 replace 而不是 push：在网格/曲线之间来回点不该堆满浏览器历史
  router.replace({ path: '/maintenance/foundation', query: q });
}

function pickSource(k) {
  if (k === source.value && pts.value) return;
  source.value = k;
  mode.value = 'grid';
  curKey.value = '';
  curEntity.value = '';
  syncQuery();
  loadPoints();
}

function openPoint(p) {
  curKey.value = p.key;
  curEntity.value = '';
  mode.value = 'trend';
  syncQuery();
}

function backToGrid() {
  mode.value = 'grid';
  curKey.value = '';
  curEntity.value = '';
  syncQuery();
}

/** 首次进入：优先用 query 里的源，其次设备诊断 / 单点曲线 */
function applyQuery() {
  const qs = String(route.query.source || '');
  if (qs && SOURCE_STYLE[qs]) source.value = qs;
  const qe = String(route.query.entity || '');
  const qk = String(route.query.key || '');
  if (qe) {
    curEntity.value = qe;
    curKey.value = '';
    mode.value = 'device';
  } else if (qk) {
    curKey.value = qk;
    curEntity.value = '';
    mode.value = 'trend';
  }
}

onMounted(async () => {
  applyQuery();
  await loadSources();
  // 时序库不可用时不必再拉点位（会 503），直接停在这里显示"未连接"
  if (src.value && src.value.available) await loadPoints();
});

// 手工改地址栏（或从别处跳回来）时同步源
watch(() => route.query.source, (v) => {
  const k = String(v || '');
  if (k && SOURCE_STYLE[k] && k !== source.value) pickSource(k);
});

// 同步点位 / 设备：让地址栏变化与页面点击等价（刷新/分享/后退才有意义）
watch(() => [route.query.key, route.query.entity], ([kv, ev]) => {
  const k = String(kv || '');
  const e = String(ev || '');
  if (e) {
    if (mode.value === 'device' && curEntity.value === e) return;
    curEntity.value = e;
    curKey.value = '';
    mode.value = 'device';
    return;
  }
  if (k) {
    if (mode.value === 'trend' && curKey.value === k) return;
    curEntity.value = '';
    curKey.value = k;
    mode.value = 'trend';
    return;
  }
  if (mode.value !== 'grid') {
    curKey.value = '';
    curEntity.value = '';
    mode.value = 'grid';
  }
});
</script>
