<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import DataTable from '@/components/DataTable.vue'
import type { DataTableColumn } from '@/components/DataTable.vue'
import BarLine1 from '@/components/charts/BarLine1.vue'
import {
  getUsageDaily,
  getUsageMonthly,
  getUsageWeekly,
} from '../api'

const { t } = useI18n()

// 统计粒度：day / week / month。
const granularity = ref('day')
// 日期范围（起止日期）。
const dateRange = ref<any>(null)
// 明细行数据（周期已归一化为 period 字段）。
const rows = ref<any[]>([])
// 列表加载状态。
const loading = ref(false)

// 明细表格列定义。
const tableColumns = computed<DataTableColumn[]>(() => [
  { prop: 'period', label: t('AgentCenter.period'), minWidth: 12 },
  { prop: 'request_count', label: t('AgentCenter.requests'), width: 9 },
  { label: t('AgentCenter.success_fail'), minWidth: 11, render: (_c, row) => `${row.success_count} / ${row.error_count}` },
  { prop: 'llm_call_count', label: t('AgentCenter.llm_calls'), width: 9 },
  { label: t('AgentCenter.input_tokens'), minWidth: 11, render: (_c, row) => row.prompt_tokens.toLocaleString() },
  { label: t('AgentCenter.output_tokens'), minWidth: 11, render: (_c, row) => row.completion_tokens.toLocaleString() },
  { prop: 'cache_hit_tokens', label: t('AgentCenter.cache_hit'), minWidth: 10 },
  { prop: 'total_tokens', label: t('AgentCenter.total_tokens'), minWidth: 11 },
  { label: t('AgentCenter.cost'), minWidth: 10, render: (_c, row) => (row.pricing_configured === false ? '—' : row.cost.total_cost.toFixed(4)) },
])

// 明细柱线图数据：柱为请求数、线为费用。
const detailChartData = computed(() => ({
  option: {},
  data: rows.value.map((row) => ({
    label: row.period,
    req: row.request_count,
    cost: row.cost.total_cost,
  })),
}))

// 按当前粒度请求明细；每日接口返回 stat_date，其余返回 period，统一归一化为 period。
const loadDetail = async () => {
  loading.value = true
  try {
    const [start, end] = dateRange.value || []
    let res
    if (granularity.value === 'week') {
      res = await getUsageWeekly({ start_date: start, end_date: end })
    } else if (granularity.value === 'month') {
      res = await getUsageMonthly({ start_date: start, end_date: end })
    } else {
      res = await getUsageDaily({ start_date: start, end_date: end })
    }
    rows.value = res.data.map((row: any) => ({
      ...row,
      period: row.stat_date || row.period,
    }))
  } catch (error: any) {
    ElMessage.error(error?.msg || t('error.load_failed'))
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadDetail()
})
</script>

<template>
  <div class="usage-detail">
    <!-- 筛选工具栏 -->
    <div class="toolbar">
      <el-radio-group v-model="granularity" class="" @change="loadDetail">
        <el-radio-button value="day">{{ t('AgentCenter.by_day') }}</el-radio-button>
        <el-radio-button value="week">{{ t('AgentCenter.by_week') }}</el-radio-button>
        <el-radio-button value="month">{{ t('AgentCenter.by_month') }}</el-radio-button>
      </el-radio-group>
      <el-date-picker
        v-model="dateRange"
        type="daterange"
        value-format="YYYY-MM-DD"
        :start-placeholder="t('common.start_date')"
        :end-placeholder="t('common.end_date')"
        class="filter-date"
      />
      <el-button type="primary" :icon="Search" @click="loadDetail">{{ t('common.search') }}</el-button>
    </div>

    <!-- 柱线图：请求数 + 费用 -->
    <div class="detail-chart">
      <BarLine1 :custom-data="detailChartData" custim-bar-key="req" custim-line-key="cost" />
    </div>

    <!-- 明细表格 -->
    <DataTable :loading="loading" :data="rows" :columns="tableColumns" />
  </div>
</template>

<style scoped lang="scss">
:deep(.filter-date) {
  width: 20rem;
  flex-grow: 0;
}
.usage-detail {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
}

.detail-chart {
  height: 320px;
  flex: 0 0 auto;
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  background: var(--bg-white);
  padding: var(--spac-base);

  :deep(.chart-box) {
    height: 100%;
  }
}
</style>
