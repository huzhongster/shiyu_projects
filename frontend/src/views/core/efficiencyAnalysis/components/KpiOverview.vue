<script setup lang="ts">
import {computed} from 'vue'
import type {EfficiencySummary} from '../api'

// 总览指标数据。
const props = defineProps<{ summary: EfficiencySummary }>()

// 兜底值：接口未返回 / 首屏未加载完时也不能让整个页面渲染失败。
const EMPTY_SUMMARY: EfficiencySummary = {
  total_events: 0,
  total_ai_elapsed_ms: 0,
  total_ai_hours: 0,
  total_saved_hours: 0,
  total_saved_value: 0,
  avg_multiplier: 0,
  currency: 'CNY',
}
const s = computed<EfficiencySummary>(() => props.summary || EMPTY_SUMMARY)

// 页面 KPI 卡片配置。
const cards = computed(() => [
  {label: 'AI 协作次数', value: s.value.total_events, unit: '次', note: '计入总量的有效事件', tone: 'blue'},
  {
    label: 'AI 实际耗时',
    value: s.value.total_ai_hours.toFixed(2),
    unit: '小时',
    note: `${(s.value.total_ai_elapsed_ms / 60000).toFixed(0)} 分钟`,
    tone: 'cyan'
  },
  {
    label: '等效节省工时',
    value: s.value.total_saved_hours.toFixed(2),
    unit: '小时',
    note: '按核算系数折算',
    tone: 'green'
  },
  {
    label: '节省价值',
    value: s.value.total_saved_value.toLocaleString('zh-CN', {maximumFractionDigits: 2}),
    unit: '元',
    note: s.value.currency,
    tone: 'amber'
  },
  {
    label: '平均折算系数',
    value: s.value.avg_multiplier.toFixed(2),
    unit: '倍',
    note: '节省工时 / AI 耗时',
    tone: 'violet'
  },
])
</script>

<template>
  <section class="kpi-grid">
    <article v-for="item in cards" :key="item.label" class="kpi-card" :class="item.tone">
      <div class="label"><i/>{{ item.label }}</div>
      <div class="value">{{ item.value }} <small>{{ item.unit }}</small></div>
      <div class="note">{{ item.note }}</div>
    </article>
  </section>
</template>

<style scoped lang="scss">
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: var(--spac-sm);
}

.kpi-card {
  min-width: 0;
  padding: var(--spac-sm);
  border: 1px solid var(--el-border-color-lighter);
  border-top: 3px solid var(--tone);
  border-radius: 6px;
  background: #fff;
  box-shadow: 0 2px 10px rgb(23 32 51 / 4%);
}

.label {
  display: flex;
  align-items: center;
  gap: .5rem;
  color: var(--el-text-color-secondary);
  font-size: .85rem;
}

.label i {
  width: .5rem;
  height: .5rem;
  border-radius: 50%;
  background: var(--tone);
}

.value {
  overflow-wrap: anywhere;
  color: #172033;
  font-size: 1.65rem;
  font-weight: 700;
}

.value small {
  color: var(--el-text-color-secondary);
  font-size: .8rem;
  font-weight: 500;
}

.note {
  color: var(--el-text-color-placeholder);
  font-size: .75rem;
}

.blue {
  --tone: #3478d4;
}

.cyan {
  --tone: #1597a5;
}

.green {
  --tone: #27966b;
}

.amber {
  --tone: #d48a17;
}

.violet {
  --tone: #7656b5;
}

@media (max-width: 1100px) {
  .kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .kpi-grid {
    grid-template-columns: 1fr;
  }
}
</style>
