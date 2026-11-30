<script setup lang="ts">
/**
 * 帕累托：柱=停机时长（h），线=累计占比（右轴 %）。
 *
 * 维度说明（切换时结论完全不同，标题必须跟着变）：
 *
 * - `byCode`（报警码）→ 「哪一类故障最费时间」← 改善动作的主要入口
 * - `byGroup`（MAC/MET/MAN/MAT/PWR…）→ 「是设备、方法还是人」，7 大类，配固定色
 * - `byStation`（工位）→ 4 个工位，平均值附近没差异时不要硬找瓶颈
 * - `bySeverity`（严重度）→ 与图片口径分开，这里按声明分级
 * - `byHour`（小时段）→ **不是帕累托**：它是按 0..23 点顺序排的，`cumulative`
 *   只是「到该时刻为止的累计占比」，所以这一维不画累计线，避免被当成 80/20
 *   的拐点读。
 */
import { computed, ref } from 'vue'
import HxChart from '@/components/ui/HxChart.vue'
import type { DtPareto, DtParetoRow } from '@/api/production'
import { GROUP_COLORS, PALETTE, durationText, numberText, ratioText } from '@/config/production'

const props = defineProps<{
  pareto: DtPareto | null
  loading?: boolean
  emptyText?: string
}>()

type Dim = 'byCode' | 'byGroup' | 'byStation' | 'bySeverity' | 'byHour'

const DIMS: Array<{ value: Dim; label: string; hint: string }> = [
  { value: 'byCode', label: '报警码', hint: '哪一类故障最费时间（改善入口）' },
  { value: 'byGroup', label: '大类', hint: '设备 / 方法 / 人员 / 物料 / 动力…' },
  { value: 'byStation', label: '工位', hint: '四个工位横向对比' },
  { value: 'bySeverity', label: '严重度', hint: '按声明分级' },
  { value: 'byHour', label: '小时段', hint: '一天里什么时候最容易停' },
]

const dim = ref<Dim>('byCode')

const current = computed<DtParetoRow[]>(() => {
  const source = props.pareto
  if (!source) return []
  return (source[dim.value] || []) as DtParetoRow[]
})

const meta = computed(() => DIMS.find((item) => item.value === dim.value)!)
const showCumulative = computed(() => dim.value !== 'byHour')

const colorOf = (row: DtParetoRow, index: number) => {
  if (dim.value === 'byGroup') return GROUP_COLORS[row.key] || '#6b8e9f'
  return PALETTE[index % PALETTE.length]
}

const option = computed(() => ({
  grid: { top: 34, right: 14, bottom: dim.value === 'byCode' || dim.value === 'byHour' ? 34 : 12, left: 8, containLabel: true },
  tooltip: {
    trigger: 'axis',
    axisPointer: { type: 'shadow' },
    valueFormatter: (value: any) => (value == null ? '—' : String(value)),
  },
  legend: {
    top: 0,
    right: 0,
    itemWidth: 10,
    itemHeight: 10,
    textStyle: { fontSize: 11 },
    data: showCumulative.value ? ['停机时长', '累计占比 %'] : ['停机时长'],
  },
  xAxis: {
    type: 'category',
    data: current.value.map((row) => row.name || row.key),
    axisTick: { show: false },
    axisLabel: {
      fontSize: 10,
      color: '#6b7785',
      interval: 0,
      rotate: dim.value === 'byCode' || dim.value === 'byHour' ? 40 : 0,
      formatter: (value: string) => (value.length > 10 ? `${value.slice(0, 9)}…` : value),
    },
  },
  yAxis: [
    {
      type: 'value',
      name: 'h',
      nameTextStyle: { fontSize: 11, color: '#9aa4ad' },
      splitLine: { lineStyle: { color: '#eef2f7' } },
      axisLabel: { fontSize: 11, color: '#6b7785' },
    },
    {
      type: 'value',
      name: '%',
      min: 0,
      max: 100,
      show: showCumulative.value,
      nameTextStyle: { fontSize: 11, color: '#9aa4ad' },
      splitLine: { show: false },
      axisLabel: { fontSize: 11, color: '#6b7785' },
    },
  ],
  series: [
    {
      name: '停机时长',
      type: 'bar',
      barMaxWidth: 22,
      data: current.value.map((row, index) => ({
        value: Number(((row.sec || 0) / 3600).toFixed(2)),
        itemStyle: { color: colorOf(row, index), borderRadius: [2, 2, 0, 0] },
      })),
    },
    ...(showCumulative.value
      ? [
          {
            name: '累计占比 %',
            type: 'line',
            yAxisIndex: 1,
            smooth: true,
            symbolSize: 5,
            data: current.value.map((row) => Number(((row.cumulative || 0) * 100).toFixed(1))),
            lineStyle: { width: 2, color: '#2f6f9f' },
            itemStyle: { color: '#2f6f9f' },
            markLine: {
              silent: true,
              symbol: 'none',
              label: { formatter: '80%', fontSize: 10, color: '#8a959e' },
              lineStyle: { type: 'dashed', color: '#9aa4ad' },
              data: [{ yAxis: 80 }],
            },
          },
        ]
      : []),
  ],
}))

/** 前 3 名：图在窄屏上挤成一片时，这三行是唯一还读得出来的结论。 */
const top3 = computed(() => current.value.slice(0, 3))

const totalSec = computed(() => current.value.reduce((acc, row) => acc + (row.sec || 0), 0))
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>停机帕累托</h3>
        <p>{{ meta.hint }}<span v-if="!showCumulative">；小时段按 0→23 点排序，不是帕累托，故不画累计线</span></p>
      </div>
      <div class="prod-panel__actions">
        <el-radio-group v-model="dim" size="small">
          <el-radio-button v-for="item in DIMS" :key="item.value" :value="item.value">
            {{ item.label }}
          </el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <HxChart v-if="loading || current.length" :option="option" :height="268" :loading="loading" />
    <div v-else class="prod-empty">{{ emptyText || '所选窗口内没有停机事件' }}</div>

    <ul v-if="current.length" class="pt-top">
      <li v-for="(row, index) in top3" :key="row.key" class="pt-top__row">
        <span class="pt-top__rank mono">#{{ index + 1 }}</span>
        <span class="pt-top__name">{{ row.name || row.key }}</span>
        <span class="pt-top__sec mono">{{ durationText(row.sec) }}</span>
        <span class="pt-top__share mono muted">
          {{ ratioText(totalSec > 0 ? row.sec / totalSec : null) }} · {{ numberText(row.events) }} 次
        </span>
      </li>
    </ul>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.pt-top {
  margin: 10px 0 0;
  padding: 8px 0 0;
  border-top: 1px dashed #e6ebf1;
  list-style: none;
}

.pt-top__row {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 8px;
  padding: 3px 0;
  font-size: 12px;
}

.pt-top__rank {
  color: #9aa4ad;
  font-size: 11px;
}

.pt-top__name {
  overflow: hidden;
  color: #1f2d3d;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pt-top__share {
  font-size: 11px;
}
</style>
