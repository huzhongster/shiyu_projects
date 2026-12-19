<template>
  <div>
    <div class="panel mb14">
      <div class="panel-title panel-title--bar">
        <span>{{ t('拧紧 SPC 控制图与过程能力') }}</span>
        <span v-if="counts" class="tag tag-gray" style="min-height:26px">
          {{ t('窗口内 {n} 条结果：OK {ok} / NOK {nok} / 其他 {other}', {
            n: counts.nTotal, ok: counts.nOk, nok: counts.nNok, other: counts.nOther,
          }) }}
        </span>
      </div>

      <div class="search-bar">
        <select v-model="serial" class="search-input" style="width:320px" :aria-label="t('选择拧紧枪')" @change="reload">
          <option v-for="x in tools" :key="x.serial" :value="x.serial">
            {{ x.serial }} — {{ x.name }}（{{ x.n }} 条）
          </option>
        </select>
        <select v-model="metric" class="search-input" style="width:180px" :aria-label="t('选择指标')" @change="reload">
          <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.label }}（{{ m.unit }}）</option>
        </select>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="reload">{{ t('刷新') }}</button>
      </div>

      <TightRangeBar
        ref="barRef"
        :data-window="dataWindow"
        :buckets="[]"
        :loading="busy"
        :range-text="rangeText"
        :show-bucket="false"
        :max-rows="maxRawRows"
        @change="onRange"
      />
    </div>

    <TruncationBanner :truncation="truncation" :show-bucket="false" @pick="onTruncationPick" />

    <div v-if="error" class="panel mb14">
      <div class="panel-title">{{ t('控制图加载失败') }}</div>
      <div style="color:var(--text-dim)">{{ error }}</div>
      <button class="btn btn-sm" style="margin-top:12px" type="button" @click="reload">{{ t('重新加载') }}</button>
    </div>

    <template v-else>
      <div class="panel mb14">
        <div ref="chartEl" class="chart chart-lg"></div>
        <div style="font-size:var(--fs-sm);color:var(--text-dim);margin-top:8px">
          {{ t('控制限（CL/UCL/LCL）由窗口内数据按移动极差 σ 现算，反映「过程是否稳定」；规格限（USL/LSL）来自程序参数或配置基准，反映「是否满足要求」。两者叠加才能区分「受控但能力不足」与「失控」。') }}
        </div>
      </div>

      <div class="panel mb14" style="border-bottom:none">
        <div class="panel-title">{{ t('过程能力（Cp / Cpk / Pp / Ppk）') }}</div>
        <div v-if="!capBlock" style="color:var(--text-dim);font-size:var(--fs-body)">
          {{ busy ? t('加载中…') : t('该区间没有可统计的样本') }}
        </div>
        <MetricPanel v-else :block="capBlock" :meta="metricMeta[metric] || {}" />
        <div v-if="notes.length" class="desc-box" style="margin-top:10px">
          <div v-for="(n, i) in notes" :key="i">· {{ n }}</div>
        </div>
      </div>

      <div class="panel mb14">
        <div class="panel-title panel-title--bar">
          <span>{{ t('判异规则命中（Nelson 规则，共 {n} 条规则被触发）', { n: violations.length }) }}</span>
          <span class="tag" :class="spcChart && spcChart.hasRed ? 'tag-red' : 'tag-green'" style="min-height:26px">
            {{ spcChart && spcChart.hasRed ? t('存在红灯级判异') : t('无红灯级判异') }}
          </span>
        </div>
        <table class="tbl">
          <thead>
            <tr>
              <th>{{ t('规则') }}</th>
              <th>{{ t('说明') }}</th>
              <th>{{ t('命中点数') }}</th>
              <th>{{ t('级别') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(v, i) in violations" :key="`${v.ruleCode || v.rule}-${i}`" :class="{ 'row-alarm': v.alarmLevel === '红灯' }">
              <td style="font-family:var(--font-num)">{{ v.ruleCode || v.rule }}</td>
              <td>{{ v.ruleName || v.details || '—' }}</td>
              <td style="font-family:var(--font-num)">{{ v.count == null ? '—' : v.count }}</td>
              <td><span class="tag" :class="lvlTag(v.alarmLevel)">{{ v.alarmLevel || '—' }}</span></td>
            </tr>
            <tr v-if="!violations.length">
              <td colspan="4" style="color:var(--text-dim)">{{ t('该区间未触发判异规则') }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="panel">
        <div class="panel-title panel-title--bar">
          <span>{{ t('判异点位明细（最多列出 100 条）') }}</span>
          <span class="tag tag-gray" style="min-height:26px">{{ t('按时间升序') }}</span>
        </div>
        <table class="tbl">
          <thead>
            <tr>
              <th>{{ t('序号') }}</th>
              <th>{{ t('时间') }}</th>
              <th>{{ t('实测值') }}</th>
              <th>{{ t('命中规则') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="h in hitRows" :key="`${h.index}-${h.ts}`" class="row-warn">
              <td style="font-family:var(--font-num)">{{ h.index + 1 }}</td>
              <td style="font-family:var(--font-num)">{{ h.ts || '—' }}</td>
              <td style="font-family:var(--font-num)">{{ fmtValue(h.value, decimals) }}</td>
              <td>{{ (h.rules || []).join(' / ') }}</td>
            </tr>
            <tr v-if="!hitRows.length">
              <td colspan="4" style="color:var(--text-dim)">{{ t('无判异点位') }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>

<script setup>
/**
 * 拧紧 SPC 控制图 + 过程能力页。
 *
 * ## 为什么同时打 `/cpk` 和 `/spc` 两个接口
 *
 * 两者回答的不是同一个问题：
 * - `/cpk` 给**能力**（Cp/Cpk/Pp/Ppk、等级、规格限来源、超差计数）；
 * - `/spc` 给**稳定性**（CL/UCL/LCL、Nelson 判异、命中点位）。
 *
 * 能力指数只在过程受控时才有意义，所以页面上必须两者并列；任一接口失败都不该
 * 让整页白屏，因此分开 try，各自降级。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { getTighteningCpk, getTighteningSpc } from '@/api';
import { mountChart, useChartCleanup } from '@/utils/chart';
import { controlChartOption, fmtValue } from '@/utils/tighteningChart';
import { lvlTag } from '@/utils/format';
import { useLocale } from '@/i18n';
import { useTighteningFilters } from '@/composables/useTighteningFilters';
import TightRangeBar from '@/components/tightening/TightRangeBar.vue';
import TruncationBanner from '@/components/tightening/TruncationBanner.vue';
import MetricPanel from '@/components/tightening/MetricPanel.vue';

const { t, lang } = useLocale();

const {
  error, busy, serial, metric, query, rangeText,
  tools, metrics, dataWindow, metricMeta, maxRawRows, loadFilters, setRange,
} = useTighteningFilters({ defaultMetric: 'torque' });

const barRef = ref(null);
const cpkData = ref(null);
const spcData = ref(null);
const chartEl = ref(null);
let chart = null;
let seq = 0;

/** 两个接口同窗口，截断信息一致；取先到的那个 */
const truncation = computed(
  () => (spcData.value && spcData.value.truncation)
    || (cpkData.value && cpkData.value.truncation)
    || null
);

const counts = computed(() => (spcData.value && spcData.value.counts) || (cpkData.value && cpkData.value.counts) || null);
const capBlock = computed(() => {
  const m = (cpkData.value && cpkData.value.metrics) || {};
  return m[metric.value] || null;
});
const spcChart = computed(() => {
  const c = (spcData.value && spcData.value.charts) || {};
  return c[metric.value] || null;
});
const violations = computed(() => (spcChart.value && spcChart.value.violations) || []);
const hitRows = computed(() => ((spcChart.value && spcChart.value.hits) || []).slice(0, 100));
const decimals = computed(() => Number((metricMeta.value[metric.value] || {}).decimals ?? 2));
const notes = computed(() => {
  const out = [];
  ((cpkData.value && cpkData.value.notes) || []).forEach((n) => out.push(n));
  return out;
});

function render() {
  if (!chartEl.value) return;
  const c = spcChart.value;
  const opt = controlChartOption({
    chart: c,
    spec: c && c.spec,
    hardCap: c && c.hardCap,
    unit: (capBlock.value && capBlock.value.unit) || '',
    decimals: decimals.value,
    name: (capBlock.value && capBlock.value.label) || '',
    emptyText: t('该区间没有可绘制控制图的样本（至少需要 8 个点）'),
  });
  if (!chart) chart = mountChart(chartEl.value, opt);
  else chart.setOption(opt, true);
}

async function reload() {
  if (!serial.value) return;
  const my = ++seq;
  busy.value = true;
  error.value = '';
  // bucket 对 /cpk、/spc 无意义，只传区间与状态
  const { start, end, hours, status } = query.value;
  const params = { serial: serial.value, metric: metric.value, start, end, hours, status };
  try {
    const [cap, spc] = await Promise.all([
      getTighteningCpk(params).catch((e) => ({ __err: e })),
      getTighteningSpc(params).catch((e) => ({ __err: e })),
    ]);
    if (my !== seq) return;
    if (cap && cap.__err) error.value = cap.__err.message || String(cap.__err);
    if (spc && spc.__err) error.value = error.value || (spc.__err.message || String(spc.__err));
    cpkData.value = cap && !cap.__err ? cap : null;
    spcData.value = spc && !spc.__err ? spc : null;
    setRange((cpkData.value || spcData.value || {}).range);
    await nextTick();
    render();
  } catch (e) {
    if (my !== seq) return;
    cpkData.value = null;
    spcData.value = null;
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

/** 黄条快捷按钮：走时间条公开方法，保证控件状态与数据一致（该页不能改粒度） */
function onTruncationPick(p) {
  if (!barRef.value || !p || !p.preset) return;
  barRef.value.applyPreset(p.preset);
}

useChartCleanup({ get value() { return chart; } });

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
