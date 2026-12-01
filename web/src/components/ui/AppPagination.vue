<script setup lang="ts">
import { computed } from 'vue'
import AppSelect from './AppSelect.vue'
import type { SelectOption, SelectValue } from '@/types/ui'

const props = withDefaults(defineProps<{
  page: number
  pageSize: number
  total: number
  pageSizes?: number[]
}>(), {
  pageSizes: () => [10, 20, 50, 100],
})

const emit = defineEmits<{
  'update:page': [value: number]
  'update:pageSize': [value: number]
  change: []
}>()

type PageItem = number | 'start-ellipsis' | 'end-ellipsis'

const pageCount = computed(() => Math.max(1, Math.ceil(props.total / props.pageSize)))
const sizeOptions = computed<SelectOption[]>(() => props.pageSizes.map((value) => ({ label: `${value} 条/页`, value })))
const items = computed<PageItem[]>(() => {
  const count = pageCount.value
  const current = Math.min(props.page, count)
  if (count <= 7) return Array.from({ length: count }, (_, index) => index + 1)
  const pages = new Set<number>([1, count, current - 2, current - 1, current, current + 1, current + 2])
  const valid = [...pages].filter((value) => value >= 1 && value <= count).sort((a, b) => a - b)
  const result: PageItem[] = []
  valid.forEach((value, index) => {
    const previous = valid[index - 1]
    if (previous !== undefined && value - previous > 1) result.push(index < valid.length / 2 ? 'start-ellipsis' : 'end-ellipsis')
    result.push(value)
  })
  return result
})

function goTo(page: number): void {
  const next = Math.max(1, Math.min(page, pageCount.value))
  if (next === props.page) return
  emit('update:page', next)
  emit('change')
}

function changeSize(value: SelectValue): void {
  emit('update:pageSize', Number(value))
  emit('update:page', 1)
  emit('change')
}
</script>

<template>
  <nav v-if="total > 0" class="app-pagination" aria-label="分页">
    <span class="app-pagination__total num" data-testid="pager-total">共 {{ total }} 条结果</span>
    <button class="app-pagination__button" type="button" aria-label="上一页" :disabled="page <= 1" @click="goTo(page - 1)">‹</button>
    <template v-for="item in items" :key="item">
      <span v-if="typeof item === 'string'" class="app-pagination__ellipsis">…</span>
      <button
        v-else
        class="app-pagination__button num"
        :class="{ 'is-current': item === page }"
        type="button"
        :aria-label="`第 ${item} 页`"
        :aria-current="item === page ? 'page' : undefined"
        @click="goTo(item)"
      >{{ item }}</button>
    </template>
    <button class="app-pagination__button" type="button" aria-label="下一页" data-testid="pager-next" :disabled="page >= pageCount" @click="goTo(page + 1)">›</button>
    <AppSelect
      class="app-pagination__size"
      size="sm"
      :model-value="pageSize"
      :options="sizeOptions"
      placeholder="条/页"
      testid="pager-size"
      aria-label="每页条数"
      @update:model-value="changeSize"
    />
  </nav>
</template>

<style scoped>
.app-pagination {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--sp-1);
  min-height: var(--pagination-h);
  color: var(--text-2);
}

.app-pagination__total {
  margin-right: var(--sp-2);
  color: var(--text-3);
  font-size: var(--fs-12);
}

.app-pagination__button {
  display: grid;
  place-items: center;
  width: var(--ctl-h-sm);
  height: var(--ctl-h-sm);
  padding: 0;
  border: 0;
  border-radius: var(--r-xs);
  color: var(--text-2);
  background: transparent;
  font-size: var(--fs-13);
}

.app-pagination__button:hover:not(:disabled) {
  background: var(--fill-2);
}

.app-pagination__button.is-current {
  color: var(--text-on-brand);
  background: var(--brand-500);
}

.app-pagination__button:disabled {
  color: var(--text-3);
  cursor: not-allowed;
}

.app-pagination__ellipsis {
  width: var(--ctl-h-sm);
  color: var(--text-3);
  text-align: center;
}

.app-pagination__size {
  width: 96px;
  margin-left: var(--sp-2);
}
</style>
