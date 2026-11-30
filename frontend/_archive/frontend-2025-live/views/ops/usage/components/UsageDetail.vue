<template>
  <div class="ud">
    <div class="ud__bar">
      <el-radio-group v-model="granularity" size="small" @change="query">
        <el-radio-button value="day">{{ tr('按天', 'Daily') }}</el-radio-button>
        <el-radio-button value="week">{{ tr('按周', 'Weekly') }}</el-radio-button>
        <el-radio-button value="month">{{ tr('按月', 'Monthly') }}</el-radio-button>
      </el-radio-group>

      <el-date-picker
        v-model="range"
        type="daterange"
        size="small"
        value-format="YYYY-MM-DD"
        :start-placeholder="tr('开始日期', 'Start date')"
        :end-placeholder="tr('结束日期', 'End date')"
        :range-separator="tr('至', 'to')"
        :clearable="false"
        style="width: 260px"
      />

      <el-button size="small" type="primary" :loading="loading" @click="query">
        {{ tr('查询', 'Search') }}
      </el-button>
    </div>

    <div v-if="err" class="ud__err">{{ err }}</div>

    <div class="ud__card">
      <HxChart v-if="rows.length" :option="chart" :height="300" />
      <div v-else class="ud__empty">{{ tr('暂无数据', 'No data') }}</div>
    </div>

    <div class="ud__card ud__card--tbl">
      <el-table :data="rows" size="small" border stripe v-loading="loading" :empty-text="tr('暂无数据', 'No data')">
        <el-table-column :label="tr('周期', 'Period')" prop="period" min-width="120" fixed />
        <el-table-column :label="tr('请求数', 'Requests')" align="right" min-width="90">
          <template #default="{ row }">{{ fmtInt(row.requests) }}</template>
        </el-table-column>
        <el-table-column :label="tr('成功 / 失败', 'OK / Failed')" align="right" min-width="110">
          <template #default="{ row }">
            <span class="ud__ok">{{ fmtInt(row.ok_count) }}</span>
            <span class="ud__sep">/</span>
            <span :class="row.failed_count ? 'ud__bad' : ''">{{ fmtInt(row.failed_count) }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="tr('LLM 调用', 'LLM calls')" align="right" min-width="100">
          <template #default="{ row }">{{ fmtInt(row.llm_calls) }}</template>
        </el-table-column>
        <el-table-column :label="tr('输入 Token', 'Prompt tokens')" align="right" min-width="120">
          <template #default="{ row }">{{ fmtInt(row.prompt_tokens) }}</template>
        </el-table-column>
        <el-table-column :label="tr('输出 Token', 'Completion tokens')" align="right" min-width="120">
          <template #default="{ row }">{{ fmtInt(row.completion_tokens) }}</template>
        </el-table-column>
        <el-table-column :label="tr('缓存命中', 'Cache hits')" align="right" min-width="110">
          <template #default="{ row }">{{ fmtInt(row.cache_hit_tokens) }}</template>
        </el-table-column>
        <el-table-column :label="tr('总 Token', 'Total tokens')" align="right" min-width="110">
          <template #default="{ row }">{{ fmtInt(row.total_tokens) }}</template>
        </el-table-column>
        <el-table-column :label="`${tr('费用', 'Cost')} (${currency})`" align="right" min-width="110">
          <template #default="{ row }">{{ money(row.cost) }}</template>
        </el-table-column>
      </el-table>

      <div class="ud__total">
        <span>{{ tr('合计', 'Total') }}</span>
        <span>{{ fmtInt(totals.requests) }} {{ tr('次请求', 'requests') }}</span>
        <span>{{ fmtInt(totals.total_tokens) }} tokens</span>
        <span class="ud__total-cost">{{ money(totals.cost) }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 用量明细（长城「Agent 用量 / 用量明细」）。
 *
 * 粒度切换**立刻重查**（长城是换粒度也要点查询，多一步）；日期改动后仍需点查询，
 * 避免用户拖日期的过程中连打十几个请求。
 */
import { computed, onMounted, ref } from 'vue';
import HxChart from '@/components/ui/HxChart.vue';
import { getUsageCustom } from '@/api/usageV2';
import { barLineOption } from '@/utils/opsCharts';
import { tr } from '@/i18n/translate';

const loading = ref(false);
const err = ref('');
const rows = ref([]);
const granularity = ref('day');
const range = ref(defaultRange());
const currency = ref('CNY');

const chart = computed(() => barLineOption(rows.value, { barName: tr('请求数', 'Requests'), lineName: tr('费用', 'Cost') }));

const totals = computed(() => {
  const sum = { requests: 0, total_tokens: 0, cost: 0 };
  for (const row of rows.value) {
    sum.requests += Number(row.requests || 0);
    sum.total_tokens += Number(row.total_tokens || 0);
    sum.cost += Number(row.cost || 0);
  }
  return sum;
});

function defaultRange() {
  const end = new Date();
  const start = new Date(end.getTime() - 29 * 86400000);
  return [iso(start), iso(end)];
}

function iso(date) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function fmtInt(value) {
  return Number(value || 0).toLocaleString('zh-CN');
}

function money(value) {
  return `¥${Number(value || 0).toFixed(4)}`;
}

async function query() {
  loading.value = true;
  err.value = '';
  try {
    const body = await getUsageCustom({
      start_date: range.value?.[0],
      end_date: range.value?.[1],
      granularity: granularity.value,
    });
    rows.value = Array.isArray(body.data) ? body.data : [];
    currency.value = body.currency || 'CNY';
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
    rows.value = [];
  } finally {
    loading.value = false;
  }
}

onMounted(query);

defineExpose({ refresh: query });
</script>

<style scoped>
.ud__bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
  padding: 12px 16px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.ud__err {
  margin-bottom: 12px;
  padding: 8px 12px;
  background: var(--c-danger-bg);
  border: 1px solid #F3B5AF;
  border-radius: var(--r-md);
  color: var(--c-danger);
  font-size: 13px;
}

.ud__card {
  padding: 12px 16px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.ud__card + .ud__card {
  margin-top: 12px;
}

/* 长城这里表格高度会塌成 0（父级没给最小高度），显式撑开 */
.ud__card--tbl {
  min-height: 260px;
}

.ud__empty {
  padding: 48px 0;
  text-align: center;
  font-size: 13px;
  color: var(--c-text-2);
}

.ud__ok {
  color: #27966b;
}

.ud__bad {
  color: #ea4335;
}

.ud__sep {
  margin: 0 4px;
  color: #c8d2e0;
}

.ud__total {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--c-line);
  font-size: 13px;
  color: var(--c-text-1);
}

.ud__total-cost {
  color: var(--text-title);
  font-weight: 600;
}

@media (max-width: 900px) {
  .ud__bar {
    gap: 8px;
  }
}
</style>
