<script setup lang="ts">
/**
 * 日趋势：计划量 / 已生产数（柱）+ 达成率（右轴折线）。
 *
 * 两个易错点：
 *
 * 1. 后端 `attainment` 在当天计划量为 0 时是 `null`（没排产 ≠ 达成 0%）。
 *    这里必须把它转成 `null` 交给 echarts，并关掉 `connectNulls`，
 *    否则折线会跨过停工日连成一条假的水平线。
 * 2. 左右轴都要写死 `min/max` 之外的量纲名（包 / %），不然两条系列共用
 *    一个 tooltip 时用户不知道 95.6 是 95.6 包还是 95.6 %。
 */
import { computed } from 'vue'
import HxChart from '@/components/ui/HxChart.vue'
import type { PlanKpis, PlanTrendPoint } from '@/api/production'
import { numberText, ratioText } from '@/config/production'

const props = defineProps<{
  trend: PlanTrendPoint[]
  kpis?: PlanKpis | null
  loading?: boolean
}>()

/** `MM-DD`：后端给的是 `YYYY-MM-DD`，去掉年份省横向空间。 */
const days = computed(() => props.trend.map((item) => String(item.day || '').slice(5)))

/** 比率 → 百分数；`null` 原样保留，让折线断开。 */
const pct = (value: number | null | undefined) => (
  typeof value === 'number' ? Number((value * 100).toFixed(1)) : null
)

const option = computed(() => ({
  color: ['#c9d6e3', '#2f6f9f', '#e3792c'],
  grid: { top: 34, right: 12, bottom: 6, left: 8, containLabel: true },
  tooltip: {
    trigger: 'axis',
    axisPointer: { type: 'shadow' },
    valueFormatter: (value: any) => (value == null ? '—' : String(value)),
  },
  legend: { top: 0, right: 0, itemWidth: 10, itemHeight: 10, textStyle: { fontSize: 11 } },
  xAxis: {
    type: 'category',
    data: days.value,
    axisTick: { show: false },
    axisLabel: { fontSize: 11, color: '#6b7785' },
  },
  yAxis: [
    {
      type: 'value',
      name: '包',
      nameTextStyle: { fontSize: 11, color: '#9aa4ad' },
      splitLine: { lineStyle: { color: '#eef2f7' } },
      axisLabel: { fontSize: 11, color: '#6b7785' },
    },
    {
      type: 'value',
      name: '%',
      min: 0,
      max: 120,
      nameTextStyle: { fontSize: 11, color: '#9aa4ad' },
      splitLine: { show: false },
      axisLabel: { fontSize: 11, color: '#6b7785' },
    },
  ],
  series: [
    {
      name: '计划量',
      type: 'bar',
      barMaxWidth: 14,
      data: props.trend.map((item) => item.requiredQty ?? null),
      itemStyle: { borderRadius: [2, 2, 0, 0] },
    },
    {
      name: '已生产数',
      type: 'bar',
      barMaxWidth: 14,
      data: props.trend.map((item) => item.producedQty ?? item.goodQty ?? null),
      itemStyle: { borderRadius: [2, 2, 0, 0] },
    },
    {
      name: '达成率 %',
      type: 'line',
      yAxisIndex: 1,
      smooth: true,
      symbolSize: 5,
      connectNulls: false,
      data: props.trend.map((item) => pct(item.attainment)),
      lineStyle: { width: 2 },
      markLine: {
        silent: true,
        symbol: 'none',
        label: { formatter: '100%', fontSize: 10, color: '#8a959e' },
        lineStyle: { type: 'dashed', color: '#9aa4ad' },
        data: [{ yAxis: 100 }],
      },
    },
  ],
}))

/** 表尾汇总：整窗的良品 / 计划 / 欠产，避免用户自己数柱子。 */
const summary = computed(() => {
  const k = props.kpis?.attainment
  if (k) {
    return {
      required: numberText(k.requiredQty),
      produced: numberText(k.producedQty),
      good: numberText(k.goodQty),
      ng: numberText(k.ngQty),
      ratio: ratioText(k.value),
    }
  }
  let required = 0
  let produced = 0
  let good = 0
  let ng = 0
  props.trend.forEach((item) => {
    required += item.requiredQty || 0
    produced += item.producedQty || 0
    good += item.goodQty || 0
    ng += item.ngQty || 0
  })
  return {
    required: numberText(required),
    produced: numberText(produced),
    good: numberText(good),
    ng: numberText(ng),
    ratio: ratioText(required > 0 ? produced / required : null),
  }
})
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>日达成趋势</h3>
        <p>柱=每日计划量与已生产数，线=当日达成率（`null` 断开表示当日无排产）</p>
      </div>
      <div class="prod-panel__actions muted">
        <template v-if="loading">—</template>
        <template v-else>
          合计 已生产 {{ summary.produced }} / 计划 {{ summary.required }} · Pack 良品 {{ summary.good }} · NG {{ summary.ng }} ·
          达成 {{ summary.ratio }}
        </template>
      </div>
    </div>
    <!--
      加载中也要渲染图表容器，否则「正在加载」会渲染成空态条：「所选窗口内没有工单日数据」。
      v-else 取反即「不在加载且没数据」，空态只在真正查完空的时候出现。
    -->
    <HxChart v-if="loading || trend.length" :option="option" :height="260" :loading="loading" />
    <div v-else class="prod-empty">所选窗口内没有工单日数据</div>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;
</style>
