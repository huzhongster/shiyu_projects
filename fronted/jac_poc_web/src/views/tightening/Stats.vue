<template>
  <div>
    <div class="panel mb14">
      <div class="panel-title panel-title--bar">
        <span>{{ t('按拧紧枪汇总与横向比较') }}</span>
        <span v-if="data" class="tag tag-gray" style="min-height:26px">
          {{ t('共 {n} 把枪 / {rows} 条结果', { n: data.toolCount || 0, rows: data.totals ? data.totals.n : 0 }) }}
        </span>
        <span v-if="data && data.limits" class="tag tag-blue" style="min-height:26px">
          {{ t('统一规格限 {lsl} ~ {usl}（来源：{src}）', {
            lsl: fmtValue(data.limits.lsl, decimals), usl: fmtValue(data.limits.usl, decimals), src: sourceLabel,
          }) }}
        </span>
      </div>

      <div class="search-bar">
        <select v-model="metric" class="search-input" style="width:190px" :aria-label="t('选择指标')" @change="reload">
          <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.label }}（{{ m.unit }}）</option>
        </select>
        <label style="display:flex;align-items:center;gap:6px;font-size:var(--fs-body);color:var(--text-dim)">
          {{ t('显示前') }}
          <input v-model.number="top" class="search-input" type="number" min="1" max="200" style="width:90px" @change="reload" />
          {{ t('把枪') }}
        </label>
        <button class="btn btn-sm" type="button" :disabled="busy" @click="reload">{{ t('刷新') }}</button>
      </div>

      <TightRangeBar
        :data-window="dataWindow"
        :loading="busy"
        :range-text="rangeText"
        :show-bucket="false"
        @change="onRange"
      />
    </div>

    <div v-if="error" class="panel mb14">
      <div class="panel-title">{{ t('汇总数据加载失败') }}</div>
      <div style="color:var(--text-dim)">{{ error }}</div>
      <button class="btn btn-sm" style="margin-top:12px" type="button" @click="reload">{{ t('重新加载') }}</button>
    </div>

    <template v-else>
      <div v-if="best || worst" class="grid grid-2 mb14">
        <div class="panel">
          <div class="panel-title">{{ t('最差枪（Cpk 最低）') }}</div>
          <div v-if="worst" class="kv-grid">
            <div class="k">{{ t('序列号') }}</div><div class="v">{{ worst.serial }}</div>
            <div class="k">{{ t('Cpk / 等级') }}</div>
            <div class="v">{{ fmtValue(worst.capability && worst.capability.cpk, 3) }} / {{ (worst.capability || {}).grade || 'N/A' }}</div>
            <div class="k">{{ t('NOK 率') }}</div><div class="v">{{ pct(worst.nokRate) }}</div>
            <div class="k">{{ t('样本 n') }}</div><div class="v">{{ worst.n }}</div>
          </div>
        </div>
        <div class="panel">
          <div class="panel-title">{{ t('最好枪（Cpk 最高）') }}</div>
          <div v-if="best" class="kv-grid">
            <div class="k">{{ t('序列号') }}</div><div class="v">{{ best.serial }}</div>
            <div class="k">{{ t('Cpk / 等级') }}</div>
            <div class="v">{{ fmtValue(best.capability && best.capability.cpk, 3) }} / {{ (best.capability || {}).grade || 'N/A' }}</div>
            <div class="k">{{ t('NOK 率') }}</div><div class="v">{{ pct(best.nokRate) }}</div>
            <div class="k">{{ t('样本 n') }}</div><div class="v">{{ best.n }}</div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-title panel-title--bar">
          <span>{{ t('逐枪统计（点击行查看该枪结果明细）') }}</span>
          <span class="tag tag-gray" style="min-height:26px">{{ t('按样本量降序') }}</span>
        </div>
        <table class="tbl">
          <thead>
            <tr>
              <th>{{ t('序列号') }}</th>
              <th>{{ t('设备标识') }}</th>
              <th>{{ t('样本 n') }}</th>
              <th>OK / NOK</th>
              <th>{{ t('NOK 率') }}</th>
              <th>{{ t('均值') }}</th>
              <th>{{ t('σ（组内）') }}</th>
              <th>Cp</th>
              <th>Cpk</th>
              <th>Ppk</th>
              <th>{{ t('等级') }}</th>
              <th>{{ t('上限') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="r in rows"
              :key="r.serial"
              :class="{ 'row-alarm': gradeOf(r) === 'D' }"
              style="cursor:pointer"
              :title="t('点击查看该枪明细')"
              @click="openDetail(r)"
            >
              <td style="font-family:var(--font-num)">{{ r.serial }}</td>
              <td style="font-size:var(--fs-sm)">{{ r.name }}</td>
              <td style="font-family:var(--font-num)">{{ r.n }}</td>
              <td style="font-family:var(--font-num)">
                <span class="tag tag-green">{{ r.nOk }}</span>
                <span class="tag tag-red" style="margin-left:4px">{{ r.nNok }}</span>
              </td>
              <td style="font-family:var(--font-num)">{{ pct(r.nokRate) }}</td>
              <td style="font-family:var(--font-num)">{{ fmtValue((r.stats || {}).mean, decimals) }}</td>
              <td style="font-family:var(--font-num)">{{ fmtValue((r.stats || {}).sdWithin, 3) }}</td>
              <td style="font-family:var(--font-num)">{{ fmtValue((r.capability || {}).cp, 3) }}</td>
              <td style="font-family:var(--font-num)">{{ fmtValue((r.capability || {}).cpk, 3) }}</td>
              <td style="font-family:var(--font-num)">{{ fmtValue((r.capability || {}).ppk, 3) }}</td>
              <td><span class="tag" :class="gradeTag(r)">{{ gradeOf(r) }}</span></td>
              <td style="font-family:var(--font-num)">{{ fmtValue(r.maxTorque, 0) }}</td>
            </tr>
            <tr v-if="!rows.length">
              <td colspan="12" style="color:var(--text-dim)">{{ busy ? t('加载中…') : t('该区间没有拧紧结果') }}</td>
            </tr>
          </tbody>
        </table>
        <div v-if="data && data.notes" class="desc-box" style="margin-top:10px">
          <div v-for="(n, i) in data.notes" :key="i">· {{ n }}</div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
/**
 * 逐枪汇总页：同一区间内所有拧紧枪的横向对比。
 *
 * 注意：`/stats` 的规格限**统一取指标级配置**（`conf/tightening_limits.json`），
 * 不像 `/cpk` 那样逐枪回溯 `ProgramParameter`。这是故意的 —— 横向比较必须同尺
 * 度，否则每把枪按自己的程序限值算 Cpk，高低排名毫无意义。需要单枪精确限值时
 * 点击行进入明细页再核对。
 */
import { computed, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { getTighteningStats } from '@/api';
import { fmtValue } from '@/utils/tighteningChart';
import { useLocale } from '@/i18n';
import { useTighteningFilters } from '@/composables/useTighteningFilters';
import TightRangeBar from '@/components/tightening/TightRangeBar.vue';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const {
  error, busy, metric, query, rangeText, metrics, dataWindow, metricMeta, loadFilters, setRange,
} = useTighteningFilters({ defaultMetric: 'torque' });

const data = ref(null);
const top = ref(50);
let seq = 0;

const rows = computed(() => (data.value && data.value.tools) || []);
const best = computed(() => (data.value && data.value.best) || null);
const worst = computed(() => (data.value && data.value.worst) || null);
const decimals = computed(() => Number((metricMeta.value[metric.value] || {}).decimals ?? 2));
const SOURCE_LABEL = { serial: '枪级覆盖', program: '程序参数', config: '配置基准', statistical: '统计退化', none: '无' };
const sourceLabel = computed(() => {
  const s = data.value && data.value.limits && data.value.limits.source;
  return s ? t(SOURCE_LABEL[s] || s) : t('无');
});

const gradeOf = (r) => ((r.capability || {}).grade) || 'N/A';
const gradeTag = (r) => {
  const g = gradeOf(r);
  if (g === 'A+' || g === 'A') return 'tag-green';
  if (g === 'B') return 'tag-yellow';
  if (g === 'C' || g === 'D') return 'tag-red';
  return 'tag-gray';
};
const pct = (v) => (v == null || Number.isNaN(Number(v)) ? '—' : `${(Number(v) * 100).toFixed(1)}%`);

async function reload() {
  const my = ++seq;
  busy.value = true;
  error.value = '';
  try {
    const { start, end, hours, status } = query.value;
    const r = await getTighteningStats({
      metric: metric.value, start, end, hours, status, top: Math.min(Math.max(Number(top.value) || 50, 1), 200),
    });
    if (my !== seq) return;
    data.value = r;
    setRange(r && r.range);
  } catch (e) {
    if (my !== seq) return;
    data.value = null;
    error.value = (e && e.message) || String(e);
  } finally {
    if (my === seq) busy.value = false;
  }
}

function onRange(q) {
  query.value = q;
  reload();
}

function openDetail(r) {
  router.push({ path: '/tightening/detail', query: { serial: r.serial, metric: metric.value } });
}

onMounted(async () => {
  await loadFilters();
  // 从明细页返回时带着 ?metric=，尊重它（必须在 loadFilters 之后，否则 metrics 还是空的）
  const q = route.query.metric;
  if (q && metrics.value.some((m) => m.key === q)) metric.value = String(q);
  await reload();
});
</script>
