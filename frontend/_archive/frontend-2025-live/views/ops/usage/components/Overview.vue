<template>
  <div class="uo">
    <div v-if="err" class="uo__err">
      <span>{{ err }}</span>
      <el-button size="small" text type="primary" @click="load">{{ tr('重试', 'Retry') }}</el-button>
    </div>

    <div class="uo__kpis">
      <StatCard
        :label="tr('请求次数', 'Requests')"
        :value="fmtInt(data.requests)"
        :unit="tr('次', '')"
        :foot="`${tr('成功', 'OK')} ${fmtInt(data.ok_count)} · ${tr('失败', 'Failed')} ${fmtInt(data.failed_count)}`"
        color="#3478d4"
      />
      <StatCard
        :label="tr('总 Token', 'Total tokens')"
        :value="fmtInt(data.total_tokens)"
        unit="tokens"
        :foot="`${tr('输入', 'Prompt')} ${fmtInt(data.prompt_tokens)} · ${tr('输出', 'Completion')} ${fmtInt(data.completion_tokens)}`"
        color="#1597a5"
      />
      <StatCard
        :label="tr('总费用', 'Total cost')"
        :value="money(data.cost)"
        :unit="data.currency || 'CNY'"
        :foot="costFoot"
        color="#27966b"
      />
    </div>

    <div class="uo__row">
      <section class="uo__card">
        <header class="uo__head">
          <div>
            <div class="uo__title">{{ tr('Token 消耗 Top 模型', 'Top models by tokens') }}</div>
            <div class="uo__sub">{{ tr('按总 Token 降序，进度条为该模型占总量的比例', 'Sorted by total tokens; bar shows share of total') }}</div>
          </div>
        </header>

        <div v-if="!models.length" class="uo__empty">{{ tr('暂无数据', 'No data') }}</div>
        <ul v-else class="uo__bars">
          <li v-for="(m, i) in models" :key="m.model" class="uo__bar">
            <div class="uo__bar-top">
              <span class="uo__rank">{{ i + 1 }}</span>
              <span class="uo__name" :title="m.model">{{ m.model }}</span>
              <span class="uo__val">{{ fmtInt(m.total_tokens) }}</span>
            </div>
            <el-progress
              :percentage="share(m)"
              :stroke-width="8"
              :show-text="false"
              color="#3478d4"
            />
          </li>
        </ul>
      </section>

      <section class="uo__card">
        <header class="uo__head">
          <div>
            <div class="uo__title">{{ tr('近 30 天消耗趋势', 'Last 30 days') }}</div>
            <div class="uo__sub">{{ tr('按天汇总，缺口日期不补零', 'Daily totals; missing days are not zero-filled') }}</div>
          </div>
          <el-radio-group v-model="metric" size="small" @change="drawChart">
            <el-radio-button value="cost">{{ tr('费用', 'Cost') }}</el-radio-button>
            <el-radio-button value="total_tokens">Token</el-radio-button>
            <el-radio-button value="requests">{{ tr('请求数', 'Requests') }}</el-radio-button>
          </el-radio-group>
        </header>
        <HxChart v-if="daily.length" :option="chart" :height="320" />
        <div v-else class="uo__empty">{{ tr('暂无数据', 'No data') }}</div>
      </section>
    </div>
  </div>
</template>

<script setup>
/**
 * 用量概览（长城「Agent 用量 / 用量概览」）：
 * 三张 KPI + Token 消耗 Top 模型 + 近 30 天消耗趋势。
 *
 * 长城这里原本是「Top 用户」，华翔没有用户体系 —— 换成 Top 模型，
 * 口径诚实（有 `username` 时后端仍会回填，但当前全为匿名）。
 */
import { computed, onMounted, ref } from 'vue';
import HxChart from '@/components/ui/HxChart.vue';
import StatCard from '@/components/ops/StatCard.vue';
import { getUsageDaily, getUsageSummary } from '@/api/usageV2';
import { gradientBarOption } from '@/utils/opsCharts';
import { tr } from '@/i18n/translate';

const loading = ref(false);
const err = ref('');
const data = ref({});
const daily = ref([]);
const metric = ref('cost');
const chart = ref(null);

const models = computed(() => (Array.isArray(data.value.by_model) ? data.value.by_model : []));
const perRequest = computed(() => {
  const requests = Number(data.value.requests || 0);
  return requests ? Number(data.value.cost || 0) / requests : 0;
});
const maxTokens = computed(() =>
  models.value.reduce((max, m) => Math.max(max, Number(m.total_tokens || 0)), 0)
);

/** 没填单价时说清「这是 0，不是免费」—— 不要让人把估算当账单。 */
const costFoot = computed(() =>
  data.value.pricing_configured === false
    ? tr('未配置单价，费用按 0 计', 'Unit prices not set; cost shown as 0')
    : `${tr('平均每次', 'Per request')} ${money(perRequest.value)}`
);

function fmtInt(value) {
  const num = Number(value || 0);
  return num.toLocaleString('zh-CN');
}

/** 费用统一 4 位小数 —— 和长城明细表一致，避免 0.00 吞掉小额。 */
function money(value) {
  return `¥${Number(value || 0).toFixed(4)}`;
}

function share(row) {
  if (!maxTokens.value) return 0;
  return Math.round((Number(row.total_tokens || 0) / maxTokens.value) * 1000) / 10;
}

function drawChart() {
  chart.value = gradientBarOption(daily.value, { field: metric.value });
}

async function load() {
  loading.value = true;
  err.value = '';
  try {
    // 并行取，避免长城那种串行 await 拖慢首屏
    const [summaryRes, dailyRes] = await Promise.all([
      getUsageSummary({}),
      getUsageDaily({ days: 30 }),
    ]);
    data.value = summaryRes.data || {};
    daily.value = Array.isArray(dailyRes.data) ? dailyRes.data : [];
    drawChart();
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
  } finally {
    loading.value = false;
  }
}

onMounted(load);

defineExpose({ refresh: load });
</script>

<style scoped>
.uo__err {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  padding: 8px 12px;
  background: var(--c-danger-bg);
  border: 1px solid #F3B5AF;
  border-radius: var(--r-md);
  color: var(--c-danger);
  font-size: 13px;
}

.uo__kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.uo__row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr);
  gap: 12px;
  margin-top: 12px;
}

.uo__card {
  padding: 14px 16px 16px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.uo__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.uo__title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-title);
}

.uo__sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--c-text-2);
}

.uo__empty {
  padding: 32px 0;
  text-align: center;
  font-size: 13px;
  color: var(--c-text-2);
}

.uo__bars {
  margin: 0;
  padding: 0;
  list-style: none;
}

.uo__bar + .uo__bar {
  margin-top: 12px;
}

.uo__bar-top {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
  font-size: 13px;
  color: var(--c-text-1);
}

.uo__rank {
  flex: 0 0 18px;
  height: 18px;
  line-height: 18px;
  text-align: center;
  font-size: 11px;
  color: #3478d4;
  background: #eef5fd;
  border-radius: 3px;
}

.uo__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.uo__val {
  flex: 0 0 auto;
  color: var(--c-text-2);
  font-variant-numeric: tabular-nums;
}

@media (max-width: 1100px) {
  .uo__kpis {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .uo__row {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 640px) {
  .uo__kpis {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
