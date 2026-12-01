<script setup lang="ts">
/** 表格上方工具条：数据时间/缓存提示 + 操作按钮组。 */
withDefaults(
  defineProps<{
    updatedAt?: string
    cacheHint?: string
    total?: number
    loading?: boolean
  }>(),
  { updatedAt: '', cacheHint: '', total: 0, loading: false },
)
</script>

<template>
  <div class="rs-toolbar">
    <div class="rs-toolbar__meta">
      <span v-if="updatedAt">数据更新于 {{ updatedAt.slice(11, 16) || updatedAt }}</span>
      <span v-if="cacheHint">· {{ cacheHint }}</span>
      <span v-if="loading">· 正在刷新…</span>
      <slot name="meta" />
    </div>
    <div class="rs-toolbar__ops">
      <slot />
    </div>
  </div>
</template>
