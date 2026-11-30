<script setup lang="ts">
import type { EfficiencyConfig } from '../api'
// 当前核算配置和加载状态。
const props = defineProps<{ config?: EfficiencyConfig; loading: boolean }>()
</script>
<template>
  <section class="panel" v-loading="props.loading">
    <h2>核算参数</h2><p>当前生效配置，修改后不回溯历史数据</p>
    <template v-if="props.config">
      <div class="summary">
        <el-tag effect="plain">默认系数 {{ props.config.default_multiplier }} x</el-tag>
        <el-tag effect="plain">最低耗时 {{ props.config.min_elapsed_ms }} ms</el-tag>
        <el-tag effect="plain">单次封顶 {{ props.config.max_saved_hours }} h</el-tag>
        <el-tag effect="plain">默认单价 ¥{{ props.config.labor_rate.default_hourly_rate }}/h</el-tag>
      </div>
      <div class="config-grid">
        <div><h3>折算系数 · 分析类型</h3><div class="config-list"><div v-for="(value, key) in props.config.multipliers.by_intent" :key="key"><span>{{ key }}</span><b>{{ value }} x</b></div></div></div>
        <div><h3>工时单价 · 分析类型</h3><div class="config-list"><div v-for="(value, key) in props.config.labor_rate.rates" :key="key"><span>{{ key }}</span><b>¥{{ value }}</b></div></div></div>
        <div><h3>折算系数 · 技能</h3><div class="config-list"><div v-for="(value, key) in props.config.multipliers.by_skill" :key="key"><span>{{ key }}</span><b>{{ value }} x</b></div></div></div>
      </div>
    </template>
    <el-empty v-else :image-size="70" />
  </section>
</template>
<style scoped lang="scss">
.panel { padding: var(--spac-sm); border: 1px solid var(--el-border-color-lighter); border-radius: 6px; background: #fff; }
h2 { margin: 0; font-size: 1.05rem; } p { margin: .25rem 0 .75rem; color: var(--el-text-color-secondary); font-size: .8rem; }
.summary { display: flex; flex-wrap: wrap; gap: .5rem; margin-bottom: 1rem; }
.config-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 3rem; }
h3 { margin: 0 0 .5rem; font-size: .88rem; }
.config-list { max-height: 17rem; overflow: auto; }
.config-list div { display: flex; justify-content: space-between; gap: 1rem; padding: .45rem .2rem; border-bottom: 1px solid var(--el-border-color-extra-light); font-size: .8rem; }
.config-list span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .config-list b { color: #3478d4; white-space: nowrap; }
@media (max-width: 800px) { .config-grid { grid-template-columns: 1fr; } }
</style>
