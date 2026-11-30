<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

const props = withDefaults(
  defineProps<{
    load: (params: { page: number; page_size: number }) => Promise<any>
    reloadKey?: string | number
    pageSize?: number
    threshold?: number
    emptyText?: string
    loadingText?: string
    finishedText?: string
  }>(),
  {
    reloadKey: '',
    pageSize: 20,
    threshold: 24,
    emptyText: '',
    loadingText: '',
    finishedText: '',
  },
)

const { t } = useI18n()

const scrollbarRef = ref<any>()
const list = ref<any[]>([])
const page = ref(1)
const total = ref(0)
const totalPages = ref(1)
const loading = ref(false)

let requestId = 0

const hasMore = computed(() => page.value <= totalPages.value)
const resolvedEmptyText = computed(() => props.emptyText || t('common.no_data'))
const resolvedLoadingText = computed(() => props.loadingText || t('common.loading'))
const resolvedFinishedText = computed(() => props.finishedText || t('common.no_more'))

// 重置分页状态和当前列表数据
const resetPage = () => {
  list.value = []
  page.value = 1
  total.value = 0
  totalPages.value = 1
  nextTick(() => {
    scrollbarRef.value?.setScrollTop?.(0)
  })
}

// 根据接口返回值刷新列表和分页状态
const applyPageResult = (res: any, currentPage: number) => {
  const records = Array.isArray(res?.data) ? res.data : []
  list.value = currentPage === 1 ? records : [...list.value, ...records]
  total.value = Number(res?.total || list.value.length)
  totalPages.value = Math.max(Number(res?.total_pages || 1), 1)
  page.value = currentPage + 1
}

// 加载一页数据，reset 为 true 时重新从第一页开始
const loadPage = async (reset = false) => {
  if (!reset && (loading.value || !hasMore.value)) return

  if (reset) resetPage()

  const currentRequestId = ++requestId
  const currentPage = page.value
  loading.value = true

  try {
    const res = await props.load({
      page: currentPage,
      page_size: props.pageSize,
    })

    if (currentRequestId !== requestId) return
    applyPageResult(res, currentPage)
  } catch (error) {
    console.error('Scroll page load failed:', error)
  } finally {
    if (currentRequestId === requestId) loading.value = false
  }
}

// 处理滚动到底部后的下一页加载
const handleScroll = ({ scrollTop }: { scrollTop: number }) => {
  const el = scrollbarRef.value?.wrapRef
  if (!el || loading.value || !hasMore.value) return

  if (scrollTop + el.clientHeight >= el.scrollHeight - props.threshold) {
    void loadPage()
  }
}

// 从外部删除某条记录后，同步移除组件内列表项
const removeItem = (predicate: (item: any) => boolean) => {
  const nextList = list.value.filter((item) => !predicate(item))
  const removedCount = list.value.length - nextList.length
  list.value = nextList
  total.value = Math.max(total.value - removedCount, 0)
}

const prependItem = (item: any) => {
  list.value.unshift(item)
  total.value += 1
}

watch(
  () => props.reloadKey,
  () => {
    void loadPage(true)
  },
)

onMounted(() => {
  void loadPage(true)
})

defineExpose({
  reload: () => loadPage(true),
  removeItem,
  prependItem,
})
</script>

<template>
  <el-scrollbar ref="scrollbarRef" class="scroll-page-scrollbar" @scroll="handleScroll">
    <div class="scroll-page-list">
      <slot :list="list" :loading="loading" :has-more="hasMore"></slot>

      <div v-if="loading" class="scroll-page-status">{{ resolvedLoadingText }}</div>
      <div v-else-if="!list.length" class="scroll-page-status">{{ resolvedEmptyText }}</div>
      <div v-else-if="!hasMore" class="scroll-page-status">{{ resolvedFinishedText }}</div>
    </div>
  </el-scrollbar>
</template>

<style scoped lang="scss">
.scroll-page-scrollbar {
  min-height: 0;
  height: 100%;
}

.scroll-page-list {
  min-height: 0;
  display: grid;
  align-content: start;
  gap: var(--spac-2xs);
}

.scroll-page-status {
  padding: var(--spac-xs) var(--spac-sm);
  color: var(--text-grey);
  font-size: var(--text-xs);
  text-align: center;
}
</style>
