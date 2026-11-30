<template>
  <div class="ae">
    <!-- ── 筛选栏 ───────────────────────────────────────── -->
    <div class="ae__bar">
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
      <el-button size="small" type="primary" :loading="loading" @click="loadAll">
        {{ tr('查询', 'Search') }}
      </el-button>
      <el-tag :type="enabled ? 'success' : 'info'" size="small" effect="light">
        {{ enabled ? tr('已启用', 'Enabled') : tr('未启用', 'Disabled') }}
      </el-tag>
      <span class="ae__stamp">{{ tr('统计时间：', 'As of ') }}{{ nowStamp }}</span>
      <div class="ae__spacer"></div>
      <el-button size="small" text :loading="loading" @click="loadAll">
        {{ tr('刷新', 'Refresh') }}
      </el-button>
    </div>

    <div v-if="err" class="ae__err">{{ err }}</div>

    <!-- ── 5 张 KPI ─────────────────────────────────────── -->
    <div class="ae__kpis">
      <StatCard
        :label="tr('AI 协作次数', 'AI sessions')"
        :value="fmtInt(totals.event_count)"
        :unit="tr('次', '')"
        :foot="tr('计入总量的有效事件', 'Effective events counted')"
        color="#3478d4"
      />
      <StatCard
        :label="tr('AI 实际耗时', 'AI elapsed')"
        :value="hoursText(totals.total_elapsed_ms / 3600000)"
        unit="h"
        :foot="`${tr('平均每次', 'Avg')} ${minsText(totals.total_elapsed_ms / Math.max(totals.event_count, 1))}`"
        color="#1597a5"
      />
      <StatCard
        :label="tr('等效节省工时', 'Saved hours')"
        :value="hoursText(totals.total_saved_hours)"
        unit="h"
        :foot="tr('按核算系数折算', 'Converted by multiplier')"
        color="#27966b"
      />
      <StatCard
        :label="tr('节省价值', 'Saved value')"
        :value="`¥${money(totals.total_saved_value)}`"
        :foot="totals.currency || 'CNY'"
        color="#d48a17"
      />
      <StatCard
        :label="tr('平均折算系数', 'Avg multiplier')"
        :value="`${Number(totals.avg_multiplier || 0).toFixed(2)} x`"
        :foot="tr('节省工时 / AI 耗时', 'saved hours / AI hours')"
        color="#7656b5"
      />
    </div>

    <!-- ── 人效趋势 ─────────────────────────────────────── -->
    <section class="ae__card">
      <header class="ae__head">
        <div>
          <div class="ae__title">{{ tr('人效趋势', 'Efficiency trend') }}</div>
          <div class="ae__sub">{{ tr('等效节省工时与节省价值', 'Saved hours and saved value') }}</div>
        </div>
        <el-segmented v-model="granularity" :options="granularityOptions" size="small" @change="changeGranularity" />
      </header>
      <HxChart v-if="timeline.length" :option="trendOption" :height="300" />
      <div v-else class="ae__empty">{{ tr('暂无数据', 'No data') }}</div>
    </section>

    <!-- ── 分布两列 ─────────────────────────────────────── -->
    <div class="ae__two">
      <section class="ae__card">
        <header class="ae__head">
          <div>
            <div class="ae__title">
              {{ tr('分析类型分布', 'By intent') }}
              <span class="ae__dim">（intent）</span>
            </div>
            <div class="ae__sub">{{ tr('按等效节省工时排序 · 主记录口径', 'Sorted by saved hours · primary records only') }}</div>
          </div>
        </header>
        <HxChart v-if="byIntent.length" :option="intentOption" :height="chartHeight(byIntent)" />
        <div v-else class="ae__empty">{{ tr('暂无数据', 'No data') }}</div>
      </section>

      <section class="ae__card">
        <header class="ae__head">
          <div>
            <div class="ae__title">
              {{ tr('技能分布', 'By skill') }}
              <span class="ae__dim">（skill）</span>
            </div>
            <div class="ae__sub">{{ tr('技能调用明细，仅用于下钻定位价值来源', 'Skill detail, for drill-down only') }}</div>
          </div>
        </header>
        <HxChart v-if="bySkill.length" :option="skillOption" :height="chartHeight(bySkill)" />
        <div v-else class="ae__empty">{{ tr('暂无数据', 'No data') }}</div>
      </section>
    </div>

    <!-- ── 来源 + 排行 ──────────────────────────────────── -->
    <div class="ae__two">
      <section class="ae__card">
        <header class="ae__head">
          <div>
            <div class="ae__title">
              {{ tr('来源构成', 'By source') }}
              <span class="ae__dim">（source）</span>
            </div>
            <div class="ae__sub">{{ tr('人效事件产生渠道占比（按节省工时）', 'Share of saved hours by channel') }}</div>
          </div>
        </header>
        <div v-if="bySource.length" class="ae__ring">
          <HxChart :option="sourceOption" :height="280" />
          <div class="ae__ring-center">
            <div class="ae__ring-value">{{ hoursText(totals.total_saved_hours) }}</div>
            <div class="ae__ring-label">h</div>
          </div>
        </div>
        <div v-else class="ae__empty">{{ tr('暂无数据', 'No data') }}</div>
      </section>

      <section class="ae__card">
        <header class="ae__head">
          <div>
            <div class="ae__title">{{ tr('用户人效排行', 'Ranking by user') }}</div>
            <div class="ae__sub">{{ tr('跨用户视角，仅管理员可见', 'Cross-user view, admins only') }}</div>
          </div>
        </header>
        <ul v-if="byUser.length" class="ae__rank">
          <li v-for="(row, i) in byUser" :key="row.user_id" class="ae__rank-item">
            <span class="ae__rank-no">{{ i + 1 }}</span>
            <span class="ae__rank-name">{{ row.username }}</span>
            <span class="ae__rank-val">{{ hoursText(row.total_saved_hours) }} h</span>
            <span class="ae__rank-sub">
              ¥{{ money(row.total_saved_value) }} · {{ tr('系数', 'x') }} {{ Number(row.avg_multiplier || 0).toFixed(2) }}
            </span>
          </li>
          <li class="ae__rank-note">
            {{ tr('华翔当前没有登录体系，全部记录归属「匿名用户」。', 'There is no login system here, so all records belong to “Anonymous”.') }}
          </li>
        </ul>
        <div v-else class="ae__empty">{{ tr('暂无权限', 'No permission') }}</div>
      </section>
    </div>

    <!-- ── 人效明细 ─────────────────────────────────────── -->
    <section class="ae__card">
      <header class="ae__head">
        <div>
          <div class="ae__title">{{ tr('人效明细', 'Records') }}</div>
          <div class="ae__sub">
            {{ tr('共', 'Total') }} {{ fmtInt(recordTotal) }} {{ tr('条审计记录', 'audit records') }}
          </div>
        </div>
      </header>

      <el-table
        :data="records"
        size="small"
        border
        stripe
        v-loading="loadingRecords"
        :empty-text="tr('暂无数据', 'No data')"
        max-height="540"
        @sort-change="onSortChange"
      >
        <el-table-column :label="tr('时间', 'Time')" prop="created_at" min-width="150" sortable="custom" fixed />
        <el-table-column :label="tr('来源', 'Source')" min-width="96">
          <template #default="{ row }">{{ sourceLabel(row.source_type) }}</template>
        </el-table-column>
        <el-table-column :label="tr('分析类型', 'Intent')" min-width="120">
          <template #default="{ row }">{{ intentLabel(row.intent) }}</template>
        </el-table-column>
        <el-table-column :label="tr('技能', 'Skill')" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.skill_name || '—' }}</template>
        </el-table-column>
        <el-table-column :label="tr('会话', 'Thread')" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.thread_id || '—' }}</template>
        </el-table-column>
        <el-table-column :label="tr('AI 耗时', 'AI elapsed')" align="right" min-width="100">
          <template #default="{ row }">{{ minsText(row.ai_elapsed_ms) }}</template>
        </el-table-column>
        <el-table-column :label="tr('折算系数', 'Multiplier')" align="right" min-width="100">
          <template #default="{ row }">{{ Number(row.multiplier || 0).toFixed(2) }} x</template>
        </el-table-column>
        <el-table-column :label="tr('节省工时', 'Saved hours')" align="right" min-width="110" prop="saved_hours" sortable="custom">
          <template #default="{ row }">
            {{ Number(row.saved_hours || 0).toFixed(4) }}
            <el-tag v-if="row.capped" size="small" type="warning" effect="plain">{{ tr('封顶', 'capped') }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="tr('节省价值', 'Saved value')" align="right" min-width="110" prop="saved_value" sortable="custom">
          <template #default="{ row }">¥{{ money(row.saved_value) }}</template>
        </el-table-column>
        <el-table-column :label="tr('状态', 'Status')" width="86" align="center">
          <template #default="{ row }">
            <el-tag :type="row.status === 'ok' ? 'success' : 'danger'" size="small" effect="light">
              {{ row.status === 'ok' ? tr('成功', 'OK') : tr('失败', 'Failed') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="tr('操作', 'Action')" width="100" align="center">
          <template #default="{ row }">
            <el-button link type="primary" size="small" :disabled="!row.thread_id" @click="openTrace(row)">
              {{ tr('会话溯源', 'Trace') }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="ae__pager">
        <el-pagination
          v-model:current-page="recordPage"
          v-model:page-size="recordPageSize"
          :total="recordTotal"
          :page-sizes="[20, 50, 100, 200]"
          layout="sizes, prev, pager, next, jumper"
          background
          size="small"
          @current-change="loadRecords"
          @size-change="onPageSize"
        />
      </div>
    </section>

    <!-- ── 核算参数 ─────────────────────────────────────── -->
    <section class="ae__card">
      <header class="ae__head">
        <div>
          <div class="ae__title">{{ tr('核算参数', 'Accounting parameters') }}</div>
          <div class="ae__sub">{{ tr('当前生效配置，修改后不回溯历史数据', 'Current config; changes never rewrite history') }}</div>
        </div>
      </header>

      <div class="ae__chips">
        <span class="ae__chip">{{ tr('默认系数', 'Default multiplier') }} {{ Number(config.default_multiplier || 0).toFixed(0) }} x</span>
        <span class="ae__chip">{{ tr('最低耗时', 'Min elapsed') }} {{ fmtInt(config.min_elapsed_ms) }} ms</span>
        <span class="ae__chip">{{ tr('单次封顶', 'Cap') }} {{ Number(config.max_saved_hours || 0).toFixed(0) }} h</span>
        <span class="ae__chip">{{ tr('默认单价', 'Default rate') }} ¥{{ Number(config.default_hourly_rate || 0).toFixed(0) }}/h</span>
      </div>

      <div class="ae__three">
        <div class="ae__mini">
          <div class="ae__mini-title">{{ tr('折算系数 · 分析类型', 'Multiplier · intent') }}</div>
          <ul class="ae__pairs">
            <li v-for="(value, key) in config.by_intent || {}" :key="`mi-${key}`">
              <span :title="key">{{ intentLabel(key) }}</span>
              <b>{{ Number(value || 0).toFixed(0) }} x</b>
            </li>
            <li v-if="!hasKeys(config.by_intent)" class="ae__pairs-empty">{{ tr('暂无数据', 'No data') }}</li>
          </ul>
        </div>

        <div class="ae__mini">
          <div class="ae__mini-title">{{ tr('工时单价 · 分析类型', 'Hourly rate · intent') }}</div>
          <ul class="ae__pairs">
            <li v-for="(value, key) in config.intent_hourly_rates || {}" :key="`mr-${key}`">
              <span :title="key">{{ intentLabel(key) }}</span>
              <b>¥{{ Number(value || 0).toFixed(0) }}/h</b>
            </li>
            <li v-if="!hasKeys(config.intent_hourly_rates)" class="ae__pairs-empty">{{ tr('暂无数据', 'No data') }}</li>
          </ul>
        </div>

        <div class="ae__mini">
          <div class="ae__mini-title">{{ tr('折算系数 · 技能', 'Multiplier · skill') }}</div>
          <ul class="ae__pairs ae__pairs--scroll">
            <li v-for="(value, key) in config.by_skill || {}" :key="`ms-${key}`">
              <span :title="key">{{ key }}</span>
              <b>{{ Number(value || 0).toFixed(0) }} x</b>
            </li>
            <li v-if="!hasKeys(config.by_skill)" class="ae__pairs-empty">{{ tr('暂无数据', 'No data') }}</li>
          </ul>
        </div>
      </div>
    </section>

    <!-- ── 口径说明 ─────────────────────────────────────── -->
    <div class="ae__notice">
      <div class="ae__notice-title">{{ tr('口径说明', 'Formula') }}</div>
      <p>{{ disclaimer }}</p>
    </div>

    <!-- ── 会话溯源 ─────────────────────────────────────── -->
    <el-dialog v-model="traceVisible" :title="tr('会话溯源', 'Conversation trace')" width="720px" destroy-on-close>
      <div v-if="trace" class="ae__trace">
        <div class="ae__trace-head">
          <span class="ae__trace-id">{{ trace.thread_id }}</span>
        </div>
        <div class="ae__trace-metrics">
          <div class="ae__metric">
            <div class="ae__metric-v">{{ fmtInt(trace.event_count) }}</div>
            <div class="ae__metric-l">{{ tr('事件数', 'Events') }}</div>
          </div>
          <div class="ae__metric">
            <div class="ae__metric-v">{{ minsText(trace.ai_elapsed_ms) }}</div>
            <div class="ae__metric-l">{{ tr('AI 耗时', 'AI elapsed') }}</div>
          </div>
          <div class="ae__metric">
            <div class="ae__metric-v">{{ hoursText(trace.saved_hours) }} h</div>
            <div class="ae__metric-l">{{ tr('节省工时', 'Saved hours') }}</div>
          </div>
          <div class="ae__metric">
            <div class="ae__metric-v">¥{{ money(trace.saved_value) }}</div>
            <div class="ae__metric-l">{{ tr('节省价值', 'Saved value') }}</div>
          </div>
          <div class="ae__metric">
            <div class="ae__metric-v">{{ Number(trace.avg_multiplier || 0).toFixed(2) }} x</div>
            <div class="ae__metric-l">{{ tr('平均系数', 'Avg multiplier') }}</div>
          </div>
        </div>

        <el-table :data="trace.records || []" size="small" border max-height="300" :empty-text="tr('暂无数据', 'No data')">
          <el-table-column :label="tr('时间', 'Time')" prop="created_at" min-width="150" />
          <el-table-column :label="tr('来源', 'Source')" min-width="90">
            <template #default="{ row }">{{ sourceLabel(row.source_type) }}</template>
          </el-table-column>
          <el-table-column :label="tr('技能', 'Skill')" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">{{ row.skill_name || '—' }}</template>
          </el-table-column>
          <el-table-column :label="tr('节省工时', 'Saved hours')" align="right" min-width="100">
            <template #default="{ row }">{{ Number(row.saved_hours || 0).toFixed(4) }}</template>
          </el-table-column>
          <el-table-column :label="tr('节省价值', 'Saved value')" align="right" min-width="100">
            <template #default="{ row }">¥{{ money(row.saved_value) }}</template>
          </el-table-column>
        </el-table>
      </div>
      <div v-else class="ae__empty">{{ tr('暂无数据', 'No data') }}</div>
    </el-dialog>
  </div>
</template>

<script setup>
/**
 * AI 人效（`/ops/efficiency`）—— 单列滚动，逐屏对齐长城 `efficiencyAnalysis`。
 *
 * ## 三条不能改的规则
 *
 * 1. 页面底部必须留「口径说明」：这是**估算**，不是财务口径；
 * 2. 数值一律 4 位小数（工时/价值），别为了好看截成 2 位 —— 单次节省往往很小；
 * 3. 趋势图与粒度切换要能独立刷新，且**任何请求都要有 catch**，
 *    长城的 `loadDashboard` / `changeGranularity` 漏了 catch，接口一挂页面就白屏。
 *
 * 页面数据分两批：跟随日期窗口的（overview / timeline / 三个分布 / 明细）和
 * 不跟随的（核算参数）。切换日期只重查前者。
 */
import { computed, onMounted, ref } from 'vue';
import HxChart from '@/components/ui/HxChart.vue';
import StatCard from '@/components/ops/StatCard.vue';
import {
  getByIntent,
  getBySkill,
  getBySource,
  getByUser,
  getEfficiencyConfig,
  getEfficiencyConversation,
  getEfficiencyOverview,
  getEfficiencyRecords,
  getEfficiencyTimeline,
} from '@/api/aiEfficiency';
import { hbarOption, ringOption, trendLineOption } from '@/utils/opsCharts';
import { tr } from '@/i18n/translate';

const loading = ref(false);
const loadingRecords = ref(false);
const err = ref('');
const enabled = ref(false);

const range = ref(defaultRange());
const granularity = ref('day');
const granularityOptions = computed(() => [
  { label: tr('按日', 'Day'), value: 'day' },
  { label: tr('按周', 'Week'), value: 'week' },
  { label: tr('按月', 'Month'), value: 'month' },
]);

const totals = ref({});
const timeline = ref([]);
const byIntent = ref([]);
const bySkill = ref([]);
const bySource = ref([]);
const byUser = ref([]);
const config = ref({});
const disclaimer = ref('');

const records = ref([]);
const recordTotal = ref(0);
const recordPage = ref(1);
const recordPageSize = ref(20);
const sortState = ref({ prop: 'created_at', order: 'desc' });

const traceVisible = ref(false);
const trace = ref(null);

const intentLabels = computed(() => config.value.intents || {});
const trendOption = computed(() => trendLineOption(timeline.value));
const intentOption = computed(() => hbarOption(byIntent.value, { color: '#3478d4' }));
const skillOption = computed(() => hbarOption(bySkill.value, { color: '#1597a5' }));
const sourceOption = computed(() => ringOption(bySource.value));

const nowStamp = new Date().toLocaleString('zh-CN', { hour12: false });

function defaultRange() {
  const end = new Date();
  const start = new Date(end.getTime() - 29 * 86400000);
  const pad = (n) => String(n).padStart(2, '0');
  const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return [iso(start), iso(end)];
}

function fmtInt(value) {
  return Number(value || 0).toLocaleString('zh-CN');
}

function money(value) {
  return Number(value || 0).toFixed(2);
}

function hoursText(value) {
  return Number(value || 0).toFixed(4);
}

/** 毫秒 → 「12.5 s / 3.2 min」，避免一屏都是 183000 ms。 */
function minsText(ms) {
  const value = Number(ms || 0);
  if (!value) return '—';
  if (value < 60000) return `${(value / 1000).toFixed(1)} s`;
  return `${(value / 60000).toFixed(1)} min`;
}

function chartHeight(rows) {
  return Math.max(220, Math.min(rows.length, 10) * 32 + 40);
}

function hasKeys(obj) {
  return obj && Object.keys(obj).length > 0;
}

function intentLabel(key) {
  if (!key) return '—';
  return intentLabels.value[key] || key;
}

function sourceLabel(key) {
  const map = { conversation: tr('对话', 'Chat'), report: tr('报告', 'Report'), tool: tr('技能调用', 'Tool') };
  return map[key] || key || '—';
}

function params() {
  return { start_date: range.value?.[0], end_date: range.value?.[1] };
}

async function loadAll() {
  loading.value = true;
  err.value = '';
  try {
    const query = params();
    const [overviewRes, timelineRes, intentRes, skillRes, sourceRes, userRes] = await Promise.all([
      getEfficiencyOverview(query),
      getEfficiencyTimeline({ ...query, granularity: granularity.value }),
      getByIntent(query),
      getBySkill(query),
      getBySource(query),
      getByUser(query),
    ]);
    totals.value = overviewRes.data || {};
    enabled.value = Boolean(overviewRes.data?.enabled);
    disclaimer.value = overviewRes.disclaimer || '';
    timeline.value = Array.isArray(timelineRes.data) ? timelineRes.data : [];
    byIntent.value = Array.isArray(intentRes.data) ? intentRes.data : [];
    bySkill.value = Array.isArray(skillRes.data) ? skillRes.data : [];
    bySource.value = Array.isArray(sourceRes.data) ? sourceRes.data : [];
    byUser.value = Array.isArray(userRes.data) ? userRes.data : [];
    await loadRecords();
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
  } finally {
    loading.value = false;
  }
}

async function loadConfig() {
  try {
    const body = await getEfficiencyConfig();
    config.value = body.data || {};
    if (!disclaimer.value) disclaimer.value = body.data?.disclaimer || '';
  } catch {
    // 参数面板拿不到就空着，不影响主数据
  }
}

async function changeGranularity(value) {
  granularity.value = value;
  try {
    const body = await getEfficiencyTimeline({ ...params(), granularity: value });
    timeline.value = Array.isArray(body.data) ? body.data : [];
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
  }
}

async function loadRecords() {
  loadingRecords.value = true;
  try {
    const body = await getEfficiencyRecords({
      ...params(),
      page: recordPage.value,
      page_size: recordPageSize.value,
      order_by: sortState.value.prop,
      order: sortState.value.order,
    });
    records.value = Array.isArray(body.data) ? body.data : [];
    recordTotal.value = Number(body.total || 0);
    if (body.disclaimer) disclaimer.value = body.disclaimer;
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
    records.value = [];
    recordTotal.value = 0;
  } finally {
    loadingRecords.value = false;
  }
}

function onPageSize() {
  recordPage.value = 1;
  loadRecords();
}

function onSortChange({ prop, order }) {
  if (!prop || !order) {
    sortState.value = { prop: 'created_at', order: 'desc' };
  } else {
    sortState.value = { prop, order: order === 'ascending' ? 'asc' : 'desc' };
  }
  recordPage.value = 1;
  loadRecords();
}

async function openTrace(row) {
  trace.value = null;
  traceVisible.value = true;
  try {
    const body = await getEfficiencyConversation(row.thread_id);
    trace.value = body.data || null;
  } catch (error) {
    err.value = error?.message || tr('获取数据失败', 'Failed to load data');
  }
}

onMounted(() => {
  loadConfig();
  loadAll();
});
</script>

<style scoped>
.ae {
  padding: 16px;
  background: var(--c-canvas);
  min-height: 100%;
}

.ae__bar {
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

.ae__spacer {
  flex: 1 1 auto;
}

.ae__stamp {
  font-size: 12px;
  color: var(--c-text-2);
}

.ae__err {
  margin-bottom: 12px;
  padding: 8px 12px;
  background: var(--c-danger-bg);
  border: 1px solid #F3B5AF;
  border-radius: var(--r-md);
  color: var(--c-danger);
  font-size: 13px;
}

.ae__kpis {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}

.ae__card {
  padding: 14px 16px 16px;
  margin-bottom: 12px;
  background: var(--c-bg);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.ae__two {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.ae__three {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.ae__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.ae__title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-title);
}

.ae__dim {
  font-size: 12px;
  font-weight: 400;
  color: var(--c-text-2);
}

.ae__sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--c-text-2);
}

.ae__empty {
  padding: 48px 0;
  text-align: center;
  font-size: 13px;
  color: var(--c-text-2);
}

.ae__ring {
  position: relative;
}

.ae__ring-center {
  position: absolute;
  top: 44%;
  left: 50%;
  transform: translate(-50%, -50%);
  text-align: center;
  pointer-events: none;
}

.ae__ring-value {
  font-size: 20px;
  font-weight: 600;
  color: var(--text-title);
  font-variant-numeric: tabular-nums;
}

.ae__ring-label {
  font-size: 12px;
  color: var(--c-text-2);
}

.ae__rank {
  margin: 0;
  padding: 0;
  list-style: none;
}

.ae__rank-item {
  display: grid;
  grid-template-columns: 24px 1fr auto;
  grid-template-areas:
    'no name val'
    'no sub sub';
  gap: 2px 8px;
  padding: 10px 0;
  border-bottom: 1px dashed #e8edf4;
}

.ae__rank-no {
  grid-area: no;
  width: 20px;
  height: 20px;
  line-height: 20px;
  text-align: center;
  font-size: 11px;
  color: #3478d4;
  background: #eef5fd;
  border-radius: 3px;
}

.ae__rank-name {
  grid-area: name;
  font-size: 13px;
  color: var(--text-title);
}

.ae__rank-val {
  grid-area: val;
  font-size: 13px;
  font-weight: 600;
  color: #27966b;
  font-variant-numeric: tabular-nums;
}

.ae__rank-sub {
  grid-area: sub;
  font-size: 12px;
  color: var(--c-text-2);
}

.ae__rank-note {
  margin-top: 10px;
  padding: 8px 12px;
  background: var(--c-primary-050);
  border: 1px dashed var(--c-primary-light);
  border-radius: var(--r-md);
  font-size: 12px;
  color: var(--c-text-2);
}

.ae__pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 10px;
}

.ae__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.ae__chip {
  padding: 4px 10px;
  background: #eef5fd;
  border-radius: 12px;
  font-size: 12px;
  color: #3478d4;
}

.ae__mini {
  padding: 10px 12px;
  background: var(--c-bg-fill);
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
}

.ae__mini-title {
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--c-text-1);
}

.ae__pairs {
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: 12px;
}

.ae__pairs--scroll {
  max-height: 220px;
  overflow-y: auto;
}

.ae__pairs li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 0;
  color: var(--c-text-1);
}

.ae__pairs li span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ae__pairs li b {
  flex: 0 0 auto;
  color: var(--text-title);
  font-variant-numeric: tabular-nums;
}

.ae__pairs-empty {
  color: var(--c-text-2);
  justify-content: center;
}

.ae__notice {
  padding: 12px 16px;
  background: #fffaf1;
  border-left: 3px solid #d48a17;
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.75;
  color: #775019;
}

.ae__notice-title {
  margin-bottom: 4px;
  font-weight: 600;
}

.ae__notice p {
  margin: 0;
}

.ae__trace-head {
  margin-bottom: 10px;
  font-size: 12px;
  color: var(--c-text-2);
  word-break: break-all;
}

.ae__trace-metrics {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}

.ae__metric {
  padding: 10px 12px;
  background: var(--c-primary-050);
  border: 1px dashed var(--c-primary-light);
  border-radius: var(--r-md);
  text-align: center;
}

.ae__metric-v {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-title);
}

.ae__metric-l {
  margin-top: 2px;
  font-size: 12px;
  color: var(--c-text-2);
}

@media (max-width: 1100px) {
  .ae__kpis {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .ae__two,
  .ae__three {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 800px) {
  .ae__three {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 700px) {
  .ae__kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .ae__trace-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .ae__kpis {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
