<script setup lang="ts">
/**
 * CFG 页面骨架：标题栏 + 离线提示 + 三栏/两栏/单栏内容区，
 * 统一处理 loading / error 两种状态，避免每个页面重复写。
 */
import { computed, useSlots } from 'vue'

import AppEmpty from '@/components/ui/AppEmpty.vue'
import AppSkeleton from '@/components/ui/AppSkeleton.vue'
import { offlineMode } from '@/services/resilient'
import '../cfg.css'

const props = withDefaults(
  defineProps<{
    pageId: string
    loading?: boolean
    error?: string
    /** 内容区是否带内边距，表格类页面可关掉 */
    flush?: boolean
  }>(),
  { loading: false, error: '', flush: false },
)

const emit = defineEmits<{ retry: [] }>()

const slots = useSlots()

const columnsClass = computed(() => {
  const hasLeft = Boolean(slots.left)
  const hasRight = Boolean(slots.right)
  if (hasLeft && hasRight) return 'cfg-body--three'
  if (hasLeft) return 'cfg-body--two'
  if (hasRight) return 'cfg-body--right'
  return 'cfg-body--single'
})

const showOffline = computed(() => offlineMode.value)
const pageClass = computed(() => (props.flush ? 'cfg-page cfg-page--flush' : 'cfg-page'))

/**
 * 错误空态说明文字：后端能返回业务错误（限流、权限、参数）时不要把用户
 * 误导到「检查网络」，否则看到 42901「操作过于频繁」还会以为断网了。
 */
const errorDescription = computed(() => {
  const text = props.error || ''
  const networkLike = !text || /无法连接|网络|超时|fetch|Network|Failed to fetch/i.test(text)
  return networkLike ? '请检查网络后重试' : '可稍后重试；若持续失败请联系管理员查看服务端日志'
})
</script>

<template>
  <div :class="pageClass" :data-page-id="pageId">
    <div class="cfg-head">
      <div class="cfg-head__left">
        <slot name="head" />
      </div>
      <div class="cfg-head__right">
        <slot name="head-actions" />
      </div>
    </div>

    <div v-if="showOffline" class="cfg-offline">
      未连接到后端接口，当前展示的是<b>本地演示数据</b>（离线模式）。恢复连接后刷新即可加载真实配置。
    </div>

    <div v-if="loading" class="cfg-body cfg-body--single">
      <AppSkeleton :rows="8" />
    </div>

    <div v-else-if="error" class="cfg-body cfg-body--single">
      <AppEmpty type="error" :title="error" :description="errorDescription" action-label="重新加载" @action="emit('retry')" />
    </div>

    <div v-else class="cfg-body" :class="columnsClass">
      <div v-if="$slots.left" class="cfg-col cfg-col--left">
        <slot name="left" />
      </div>
      <div class="cfg-col cfg-col--main">
        <slot />
      </div>
      <div v-if="$slots.right" class="cfg-col cfg-col--right">
        <slot name="right" />
      </div>
    </div>
  </div>
</template>
