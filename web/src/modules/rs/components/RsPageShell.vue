<script setup lang="ts">
/** 报表页公共外壳：标题 + 说明 + 权限提示 + 内容区。 */
import { offlineMode } from '@/services/resilient'

withDefaults(
  defineProps<{
    title: string
    description?: string
    /** 无查看权限时整页替换为提示块。 */
    forbidden?: boolean
  }>(),
  { description: '', forbidden: false },
)
</script>

<template>
  <section class="rs-page">
    <header class="rs-page__head">
      <div>
        <div class="rs-page__title">
          {{ title }}
          <span v-if="offlineMode" class="rs-badge-demo">演示数据</span>
        </div>
        <p v-if="description" class="rs-page__desc">{{ description }}</p>
      </div>
      <div class="rs-page__actions">
        <slot name="actions" />
      </div>
    </header>

    <slot name="filters" />
    <slot name="kpis" />

    <div v-if="forbidden" class="rs-state">
      <div class="rs-state__icon" aria-hidden="true">⛔</div>
      <div class="rs-state__title">无查看权限</div>
      <div>当前角色未开通该报表的查看权限，请联系管理员分配。</div>
    </div>
    <slot v-else />
  </section>
</template>
