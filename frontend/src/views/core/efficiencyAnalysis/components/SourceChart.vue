<script setup lang="ts">
import { computed } from 'vue'
import PieRing1 from '@/components/charts/PieRing1.vue'
import type { EfficiencyDimension } from '../api'

// 来源构成数据。
const props = defineProps<{ data: EfficiencyDimension[]; loading: boolean }>()
// 转换为环形图数据。
const chartData = computed(() => ({ option: { showPercent: true }, data: props.data.map(item => ({ name: item.dimension_value, value: item.saved_hours, unit: '小时' })) }))
</script>

<template>
  <section class="panel" v-loading="props.loading">
    <h2>来源构成（source）</h2><p>人效事件产生渠道占比（按节省工时）</p>
    <div v-if="props.data.length" class="chart"><PieRing1 :custom-data="chartData" :colors="['#3478d4', '#1597a5', '#d48a17', '#7656b5']" /></div>
    <el-empty v-else :image-size="70" />
  </section>
</template>

<style scoped lang="scss">
.panel { min-height: 19rem; padding: var(--spac-sm); border: 1px solid var(--el-border-color-lighter); border-radius: 6px; background: #fff; }
h2 { margin: 0; font-size: 1.05rem; } p { margin: .25rem 0 .5rem; color: var(--el-text-color-secondary); font-size: .8rem; }
.chart { height: 15rem; }
</style>
