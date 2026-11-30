<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Bar1 from '@/components/charts/Bar1.vue'
import { getUsageDaily, getUsageSummary } from '../api'

const { t } = useI18n()

// 近 30 天汇总（初始用零值，避免渲染前访问字段报错）。
const summary = ref<any>({ totals: { request_count: 0, total_tokens: 0, cost: { total_cost: 0 } }, top_users: [] })
// 近 30 天日趋势明细。
const dailyRows = ref<any[]>([])
// 概览加载状态。
const loading = ref(false)
// 趋势图当前指标：cost / token / req。
const trendMode = ref('cost')

// 趋势图指标选项。
const trendModes = computed(() => [
  { label: t('AgentCenter.mode_cost'), value: 'cost' },
  { label: 'Token', value: 'token' },
  { label: t('AgentCenter.requests'), value: 'req' },
])

// 加载概览数据：汇总 + 日趋势，两段相互独立。
// 注：原“今日配额水位”卡片依赖 `/api/usage/quota`，长城后端没有该路由，已删除。
const loadOverview = async () => {
  loading.value = true
  try {
    const summaryRes = await getUsageSummary({})
    summary.value = summaryRes.data
  } catch (error) {
    console.error('加载汇总失败:', error)
  }
  try {
    const dailyRes = await getUsageDaily({})
    dailyRows.value = dailyRes.data
  } catch (error) {
    console.error('加载趋势失败:', error)
  }
  loading.value = false
}

// 趋势图数据：按当前指标映射。
const trendChartData = computed(() => ({
  option: {},
  data: dailyRows.value.map((row) => {
    if (trendMode.value === 'token') return { value: row.total_tokens, name: row.stat_date, unit: 'token' }
    if (trendMode.value === 'req') return { value: row.request_count, name: row.stat_date, unit: t('AgentCenter.unit_count') }
    return { value: row.cost.total_cost, name: row.stat_date, unit: t('AgentCenter.unit_yuan') }
  }),
}))

// Top 用户列表（按 token 占比计算进度）。
const topUsers = computed(() => {
  const list = summary.value.top_users
  if (!list.length) return []
  const max = list[0].total_tokens
  return list.map((user: any) => ({
    ...user,
    percent: Math.round((user.total_tokens / max) * 100),
  }))
})

onMounted(() => {
  loadOverview()
})
</script>

<template>
  <div class="overview" v-loading="loading">
    <!-- 近 30 天汇总 -->
    <section class="summary-grid">
      <div class="stat-card">
        <span class="stat-label">{{ t('AgentCenter.request_count') }}</span>
        <span class="stat-value">{{ summary.totals.request_count }}</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">{{ t('AgentCenter.total_tokens') }}</span>
        <span class="stat-value">{{ summary.totals.total_tokens.toLocaleString() }}</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">{{ t('AgentCenter.total_cost') }}</span>
        <span class="stat-value">
          {{ summary.pricing_configured === false ? '—' : `¥ ${summary.totals.cost.total_cost.toFixed(2)}` }}
        </span>
        <span v-if="summary.pricing_configured === false" class="stat-hint">未配置单价，费用不可计算</span>
      </div>
    </section>

    <!-- Top 用户 -->
    <section class="card">
      <h3 class="card-title">{{ t('AgentCenter.top_users') }}</h3>
      <div class="top-user" v-for="user in topUsers" :key="user.user_id ?? user.username">
        <span class="top-user-name">{{ user.username }}</span>
        <el-progress :percentage="user.percent" :stroke-width="8" :show-text="false" class="top-user-bar" />
        <span class="top-user-value">{{ user.total_tokens.toLocaleString() }}<template v-if="summary.pricing_configured !== false"> · ¥ {{ user.cost.total_cost.toFixed(2) }}</template></span>
      </div>
    </section>

    <!-- 近 30 天趋势 -->
    <section class="card">
      <div class="trend-head">
        <h3 class="card-title">{{ t('AgentCenter.trend_title') }}</h3>
        <el-radio-group v-model="trendMode" size="small">
          <el-radio-button v-for="mode in trendModes" :key="mode.value" :value="mode.value">{{ mode.label }}</el-radio-button>
        </el-radio-group>
      </div>
      <Bar1 :custom-data="trendChartData" height="320px" />
    </section>
  </div>
</template>

<style scoped lang="scss">
.overview {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
}

.card {
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  background: var(--bg-white);
  padding: var(--spac-base);
}

.card-title {
  margin: 0 0 var(--spac-base);
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--text-title);
}

.quota-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: var(--spac-xs);
  font-size: var(--text-sm);
}

.quota-label {
  color: var(--text-secondary);
}

.quota-value {
  color: var(--text-color);

  &.warn {
    color: var(--orange-color);
  }
}

.quota-tip {
  margin-top: var(--spac-xs);
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--spac-sm);
}

.stat-card {
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  background: var(--bg-white);
  padding: var(--spac-base);
  display: flex;
  flex-direction: column;
  gap: var(--spac-xs);
}

.stat-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.stat-value {
  font-size: var(--text-2xl);
  font-weight: 600;
  color: var(--text-title);
}

.top-user {
  display: flex;
  align-items: center;
  gap: var(--spac-sm);
  margin-bottom: var(--spac-sm);

  &:last-child {
    margin-bottom: 0;
  }
}

.top-user-name {
  width: 8rem;
  flex: 0 0 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-sm);
  color: var(--text-color);
}

.top-user-bar {
  flex: 1;
}

.top-user-value {
  flex: 0 0 auto;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.trend-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--spac-sm);
  margin-bottom: var(--spac-base);

  .card-title {
    margin: 0;
  }
}

@media (max-width: 760px) {
  .summary-grid {
    grid-template-columns: 1fr;
  }
}
</style>
