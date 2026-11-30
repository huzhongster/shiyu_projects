<template>
  <div class="ov">
    <!-- ── 工具条：时间窗 + 数据时刻 + 刷新 ─────────────────────── -->
    <div class="ov__bar">
      <div class="ov__tabs" role="tablist">
        <button
          v-for="opt in windows"
          :key="opt.days"
          class="ov__tab"
          :class="{ 'is-on': days === opt.days }"
          role="tab"
          :aria-selected="days === opt.days"
          @click="setDays(opt.days)"
        >{{ opt.label }}</button>
      </div>
      <div class="ov__bar-r">
        <span class="ov__stamp mono">{{ t('数据时刻：') }}{{ stamp }}</span>
        <button class="btn btn-sm" :disabled="loading" @click="reload(true)">
          {{ t('刷新') }}
        </button>
      </div>
    </div>

    <!-- 产线实时入口条：自己拉 /api/v1/live/snapshot（只取 kpis），后端挂了
         就整条不渲染 —— 总览页不该因为它而白屏。 -->
    <LiveStrip />

    <!-- 数据陈旧提示：库里的最新一条早于窗口结束时间时必须说出来，
         否则用户会以为「今天真的没生产」。 -->
    <div v-if="staleHint" class="ov__hint">{{ staleHint }}</div>

    <HxErrorState v-if="err" :error="err" :title="t('看板加载失败')" retryable @retry="reload(true)" />

    <!-- ── 四张 KPI：每一项都能解释自己（单位 / 口径 / 是否可比） ── -->
    <div class="grid grid-4">
      <HxKpi
        v-for="k in kpis"
        :key="k.key"
        class="panel"
        :label="labelOf(k.key)"
        :value="valueOf(k)"
        :unit="valueOf(k) === null ? '' : unitOf(k.key)"
        :tip="k.note"
        :tone="k.tone || ''"
        :loading="loading"
      >
        <template #foot>
          <span v-if="k.comparable === false" class="ov__muted">{{ t('无历史可比') }}</span>
          <span v-else-if="deltaText(k)" class="ov__delta" :class="deltaTone(k) ? 'is-' + deltaTone(k) : ''">
            {{ deltaArrow(k) }} {{ deltaText(k) }}
            <i class="ov__muted">{{ t('较上期') }}</i>
          </span>
          <span v-else class="ov__muted">—</span>
        </template>
      </HxKpi>
    </div>

    <!-- ── 趋势 ──────────────────────────────────────────────── -->
    <div class="panel ov__panel">
      <div class="panel-title">{{ t('每日下线与一次通过率') }}</div>
      <div class="ov__sub">{{ t('柱=下线量（左轴），线=测试一次通过率（右轴）') }}</div>
      <!-- 用 v-if 而不是 v-show：图表首帧若挂在 display:none 的容器里，
           ECharts 会以 0×0 初始化并刷一串 warning。数据到了再挂，尺寸就是对的。 -->
      <HxChart v-if="trendHasData" :option="trendOption" :height="240" :loading="loading" />
      <HxErrorState v-if="secError('trend')" :error="secError('trend')" size="compact" retryable @retry="reload(true)" />
      <HxEmpty
        v-else-if="!loading && !trendHasData"
        icon="box"
        :text="t('这个窗口内没有下线记录')"
        :desc="t('换一个时间窗，或等 MES 有新数据后再看。')"
      />
    </div>

    <!-- ── OEE 三段 / 在制 / 平台能力 ────────────────────────── -->
    <div class="grid grid-3">
      <div class="panel ov__panel">
        <div class="panel-title">{{ t('OEE 三段') }}</div>
        <div class="ov__sub">{{ t('只看算得出的部分，不合成一个总分') }}</div>
        <div v-for="seg in oeeSegments" :key="seg.key" class="ov__seg">
          <div class="ov__seg-top">
            <span class="ov__seg-label">
              {{ seg.label }}
              <span v-if="seg.proxy" class="tag tag-yellow">{{ t('代理') }}</span>
            </span>
            <b class="ov__seg-val" :class="{ 'is-na': seg.value == null }">
              {{ seg.value == null ? t('不可得') : seg.value + '%' }}
            </b>
          </div>
          <div class="ov__seg-note">{{ seg.note }}</div>
        </div>
        <div class="ov__note"><b>{{ t('合成 OEE') }}</b> · {{ compositeReason }}</div>
      </div>

      <div class="panel ov__panel">
        <div class="panel-title">{{ t('在制与卡站') }}</div>
        <div class="ov__sub">{{ t('未下线的电池包，按首次开工至今分档') }}</div>
        <table class="tbl ov__tbl">
          <thead>
            <tr>
              <th>{{ t('停留时长') }}</th>
              <th class="ov__num">{{ t('件数') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in wip" :key="b.bucket" :class="{ 'row-warn': b.bucket === 'over24h' && b.packs > 0 }">
              <td>{{ bucketLabel(b.bucket) }}</td>
              <td class="ov__num mono">{{ b.packs }}</td>
            </tr>
          </tbody>
        </table>
        <div class="ov__note">{{ t('合计 {n} 个包尚未下线', { n: wipTotal }) }}</div>
      </div>

      <div class="panel ov__panel">
        <div class="panel-title">{{ t('平台能力') }}</div>
        <div class="ov__sub">{{ t('来自真实表清单、工具注册表与技能扫描') }}</div>
        <div class="ov__caps">
          <div v-for="c in caps" :key="c.label" class="ov__cap">
            <b class="mono">{{ c.value == null ? '—' : c.value }}</b>
            <span>{{ c.label }}</span>
          </div>
        </div>
        <table class="tbl ov__tbl">
          <tbody>
            <tr>
              <td>{{ t('数据库') }}</td>
              <td class="mono">
                {{ dbLabel }}
                <span class="tag" :class="dbOk ? 'tag-green' : 'tag-red'">
                  {{ dbOk ? t('只读连接正常') : t('未连接') }}
                </span>
              </td>
            </tr>
            <tr>
              <td>{{ t('模型') }}</td>
              <td class="mono">{{ modelLabel }}</td>
            </tr>
            <tr>
              <td>{{ t('运行时长') }}</td>
              <td class="mono">{{ uptime }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ── 工站排行：不良 / 节拍 ─────────────────────────────── -->
    <div class="grid grid-2">
      <div class="panel ov__panel">
        <div class="panel-title">{{ t('工站不良 TOP8') }}</div>
        <!-- 没有数据时 min_sample 是 null/0，写出来就是「少于 0 次」，所以和图表一起判断 -->
        <div v-if="ngHasData" class="ov__sub">{{ t('按不良记录数排序；测试数少于 {n} 次的工站不进榜', { n: minSample }) }}</div>
        <HxChart v-if="ngHasData" :option="ngOption" :height="260" :loading="loading" />
        <HxErrorState v-if="secError('stations_ng')" :error="secError('stations_ng')" size="compact" retryable @retry="reload(true)" />
        <HxEmpty v-else-if="!loading && !ngHasData" icon="search" :text="t('这个窗口内没有测试记录')" />
      </div>

      <div class="panel ov__panel">
        <div class="panel-title">{{ t('工站节拍 TOP8') }}</div>
        <div class="ov__sub">{{ t('按平均单步耗时排序（秒）') }}</div>
        <HxChart v-if="cycleHasData" :option="cycleOption" :height="260" :loading="loading" />
        <HxErrorState v-if="secError('stations_cycle')" :error="secError('stations_cycle')" size="compact" retryable @retry="reload(true)" />
        <HxEmpty v-else-if="!loading && !cycleHasData" icon="search" :text="t('这个窗口内没有工序记录')" />
      </div>
    </div>

    <!-- ── 工站空档（代理指标，必须明示） ─────────────────────── -->
    <div class="panel ov__panel">
      <div class="panel-title">
        {{ t('工站空档 TOP8') }}
        <span class="tag tag-yellow">{{ t('代理指标') }}</span>
      </div>
      <div class="ov__sub">{{ t('没有报警表可用，用相邻两次开工间隔 5–240 分钟的部分近似停机') }}</div>
      <HxErrorState v-if="secError('stations_gap')" :error="secError('stations_gap')" size="compact" retryable @retry="reload(true)" />
      <HxEmpty v-else-if="!loading && !gapRows.length" icon="search" :text="t('这个窗口内没有可用于计算空档的工序记录')" />
      <table v-else class="tbl">
        <thead>
          <tr>
            <th>{{ t('工站') }}</th>
            <th class="ov__num">{{ t('空档次数') }}</th>
            <th class="ov__num">{{ t('累计空档') }}</th>
            <th class="ov__num">{{ t('平均空档') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in gapRows" :key="r.Station">
            <td class="mono">{{ r.Station }}</td>
            <td class="ov__num mono">{{ r.Gaps }}</td>
            <td class="ov__num mono">{{ minutes(r.GapMinutes) }}</td>
            <td class="ov__num mono">{{ minutes(r.AvgGapMinutes) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 降级段：单段失败不影响整页，但必须让用户看见 -->
    <div v-if="degraded.length" class="ov__hint">
      <div v-for="d in degraded" :key="d.section" class="ov__degraded">
        <b>{{ d.section }}</b> · {{ d.message }}<span v-if="d.hint">（{{ d.hint }}）</span>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 平台总览：把「我有 92 张表」换成一屏**制造事实**。
 *
 * 三条硬规则，改这个页面之前先读：
 *
 * 1. **`null` 不是 0**。后端算不出来时给 `null`（窗口内没有下线、首末跨度
 *    不足 1 分钟…），这里一律显示 `—` / 「不可得」。用 `|| 0` 兜底会把
 *    「没有数据」变成「良率 0%」，第二天就有人去停线排查。
 * 2. **`comparable === false` 时不显示环比**。上一个窗口早于全部历史数据时
 *    环比是假数（曾出现 +2824%），此时显示「无历史可比」。
 * 3. **代理指标必须挂「代理」标签**。时间开动率、工站空档都是近似值，不能让
 *    用户当成实测停机时长去考核车间。
 */
import { computed, onMounted, ref } from 'vue';
import HxKpi from '@/components/ui/HxKpi.vue';
import HxChart from '@/components/ui/HxChart.vue';
import HxEmpty from '@/components/ui/HxEmpty.vue';
import HxErrorState from '@/components/ui/HxErrorState.vue';
import LiveStrip from '@/components/live/LiveStrip.vue';
import { getDashboardOverview, DEFAULT_DAYS } from '@/api/dashboard';
import { getHealth } from '@/api/system';
import {
  buildRankOption,
  buildTrendOption,
  bucketLabel,
  deltaArrow,
  deltaText,
  deltaTone,
  wipBuckets,
} from '@/utils/dashboardCharts';
import { useLocale } from '@/i18n';

const { t } = useLocale();

const WINDOWS = [
  { days: 1, key: '今日' },
  { days: 7, key: '近 7 天' },
  { days: 30, key: '近 30 天' },
];

/** 必须是 computed：setup 里求值一次的话，切到英文后标签会停在中文。 */
const windows = computed(() => WINDOWS.map((w) => ({ days: w.days, label: t(w.key) })));

const days = ref(DEFAULT_DAYS);
const loading = ref(true);
const err = ref(null);
const data = ref({});
const health = ref(null);

/* ── 取数 ──────────────────────────────────────────────────── */

async function load(bust = false) {
  loading.value = true;
  err.value = null;
  try {
    data.value = (await getDashboardOverview({ days: days.value, bust })) || {};
  } catch (e) {
    err.value = e;
    data.value = {};
  } finally {
    loading.value = false;
  }
}

function setDays(next) {
  if (next === days.value) return;
  days.value = next;
  load(false);
}

/** 刷新要绕过 60s 服务端缓存，否则点两下看到的还是同一份数据。 */
const reload = (bust = false) => load(bust === true);

onMounted(async () => {
  load(false);
  try {
    health.value = await getHealth(0);
  } catch {
    health.value = null; // 健康信息是锦上添花，失败不影响看板
  }
});

/* ── 头部 ──────────────────────────────────────────────────── */

const stamp = computed(() => {
  const s = data.value.generated_at;
  return s ? String(s).replace('T', ' ').slice(0, 19) : '—';
});

const trendRows = computed(
  () => (data.value.sections && data.value.sections.trend && data.value.sections.trend.rows) || []
);

/**
 * 「数据截至」提示。生产库是持续写入的，但本环境接的是镜像库，最新一条可能
 * 早于窗口结束好几天；不说清楚，用户会以为今天真的零产出。
 */
const staleHint = computed(() => {
  const span = data.value.data_span || {};
  const win = data.value.window || {};
  if (!span.last || !win.end) return '';
  if (String(span.last).slice(0, 10) >= String(win.end).slice(0, 10)) return '';
  return t('库内最新数据为 {last}，窗口内只有 {n} 天有产出记录', {
    last: String(span.last).slice(0, 16),
    n: trendRows.value.length,
  });
});

const degraded = computed(() => data.value.degraded || []);

/* ── KPI ───────────────────────────────────────────────────── */

const kpis = computed(() => data.value.kpis || []);

/** 标签/单位用字面量包一层 `t()`，中英双语检查脚本才扫得到。 */
function labelOf(key) {
  const map = {
    output: t('下线量'),
    uph: t('实动 UPH'),
    yield: t('良率'),
    rework: t('返修率'),
  };
  return map[key] || key;
}

function unitOf(key) {
  const map = { output: t('包'), uph: t('包/时'), yield: '%', rework: '%' };
  return map[key] || '';
}

const valueOf = (k) => (k.value === null || k.value === undefined ? null : k.value);

/* ── OEE / 在制 / 平台能力 ─────────────────────────────────── */

const oeeSegments = computed(() => {
  const oee = data.value.oee || {};
  const q = oee.quality || {};
  const tm = oee.time || {};
  const pf = oee.performance || {};
  return [
    {
      key: 'quality',
      label: t('质量开动率'),
      value: q.value ?? null,
      proxy: !!q.proxy,
      note: t('六张测试表的通过率，与「良率」同口径'),
    },
    {
      key: 'time',
      label: t('时间开动率'),
      value: tm.value ?? null,
      proxy: tm.proxy !== false,
      note:
        tm.status === 'ok'
          ? t('班内 {used}/{total} 个 15 分钟槽有产出', {
              used: tm.slots_used,
              total: tm.slots_total,
            })
          : t(tm.reason || '缺少工序时间记录'),
    },
    {
      key: 'performance',
      label: t('性能开动率'),
      value: pf.value ?? null,
      proxy: false,
      /* reason 是后端给的整句中文；走 t() 后命中词典就翻，没命中就原样显示 */
      note: t(pf.reason || '缺少标准节拍，无法计算'),
    },
  ];
});

const compositeReason = computed(() =>
  t(
    (data.value.oee && data.value.oee.composite && data.value.oee.composite.reason) ||
      '三段口径不齐'
  )
);

const wip = computed(() =>
  wipBuckets(data.value.sections && data.value.sections.wip && data.value.sections.wip.rows)
);
const wipTotal = computed(() => wip.value.reduce((sum, b) => sum + b.packs, 0));

const caps = computed(() => {
  const p = data.value.platform || {};
  return [
    { label: t('真实业务表'), value: p.tables },
    { label: t('确定性工具'), value: p.tools },
    { label: t('子代理'), value: p.subagents },
    { label: t('技能'), value: p.skills },
  ];
});

const dbOk = computed(() => !!(health.value && health.value.db && health.value.db.configured));
const dbLabel = computed(() => {
  const db = (health.value && health.value.db) || {};
  return db.database ? `${db.database} @ ${db.server}` : '—';
});
const modelLabel = computed(() => {
  const llm = (health.value && health.value.llm) || {};
  if (!llm.model) return '—';
  return llm.configured ? llm.model : `${llm.model} · ${t('未配置')}`;
});
const uptime = computed(() => {
  const s = Number(health.value && health.value.uptime_s) || 0;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
});

/* ── 图表 / 排行 ───────────────────────────────────────────── */

const trendOption = computed(() => buildTrendOption(trendRows.value));
const trendHasData = computed(() => !!trendOption.value);

const ngSection = computed(() => (data.value.sections && data.value.sections.stations_ng) || {});
const ngRows = computed(() => ngSection.value.rows || []);
const ngOption = computed(() => buildRankOption(ngRows.value, { valueKey: 'Ng', unit: t(' 件') }));
const ngHasData = computed(() => !!ngOption.value);
const minSample = computed(() => ngSection.value.min_sample || 0);

const cycleRows = computed(
  () => (data.value.sections && data.value.sections.stations_cycle && data.value.sections.stations_cycle.rows) || []
);
const cycleOption = computed(() =>
  buildRankOption(cycleRows.value, { valueKey: 'AvgCycleSeconds', unit: 's' })
);
const cycleHasData = computed(() => !!cycleOption.value);

const gapRows = computed(
  () => (data.value.sections && data.value.sections.stations_gap && data.value.sections.stations_gap.rows) || []
);

/** 单段失败：把降级记录转成 HxErrorState 认的形状，失败段自己带重试。 */
function secError(name) {
  return degraded.value.find((d) => d.section === name) || null;
}

/** 分钟数：超过 60 分钟给小时，避免「877 分钟」这种要心算的写法。 */
function minutes(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  return n >= 120 ? `${(n / 60).toFixed(1)} h` : `${Math.round(n)} min`;
}
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ov {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
}

/* ── 工具条 ─────────────────────────────────────────────── */
.ov__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.ov__tabs {
  display: inline-flex;
  padding: 2px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-sm);
  background: var(--c-bg-fill);
}

.ov__tab {
  padding: 4px 10px;
  border: 0;
  border-radius: var(--r-sm);
  background: transparent;
  font-family: var(--ff-body);
  font-size: var(--fs-sm);
  color: var(--c-text-2);
  cursor: pointer;

  &.is-on {
    background: var(--c-bg);
    color: var(--c-primary);
    box-shadow: 0 1px 2px rgb(0 0 0 / 8%);
  }
}

.ov__bar-r {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.ov__stamp {
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

/* ── 提示条 ─────────────────────────────────────────────── */
.ov__hint {
  padding: 8px 12px;
  border: 1px solid var(--c-warning);
  border-radius: var(--r-md);
  background: var(--c-warning-bg);
  font-size: var(--fs-sm);
  line-height: 20px;
  color: var(--c-warning);
}

.ov__degraded + .ov__degraded {
  margin-top: 4px;
}

/* ── KPI 卡脚注 ─────────────────────────────────────────── */
.ov__muted {
  color: var(--c-text-3);
  font-style: normal;
}

.ov__delta {
  font-weight: 500;

  &.is-good {
    color: var(--c-success);
  }

  &.is-bad {
    color: var(--c-danger);
  }
}

/* ── 面板骨架 ───────────────────────────────────────────── */
.ov__panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.ov__sub {
  margin-top: -4px;
  font-size: var(--fs-sm);
  line-height: 18px;
  color: var(--c-text-3);
}

.ov__note {
  font-size: var(--fs-sm);
  line-height: 18px;
  color: var(--c-text-3);
}

.ov__tbl {
  min-width: 0;

  td,
  th {
    height: 36px;
  }
}

.ov__num {
  text-align: right;
  white-space: nowrap;
}

/* ── OEE 三段 ───────────────────────────────────────────── */
.ov__seg + .ov__seg {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--c-line);
}

.ov__seg-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.ov__seg-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-body);
  color: var(--c-text-1);
}

.ov__seg-val {
  font-family: var(--font-num);
  font-size: var(--fs-lg);
  color: var(--c-text-1);

  &.is-na {
    font-size: var(--fs-body);
    font-weight: 500;
    color: var(--c-text-3);
  }
}

.ov__seg-note {
  margin-top: 2px;
  font-size: var(--fs-sm);
  line-height: 18px;
  color: var(--c-text-3);
}

/* ── 平台能力 ───────────────────────────────────────────── */
.ov__caps {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 8px;
}

.ov__cap {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: var(--r-sm);
  background: var(--c-primary-050);

  b {
    font-size: var(--fs-lg);
    line-height: 22px;
    color: var(--c-text-1);
  }

  span {
    font-size: var(--fs-xs);
    color: var(--c-text-3);
  }
}

@include down($bp-lg) {
  .ov__caps {
    grid-template-columns: repeat(2, 1fr);
  }
}

@include down($bp-sm) {
  .ov__bar {
    align-items: flex-start;
  }
}
</style>
