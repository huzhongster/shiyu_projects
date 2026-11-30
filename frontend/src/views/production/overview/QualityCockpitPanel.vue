<script setup lang="ts">
/**
 * 驾驶舱「质量运营」区：四个质量域摘要 + EOL 日趋势 + NG 测试项 Top10。
 *
 * 质量接口的空窗口是结论，不是 0；页面只在有数据时画图和算比例，
 * 否则显示「窗口内无记录」。
 */
import { computed } from 'vue'
import type { EolQuality, QualityOpsOverview } from '@/api/qualityOps'
import { numberText, ratioText } from '@/config/production'
import HxChart from '@/components/ui/HxChart.vue'

const props = defineProps<{
  quality: QualityOpsOverview | null
  eol: EolQuality | null
  qualityLoading?: boolean
  eolLoading?: boolean
}>()

const qualityEmpty = computed(() => !!props.quality?.quality?.empty)
const eolEmpty = computed(() => !!props.eol?.quality?.empty || !props.eol?.trend?.length)

const eolTrendOption = computed(() => {
  const rows = props.eol?.trend || []
  const pct = (value: number | null | undefined) => (
    typeof value === 'number' ? Number((value * 100).toFixed(1)) : null
  )
  return {
    color: ['#c9d6e3', '#2f6f9f', '#e3792c'],
    grid: { top: 36, right: 14, bottom: 6, left: 8, containLabel: true },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      valueFormatter: (value: any) => (value == null ? '—' : String(value)),
    },
    legend: { top: 0, right: 0, itemWidth: 10, itemHeight: 10, textStyle: { fontSize: 11 } },
    xAxis: {
      type: 'category',
      data: rows.map((item) => String(item.date || '').slice(5)),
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
        name: 'EOL 包数',
        type: 'bar',
        barMaxWidth: 16,
        data: rows.map((item) => item.packs ?? null),
        itemStyle: { borderRadius: [2, 2, 0, 0] },
      },
      {
        name: '首测 FPY',
        type: 'line',
        yAxisIndex: 1,
        connectNulls: false,
        data: rows.map((item) => pct(item.fpy)),
        symbolSize: 5,
      },
      {
        name: '最终良率',
        type: 'line',
        yAxisIndex: 1,
        connectNulls: false,
        data: rows.map((item) => pct(item.finalYield)),
        symbolSize: 5,
      },
    ],
  }
})

const domains = computed(() => [
  {
    key: 'eol',
    title: 'EOL 终检',
    rows: [
      ['首测 FPY', ratioText(props.quality?.eol.fpy)],
      ['最终良率', ratioText(props.quality?.eol.finalYield)],
      ['复测率', ratioText(props.quality?.eol.retestRate)],
    ],
  },
  {
    key: 'screw',
    title: '拧紧质量',
    rows: [
      ['点首测', ratioText(props.quality?.screw.pointFirstPass)],
      ['包首测', ratioText(props.quality?.screw.packFirstPass)],
      ['首测 NG 包', numberText(props.quality?.screw.firstNgPacks)],
    ],
  },
  {
    key: 'welding',
    title: '焊接质量',
    rows: [
      ['焊点 NG 率', ratioText(props.quality?.welding.pointNgRate)],
      ['NG 包率', ratioText(props.quality?.welding.finalNgPackRate)],
      ['NG 包数', numberText(props.quality?.welding.finalNgPacks)],
    ],
  },
  {
    key: 'glue',
    title: '涂胶窗口',
    rows: [
      ['NG 率', ratioText(props.quality?.glue.ngRate)],
      ['涂胶包数', numberText(props.quality?.glue.packs)],
      ['规格限', props.quality?.glue.specMismatch ? '可能错配' : '正常'],
    ],
  },
])
</script>

<template>
  <div class="cockpit-quality">
    <el-alert
      v-if="qualityEmpty && !qualityLoading"
      class="cockpit-quality__alert"
      type="info"
      :closable="false"
      show-icon
      title="质量窗口内没有 EOL / 拧紧记录"
      description="页面不把空窗口显示成 0 不良；可切换更长周期，或检查质量数据源。"
    />
    <el-alert
      v-if="quality?.glue?.specMismatch"
      class="cockpit-quality__alert"
      type="warning"
      :closable="false"
      show-icon
      title="涂胶规格限可能错配"
      description="大量 OK 涂胶记录落在当前规格限之外，请到质量运营页检查规格限配置。"
    />

    <div class="cockpit-quality__domains">
      <article v-for="domain in domains" :key="domain.key" class="cockpit-quality__domain">
        <h4>{{ domain.title }}</h4>
        <dl>
          <div v-for="row in domain.rows" :key="row[0]">
            <dt>{{ row[0] }}</dt>
            <dd>{{ row[1] }}</dd>
          </div>
        </dl>
      </article>
    </div>

    <div class="cockpit-quality__grid">
      <section class="prod-panel">
        <div class="prod-panel__head">
          <div>
            <h3>EOL 日趋势</h3>
            <p>柱=EOL 包数，线=首测 FPY / 最终良率；空值断线，不连成假水平线</p>
          </div>
        </div>
        <HxChart v-if="eolLoading || !eolEmpty" :option="eolTrendOption" :height="240" :loading="!!eolLoading" />
        <el-empty
          v-else
          :image-size="54"
          description="该窗口内没有 EOL 测试记录"
        />
      </section>

      <section class="prod-panel">
        <div class="prod-panel__head">
          <div>
            <h3>NG 测试项 Top10</h3>
            <p>按 EOL 失败程序聚合，用于定位最值得先改的测试项</p>
          </div>
          <span class="muted">{{ eol?.ngByProgram?.length ?? '—' }} 项</span>
        </div>
        <el-table
          v-if="eol?.ngByProgram?.length"
          :data="eol.ngByProgram.slice(0, 10)"
          size="small"
          max-height="280"
          empty-text="暂无 NG 测试项"
        >
          <el-table-column prop="program" label="程序" min-width="100" show-overflow-tooltip />
          <el-table-column prop="description" label="描述" min-width="140" show-overflow-tooltip />
          <el-table-column prop="count" label="NG 次数" width="84" align="right" />
          <el-table-column prop="packs" label="涉及包" width="76" align="right" />
        </el-table>
        <el-empty
          v-else
          :image-size="54"
          :description="eolLoading ? '正在读取 NG 测试项…' : '当前窗口没有 NG 测试项'"
        />
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cockpit-quality {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.cockpit-quality__alert {
  margin: 0;
}

.cockpit-quality__domains {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  min-width: 0;
}

.cockpit-quality__domain {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid #e6edf5;
  border-radius: 7px;
  background: #fbfdff;

  h4 {
    margin: 0 0 7px;
    color: #334252;
    font-size: 13px;
    font-weight: 600;
  }

  dl {
    display: flex;
    flex-direction: column;
    gap: 5px;
    margin: 0;
  }

  dl div {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 8px;
  }

  dt {
    color: #8a96a3;
    font-size: 11px;
    white-space: nowrap;
  }

  dd {
    margin: 0;
    color: #1f2d3d;
    font-family: var(--font-num, monospace);
    font-size: 13px;
    font-weight: 600;
    text-align: right;
  }
}

.cockpit-quality__grid {
  display: grid;
  grid-template-columns: minmax(0, 3fr) minmax(340px, 2fr);
  gap: 12px;
  min-width: 0;
}

@media (max-width: 1100px) {
  .cockpit-quality__domains {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .cockpit-quality__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
