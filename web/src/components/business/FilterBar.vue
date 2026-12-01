<script setup lang="ts">
import { computed, ref } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import AppTag from '@/components/ui/AppTag.vue'
import type { FilterSchema } from '@/types/schema'
import type { SelectValue } from '@/types/ui'

const props = withDefaults(defineProps<{
  filters: FilterSchema[]
  modelValue: Record<string, unknown>
  appliedFilters?: Record<string, unknown>
  loading?: boolean
}>(), {
  appliedFilters: () => ({}),
  loading: false,
})

const emit = defineEmits<{
  'update:modelValue': [value: Record<string, unknown>]
  search: []
  reset: []
  removeFilter: [key: string]
}>()

const expanded = ref(false)
const visibleFilters = computed(() => props.filters.filter((filter) => expanded.value || !filter.collapsed))
const hasCollapsed = computed(() => props.filters.some((filter) => filter.collapsed))
const appliedEntries = computed(() => Object.entries(props.appliedFilters).filter(([, value]) => value !== '' && value !== null && value !== undefined))

function inputValue(value: unknown): string | number {
  return typeof value === 'number' ? value : typeof value === 'string' ? value : ''
}

function selectValue(value: unknown): SelectValue | null {
  return typeof value === 'string' || typeof value === 'number' ? value : null
}

function update(key: string, value: unknown): void {
  emit('update:modelValue', { ...props.modelValue, [key]: value })
}

function filterLabel(key: string): string {
  return props.filters.find((filter) => filter.key === key)?.label ?? key
}

function displayApplied(value: unknown): string {
  return Array.isArray(value) ? value.join('、') : String(value)
}
</script>

<template>
  <section class="filter-bar" aria-label="筛选条件">
    <div class="filter-bar__grid">
      <template v-for="filter in visibleFilters" :key="filter.key">
        <div v-if="filter.type === 'date-range'" class="filter-bar__range">
          <span class="filter-bar__range-label">{{ filter.label }}</span>
          <div class="filter-bar__range-inputs">
            <AppInput type="date" :model-value="inputValue(modelValue[`${filter.key}Start`])" :testid="`filter-${filter.key}-start`" @update:model-value="update(`${filter.key}Start`, $event)" />
            <span>→</span>
            <AppInput type="date" :model-value="inputValue(modelValue[`${filter.key}End`])" :testid="`filter-${filter.key}-end`" @update:model-value="update(`${filter.key}End`, $event)" />
          </div>
        </div>
        <AppSelect
          v-else-if="filter.type === 'select'"
          :label="filter.label"
          :model-value="selectValue(modelValue[filter.key])"
          :options="filter.options"
          :placeholder="filter.placeholder"
          :testid="`filter-${filter.key}`"
          @update:model-value="update(filter.key, $event)"
        />
        <AppInput
          v-else
          :label="filter.label"
          :type="filter.type === 'date' ? 'date' : 'text'"
          :model-value="inputValue(modelValue[filter.key])"
          :placeholder="filter.placeholder"
          :testid="`filter-${filter.key}`"
          @update:model-value="update(filter.key, $event)"
          @enter="emit('search')"
        />
      </template>
      <div class="filter-bar__actions">
        <AppButton variant="primary" :loading="loading" @click="emit('search')">
          <template #prefix>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m16 16 4 4" stroke-linecap="round" /></svg>
          </template>
          查询
        </AppButton>
        <AppButton variant="text" :disabled="loading" @click="emit('reset')">重置</AppButton>
      </div>
    </div>
    <button v-if="hasCollapsed" class="filter-bar__expand" type="button" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起 ∧' : '展开 ∨' }}
    </button>
    <div v-if="appliedEntries.length" class="filter-bar__applied" aria-label="已生效筛选">
      <AppTag v-for="([key, value]) in appliedEntries" :key="key">
        {{ filterLabel(key) }}：{{ displayApplied(value) }}
        <button type="button" :aria-label="`移除${filterLabel(key)}筛选`" @click="emit('removeFilter', key)">×</button>
      </AppTag>
      <AppButton variant="text" @click="emit('reset')">清空全部</AppButton>
    </div>
  </section>
</template>

<style scoped>
.filter-bar {
  padding: var(--sp-4) var(--content-pad);
  border-bottom: 1px solid var(--line-strong);
  background: var(--canvas);
}

.filter-bar__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(280px, 1fr));
  gap: var(--sp-3) var(--sp-6);
  align-items: start;
}

.filter-bar__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  align-self: center;
  gap: var(--sp-2);
  min-height: var(--ctl-h);
}

.filter-bar__expand {
  display: block;
  width: 96px;
  height: var(--ctl-h);
  padding: 0;
  margin: var(--sp-1) auto calc(-1 * var(--sp-2));
  border: 0;
  color: var(--text-3);
  background: transparent;
  font-size: var(--fs-12);
}

.filter-bar__range {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: var(--sp-4);
}

.filter-bar__range-label {
  padding-top: var(--sp-1);
  color: var(--text-2);
  text-align: right;
}

.filter-bar__range-inputs {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  color: var(--text-3);
}

.filter-bar__range-inputs > :first-child,
.filter-bar__range-inputs > :last-child {
  flex: 1;
}

.filter-bar__applied {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-2);
  padding-top: var(--sp-2);
}

.filter-bar__applied button:not(.app-button) {
  padding: 0;
  border: 0;
  color: var(--text-3);
  background: transparent;
}

@media (min-width: 1680px) {
  .filter-bar__grid {
    grid-template-columns: repeat(4, minmax(280px, 1fr));
  }
}

@media (max-width: 1279px) {
  .filter-bar__grid {
    grid-template-columns: minmax(280px, 1fr);
  }
}
</style>
