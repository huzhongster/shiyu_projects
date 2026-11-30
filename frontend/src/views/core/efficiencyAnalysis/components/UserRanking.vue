<script setup lang="ts">
import type { UserEfficiency } from '../api'
// 用户排行数据和管理员权限状态。
const props = defineProps<{ data: UserEfficiency[]; loading: boolean; forbidden: boolean }>()
</script>
<template>
  <section class="panel" v-loading="props.loading">
    <h2>用户人效排行</h2><p>跨用户视角，仅管理员可见</p>
    <div v-if="props.data.length" class="ranking">
      <div v-for="(item, index) in props.data" :key="item.user_id" class="rank-item">
        <span class="index">{{ index + 1 }}</span><span class="name">{{ item.username }}</span>
        <span class="events">{{ item.event_count }} 次</span><strong>{{ item.saved_hours.toFixed(2) }} h</strong>
      </div>
    </div>
    <el-empty v-else :description="props.forbidden ? '暂无权限' : '暂无数据'" :image-size="70" />
  </section>
</template>
<style scoped lang="scss">
.panel { min-height: 19rem; padding: var(--spac-sm); border: 1px solid var(--el-border-color-lighter); border-radius: 6px; background: #fff; }
h2 { margin: 0; font-size: 1.05rem; } p { margin: .25rem 0 .75rem; color: var(--el-text-color-secondary); font-size: .8rem; }
.ranking { display: grid; }
.rank-item { display: grid; grid-template-columns: 2rem minmax(0, 1fr) 4rem 5.5rem; align-items: center; gap: .5rem; padding: .5rem .6rem; border-bottom: 1px solid var(--el-border-color-extra-light); }
.index { display: grid; width: 1.5rem; height: 1.5rem; place-items: center; border-radius: 4px; background: #eef5fd; color: #3478d4; font-weight: 600; }
.name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.events { color: var(--el-text-color-secondary); font-size: .8rem; text-align: right; }
strong { color: #27966b; text-align: right; }
</style>
