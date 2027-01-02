<template>
  <div>
    <div class="panel mb14">
      <div class="panel-title panel-title--bar">
        <span>{{ t('拧紧实时曲线（扭矩 / 角度 / 旋入角）') }}</span>
        <span v-if="data && data.dataSource" class="tag" :class="data.dataSource === 'snapshot' ? 'tag-blue' : 'tag-gray'" style="min-height:26px">
          {{ data.dataSource === 'snapshot' ? t('本地快照') : t('实时源库') }} · {{ data.dataAsOf || '—' }}
        </span>
        <span v-if="data" class="tag tag-gray" style="min-height:26px">
          {{ t('窗口内 {n} 条结果：OK {ok} / NOK {nok} / 其他 {other}', {
            n: data.counts ? data.counts.nTotal : 0,
            ok: data.counts ? data.counts.nOk : 0,
            nok: data.counts ? data.counts.nNok : 0,
            other: data.counts ? data.counts.nOther : 0,
          }) }}
        </span>
      </div>

      <div class="search-bar">
        <input v-model.trim="toolKeyword" class="search-input" style="width:170px" :placeholder="t('搜索 IP / Job / SN')" :aria-label="t('搜索 IP / Job / SN')" />
        <select v-model="serial" class="search-input" style="width:360px" :aria-label="t('选择拧紧枪')" @change="reload">
          <option v-for="x in visibleTools" :key="x.serial" :value="x.serial"
                  :title="[x.ip || 'IP 未绑定', x.unitName, x.secondaryLabel || ('SN ' + x.serial), x.latestJobNo ? ('Job ' + x.latestJobNo) : ''].filter(Boolean).join(' · ')">
            {{ x.primaryLabel || x.serial }}{{ x.secondaryLabel ? ' · ' + x.secondaryLabel : '' }}（{{ x.n }} 条）
          </option>
        </select>
        <select v-model="metric" class="search-input" style="width:180px" :aria-label="t('选择指标')" @change="reload">
          <option value="all">{{ t('三个指标联动') }}</option>
          <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.label }}（{{ m.unit }}）</option>
        </select>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="reload">{{ t('刷新') }}</button>
      </div>

      <div v-if="currentTool" class="ti-identity" :title="t('SN 保留为副标识；历史上报按结果行展示当时 IP/控制器/Job')">
        <span class="tag tag-blue">{{ t('当前枪') }} {{ currentTool.primaryLabel || currentTool.serial }}</span>
        <span class="tag tag-gray">{{ currentTool.secondaryLabel || ('SN ' + currentTool.serial) }}</span>
        <span v-if="currentTool.ip" class="tag tag-gray">IP {{ currentTool.ip }}</span>
        <span v-else class="tag tag-gray">{{ t('IP 未绑定（使用 SN）') }}</span>
        <span v-if="currentTool.unitName" class="tag tag-gray">{{ currentTool.unitName }}</span>
        <span v-if="currentTool.latestJobNo" class="tag tag-gray">{{ t('最新 Job') }} {{ currentTool.latestJobNo }}</span>
      </div>

      <TightRangeBar
        ref="barRef"
        :data-window="dataWindow"
        :buckets="buckets"
        :loading="busy"
        :range-text="rangeText"
        :max-rows="maxRawRows"
        @change="onRange"
      />
    </div>

    <TruncationBanner :truncation="truncation" @pick="onTruncationPick" />

    <div v-if="error" class="panel mb14">
      <div class="panel-title">{{ t('拧紧实时曲线加载失败') }}</div>
      <div style="color:var(--text-dim)">{{ error }}</div>
      <button class="btn btn-sm" style="margin-top:12px" type="button" @click="reload">{{ t('重新加载') }}</button>
    </div>

    <div v-else class="panel mb14">
      <div ref="chartEl" class="chart" :style="{ height: chartHeight }"></div>
    </div>

    <div class="panel mb14" style="border-bottom:none">
      <div class="panel-title">{{ t('统计与过程能力（随所选区间实时计算）') }}</div>
      <div v-if="!blocks.length" style="color:var(--text-dim);font-size:var(--fs-body)">
        {{ busy ? t('加载中…') : t('该区间没有可统计的样本') }}
      </div>
      <div v-for="b in blocks" :key="b.key" style="margin-bottom:14px">
        <MetricPanel :block="b" :meta="metricMeta[b.key] || {}" />
      </div>
      <div v-if="notes.length" class="desc-box" style="margin-top:8px">
        <div v-for="(n, i) in notes" :key="i">· {{ n }}</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-title panel-title--bar">
        <span>{{ t('窗口内最近 {n} 条结果', { n: recent.length }) }}</span>
        <span class="tag tag-gray" style="min-height:26px">{{ t('按时间倒序') }}</span>
      </div>
      <table class="tbl">
        <thead>
          <tr>
            <th>{{ t('时间') }}</th>
            <th>Job / IP</th>
            <th>{{ t('数值') }}</th>
            <th>{{ t('聚合样本') }}</th>
            <th>{{ t('桶内最小') }}</th>
            <th>{{ t('桶内最大') }}</th>
            <th>{{ t('NOK') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(p, i) in recent" :key="`${p.ts}-${i}`" :class="{ 'row-alarm': (p.nNok || 0) > 0 }">
            <td style="font-family:var(--font-num)">{{ p.ts }}</td>
            <td style="font-size:var(--fs-sm)"><span class="mono">{{ p.jobNo || '—' }}</span><div style="color:var(--text-dim)">{{ p.ip || '' }}</div></td>
            <td style="font-family:var(--font-num)">{{ fmt(p.value) }}</td>
            <td style="font-family:var(--font-num)">{{ p.n == null ? '—' : p.n }}</td>
            <td style="font-family:var(--font-num)">{{ fmt(p.min) }}</td>
            <td style="font-family:var(--font-num)">{{ fmt(p.max) }}</td>
            <td>
              <span v-if="(p.nNok || 0) > 0" class="tag tag-red">{{ p.nNok }}</span>
              <span v-else class="tag tag-green">0</span>
            </td>
          </tr>
          <tr v-if="!recent.length">
            <td colspan="7" style="color:var(--text-dim)">{{ busy ? t('加载中…') : t('该区间没有拧紧结果') }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
/**
 * 拧紧实时曲线页：一把枪 / 一个区间，看扭矩、角度、旋入角随时间的走势。
 *
 * ## 为什么默认带"三个指标联动"
 *
 * 用户在界面上真正想回答的问题是"这条曲线为什么抖"，而扭矩的异常几乎总伴随
 * 角度或旋入角的同步变化（贴合不良 → 旋入角变大；螺纹滑牙 → 扭矩上不去而角度
 * 暴涨）。一次请求 `metric=all` 拿回三组数据，比让用户来回切三次强。
 *
 * 三个指标量级差两个数量级，所以用三格联动图（见 `utils/tighteningChart.js`
 * 的 `multiTrendOption`），共用一根 time 轴缩放。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { getTighteningSeries } from '@/api';
import { mountChart, useChartCleanup } from '@/utils/chart';
import { multiTrendOption, trendOption, fmtValue } from '@/utils/tighteningChart';
import { useLocale } from '@/i18n';
import { useTighteningFilters } from '@/composables/useTighteningFilters';
import TightRangeBar from '@/components/tightening/TightRangeBar.vue';
import TruncationBanner from '@/components/tightening/TruncationBanner.vue';
import MetricPanel from '@/components/tightening/MetricPanel.vue';

const { t, lang } = useLocale();

const {
  error, busy, serial, metric, query, rangeText,
  tools, visibleTools, toolKeyword, metrics, buckets, dataWindow, metricMeta, maxRawRows, loadFilters, setRange,
} = useTighteningFilters({ defaultMetric: 'all' });

const currentTool = computed(() => tools.value.find((x) => x.serial === serial.value) || null);
const barRef = ref(null);
const data = ref(null);
const chartEl = ref(null);
let chart = null;
let seq = 0;

/** 后端「取数被上限截断」信息；未截断时为 null（黄条自行不渲染） */
const truncation = computed(() => (data.value && data.value.truncation) || null);

const blocks = computed(() => {
  const m = (data.value && data.value.metrics) || {};
  return Object.keys(m).map((k) => m[k]);
});

const notes = computed(() => (data.value && data.value.notes) || []);

const chartHeight = computed(() => (metric.value === 'all' ? '620px' : '440px'));

/** 明细表优先用当前选中指标；"全部"时退回扭矩（扭矩才是主判据） */
const recent = computed(() => {
  const m = (data.value && data.value.metrics) || {};
  const b = m[metric.value] || m.torque || { points: [] };
  return (b.points || []).slice(-20).reverse();
});

const fmt = (v) => {
  const d = Number((metricMeta.value[metric.value] || {}).decimals ?? 2);
  return fmtValue(v, d);
};

function render() {
  if (!chartEl.value) return;
  const emptyText = t('该区间没有拧紧结果，试试放大时间范围或改用「全部状态」');
  const m = (data.value && data.value.metrics) || {};
  const opt = metric.value === 'all'
    ? multiTrendOption({ blocks: Object.values(m), emptyText })
    : trendOption({
      points: (m[metric.value] || {}).points || [],
      limits: (m[metric.value] || {}).limits,
      hardCap: (m[metric.value] || {}).hardCap,
      unit: (m[metric.value] || {}).unit || '',
      decimals: Number((m[metric.value] || {}).decimals ?? 2),
      name: (m[metric.value] || {}).label || '',
      emptyText,
    });
  if (!chart) chart = mountChart(chartEl.value, opt);
  else chart.setOption(opt, true);
}

async function reload() {
  if (!serial.value) return;
  const my = ++seq;
  busy.value = true;
  error.value = '';
  try {
    const r = await getTighteningSeries({ serial: serial.value, metric: metric.value, ...query.value });
    if (my !== seq) return; // 快速切枪/切区间时丢弃过期响应
    data.value = r;
    setRange(r && r.range);
    await nextTick();
    render();
  } catch (e) {
    if (my !== seq) return;
    data.value = null;
    error.value = (e && e.message) || String(e);
    await nextTick();
    render();
  } finally {
    if (my === seq) busy.value = false;
  }
}

function onRange(q) {
  query.value = q;
  reload();
}

/**
 * 黄条上的快捷修正：一律走 TightRangeBar 的公开方法，
 * 这样时间条自身的按钮高亮与粒度下拉也会同步，不会出现"数据变了但控件没变"。
 */
function onTruncationPick(p) {
  if (!barRef.value || !p) return;
  if (p.bucket) barRef.value.applyBucket(p.bucket);
  else if (p.preset) barRef.value.applyPreset(p.preset);
}

useChartCleanup({ get value() { return chart; } });

// 切语言时参考线的图例/空态文案要重算
watch(lang, async () => {
  await nextTick();
  if (chart) { chart.dispose(); chart = null; }
  render();
});

onMounted(async () => {
  await loadFilters();
  await reload();
});
</script>

<style scoped>
.ti-identity { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 4px; }
</style>
