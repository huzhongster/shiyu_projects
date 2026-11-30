<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { dayjs, ElMessage } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import KpiOverview from './components/KpiOverview.vue'
import TrendChart from './components/TrendChart.vue'
import DimensionBar from './components/DimensionBar.vue'
import SourceChart from './components/SourceChart.vue'
import UserRanking from './components/UserRanking.vue'
import RecordsTable from './components/RecordsTable.vue'
import AccountingConfig from './components/AccountingConfig.vue'
import {
  getEfficiencyBySource,
  getEfficiencyByUser,
  getEfficiencyConfig,
  getEfficiencyOverview,
  getEfficiencyTimeline,
  type EfficiencyConfig,
  type EfficiencyDimension,
  type EfficiencySummary,
  type TimelineItem,
  type UserEfficiency,
} from './api'

// 页面默认查询最近 30 天。
const dateRange = ref([
  dayjs().subtract(29, 'day').format('YYYY-MM-DD'),
  dayjs().format('YYYY-MM-DD'),
])
// 页面和分模块加载状态。
const loading = ref(false)
const timelineLoading = ref(false)
// 当前趋势粒度。
const granularity = ref('day')
// 接口返回的统计范围及启用状态。
const startDate = ref(dateRange.value[0])
const endDate = ref(dateRange.value[1])
const enabled = ref(false)
// 首屏各模块数据。
const summary = ref<EfficiencySummary>({
  total_events: 0,
  total_ai_elapsed_ms: 0,
  total_ai_hours: 0,
  total_saved_hours: 0,
  total_saved_value: 0,
  avg_multiplier: 0,
  currency: 'CNY',
})
const timeline = ref<TimelineItem[]>([])
const byIntent = ref<EfficiencyDimension[]>([])
const bySkill = ref<EfficiencyDimension[]>([])
const bySource = ref<EfficiencyDimension[]>([])
const byUser = ref<UserEfficiency[]>([])
const config = ref<EfficiencyConfig>()
const userForbidden = ref(false)

// 生成当前日期范围的接口参数。
const getDateParams = () => ({
  start_date: dateRange.value[0],
  end_date: dateRange.value[1],
})

// 加载总览、来源、配置、趋势及管理员排行。
const loadDashboard = async () => {
  loading.value = true
  userForbidden.value = false
  const params = getDateParams()
  try {
    const [overviewRes, sourceRes, configRes, timelineRes] = await Promise.all([
      getEfficiencyOverview({ ...params, top: 10 }),
      getEfficiencyBySource({ ...params, limit: 10 }),
      getEfficiencyConfig(),
      getEfficiencyTimeline({ ...params, granularity: granularity.value }),
    ])
    summary.value = overviewRes.data.summary
    byIntent.value = overviewRes.data.by_intent
    bySkill.value = overviewRes.data.by_skill
    bySource.value = sourceRes.data
    enabled.value = configRes.enabled
    config.value = configRes.enabled ? configRes.data : undefined
    timeline.value = timelineRes.data
    startDate.value = overviewRes.start_date
    endDate.value = overviewRes.end_date
    try {
      const userRes = await getEfficiencyByUser({ ...params, limit: 10 })
      byUser.value = userRes.data
    } catch (error: any) {
      byUser.value = []
      userForbidden.value = error.response?.status === 403
    }
  } finally {
    loading.value = false
  }
}

// 单独切换趋势粒度，避免整页重新加载。
const changeGranularity = async (value: string) => {
  granularity.value = value
  timelineLoading.value = true
  try {
    const res = await getEfficiencyTimeline({ ...getDateParams(), granularity: value })
    timeline.value = res.data
  } finally {
    timelineLoading.value = false
  }
}

// 同步日期选择组件值。
const updateDateRange = (value: string[]) => {
  dateRange.value = value
}

onMounted(() => void loadDashboard())
</script>

<template>
  <main class="efficiency-page">
    <section class="filter-bar">
      <el-date-picker
        :model-value="dateRange"
        type="daterange"
        value-format="YYYY-MM-DD"
        range-separator="至"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
        :clearable="false"
        @update:model-value="updateDateRange"
        style="flex: none;"
      />
      <el-button type="primary" :icon="Search" :loading="loading" @click="loadDashboard">查询</el-button>
      <div style="margin-left: auto" >
        <el-tag :type="enabled ? 'success' : 'info'" effect="plain" style="margin-right: 10px">{{ enabled ? '已启用' : '未启用' }}</el-tag>
        <el-button :icon="Refresh" title="刷新" @click="loadDashboard" />
      </div>
    </section>
    <div class="page-content">
      <KpiOverview :summary="summary" />
      <TrendChart :data="timeline" :granularity="granularity" :loading="timelineLoading" @update:granularity="changeGranularity" />
      <div class="two-columns">
        <DimensionBar
          title="分析类型分布（intent）"
          hint="按等效节省工时排序 · 主记录口径"
          :data="byIntent"
          :loading="loading"
        />
        <DimensionBar
          title="技能分布（skill）"
          hint="技能调用明细，仅用于下钻定位价值来源"
          :data="bySkill"
          :loading="loading"
          color="#1597a5"
        />
      </div>
      <div class="two-columns">
        <SourceChart :data="bySource" :loading="loading" />
        <UserRanking :data="byUser" :loading="loading" :forbidden="userForbidden" />
      </div>
      <RecordsTable :start-date="startDate" :end-date="endDate" />
      <AccountingConfig :config="config" :loading="loading" />
      <aside class="notice">
        <strong>口径说明：</strong>等效节省工时 = AI 实际耗时（小时）× 折算系数；节省价值 = 等效节省工时 × 工时单价。
        去重开启时，会话和报告作为主记录计入总量，其内部技能调用仅作下钻维度，不可与总量相加。
      </aside>
    </div>
  </main>
</template>

<style scoped lang="scss">
.efficiency-page {
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #f4f7fb;
  overflow: hidden;
}

.filter-bar {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: var(--spac-sm);
  min-width: 0;
  padding: var(--spac-sm);
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: #fff;
}

.page-content {
  display: grid;
  /**
   * 这一条必须显式写：`overflow-y: auto` 让本元素成了滚动容器，而滚动容器里的
   * 隐式网格列按 `auto` 解析时会取「内容的最大宽度」，不是容器自己的宽度。
   * 明细表里 el-table 的列宽是写死的像素值，加起来 ~1568px，于是这一列被撑到
   * 1594px，所有直接子项（包括趋势图）都跟着拉到 1594px，再被 overflow-x: hidden
   * 悄悄裁掉 —— 表格右侧几列既看不见也滚不到。
   * 用 minmax(0, 1fr) 把列宽钉回容器宽度，宽表交给 DataTable 自己横向滚。
   */
  grid-template-columns: minmax(0, 1fr);
  flex: 1;
  gap: var(--spac-sm);
  width: 100%;
  min-width: 0;
  min-height: 0;
  margin: 0 auto;
  padding: var(--spac-sm);
  overflow-x: hidden;
  overflow-y: auto;
}

/**
 * dashboard.css 里的全局 `.panel` 带 `overflow-x: auto`，会把自己变成滚动容器。
 * 网格布局（grid/flex）在计算「自动行高」时，对滚动容器取到的是 0 贡献 ——
 * 于是直接挂在 .page-content 下的面板被压成只剩 padding（26px），
 * 明细表和核算参数的内容被裁在卡片里，页面底部看起来「没加载出来」。
 * 本页的面板都不需要横向滚动（宽表由 DataTable 自己滚），统一放开 overflow。
 * 注意：这条要写在页面上，因为滚动容器是全局 .panel 造成的，
 * 以后往这一页再加面板也会一起受到保护。
 */
.page-content > .panel {
  overflow: visible;
}

.two-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--spac-sm);
  min-width: 0;
}

.notice {
  padding: .85rem 1rem;
  border: 1px solid #f0d6a7;
  border-left: 3px solid #d48a17;
  border-radius: 5px;
  background: #fffaf1;
  color: #775019;
  font-size: .82rem;
  line-height: 1.7;
}

@media (max-width: 900px) {
  .filter-bar {
    flex-wrap: wrap;
  }

  .two-columns {
    grid-template-columns: 1fr;
  }
}
</style>
