<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import AppButton from '@/components/ui/AppButton.vue'
import AppEmpty from '@/components/ui/AppEmpty.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import AppSkeleton from '@/components/ui/AppSkeleton.vue'
import AppTable from '@/components/ui/AppTable.vue'
import FilterBar from '@/components/business/FilterBar.vue'
import MetricCard from '@/components/business/MetricCard.vue'
import ProcessRail from '@/components/business/ProcessRail.vue'
import { useAppStore } from '@/app/store'
import { useActionBus } from '@/composables/useActionBus'
import type { ActionContext } from '@/composables/useActionBus'
import { resolveService } from '@/services'
import type { ProcessNode } from '@/types/business'
import type { ActionSchema, EmptySchema, FieldSchema, PageSchema, SectionSchema, TableSchema } from '@/types/schema'
import type { PageQuery, SelectValue } from '@/types/ui'

const route = useRoute()
const router = useRouter()
const store = useAppStore()
const { mockScenario, mockDelay } = storeToRefs(store)
const actionBus = useActionBus()

const schema = ref<PageSchema>()
const schemaLoading = ref(true)
const loading = ref(false)
const loadError = ref('')
const rows = ref<Record<string, unknown>[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const draftFilters = ref<Record<string, unknown>>({})
const appliedFilters = ref<Record<string, unknown>>({})
const sort = ref<PageQuery['sort']>()
const selectedKeys = ref<Array<string | number>>([])
const sectionValues = ref<Record<string, unknown>>({})
const actionLoading = ref(false)
const pendingAction = ref<{ action: ActionSchema; row?: Record<string, unknown> }>()
let schemaSerial = 0
let requestSerial = 0

const tableSchema = computed<TableSchema | undefined>(() => {
  const current = schema.value
  return current && (current.type === 'L' || current.type === 'R') ? current.table : undefined
})
const selectedRows = computed(() => {
  const keys = new Set(selectedKeys.value.map(String))
  const rowKey = tableSchema.value?.rowKey
  return rowKey ? rows.value.filter((row) => keys.has(String(row[rowKey]))) : []
})
const query = computed<PageQuery>(() => ({
  page: page.value,
  pageSize: pageSize.value,
  filters: appliedFilters.value,
  ...(sort.value ? { sort: sort.value } : {}),
}))
const resolvedEmpty = computed<EmptySchema>(() => {
  if (loadError.value) return { type: 'error', title: '数据加载失败', description: loadError.value, actionLabel: '重新加载' }
  if (Object.keys(appliedFilters.value).length > 0) return schema.value?.empty ?? { type: 'filtered' }
  return schema.value?.empty ?? { type: 'default' }
})
const pageActions = computed(() => schema.value?.actions?.filter((action) => !action.hidden && action.scope !== 'row') ?? [])

function initialFilterValues(current: PageSchema): Record<string, unknown> {
  const values: Record<string, unknown> = { ...current.source?.initialFilters }
  current.filters?.forEach((filter) => {
    if (filter.defaultValue !== undefined) values[filter.key] = filter.defaultValue
    const fromUrl = route.query[filter.key]
    if (typeof fromUrl === 'string') values[filter.key] = fromUrl
  })
  return values
}

function initializeSections(current: PageSchema): void {
  const values: Record<string, unknown> = {}
  current.sections?.forEach((section) => section.fields?.forEach((field) => {
    values[field.key] = field.value ?? ''
  }))
  sectionValues.value = values
}

async function fetchData(): Promise<void> {
  const current = schema.value
  if (!current?.source) return
  const serial = ++requestSerial
  loading.value = true
  loadError.value = ''
  try {
    const result = await resolveService(current.source.key)(query.value)
    if (serial !== requestSerial) return
    rows.value = result.rows
    total.value = result.total
    const maxPage = Math.max(1, Math.ceil(result.total / pageSize.value))
    if (page.value > maxPage) {
      page.value = maxPage
      await fetchData()
    }
  } catch (error) {
    if (serial !== requestSerial) return
    rows.value = []
    total.value = 0
    loadError.value = error instanceof Error ? error.message : '服务暂时不可用，请稍后重试'
  } finally {
    if (serial === requestSerial) loading.value = false
  }
}

async function loadSchema(): Promise<void> {
  const serial = ++schemaSerial
  const loader = route.meta.schemaLoader
  schemaLoading.value = true
  loadError.value = ''
  if (!loader) {
    loadError.value = '当前路由未配置页面 Schema'
    schemaLoading.value = false
    return
  }
  try {
    const loaded = await loader()
    if (serial !== schemaSerial) return
    const resolved = 'default' in loaded ? loaded.default : loaded
    schema.value = resolved
    const initial = initialFilterValues(resolved)
    draftFilters.value = { ...initial }
    appliedFilters.value = { ...initial }
    page.value = 1
    pageSize.value = resolved.type === 'L' || resolved.type === 'R' ? resolved.table.defaultPageSize ?? 10 : 10
    sort.value = undefined
    selectedKeys.value = []
    initializeSections(resolved)
    await fetchData()
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '页面配置加载失败'
  } finally {
    if (serial === schemaSerial) schemaLoading.value = false
  }
}

function syncQuery(): void {
  const nextQuery: Record<string, string> = {}
  Object.entries(appliedFilters.value).forEach(([key, value]) => {
    if (value !== '' && value !== null && value !== undefined) nextQuery[key] = String(value)
  })
  if (sort.value) nextQuery.sort = `${sort.value.key}:${sort.value.order}`
  void router.replace({ query: nextQuery })
}

function search(): void {
  appliedFilters.value = { ...draftFilters.value }
  page.value = 1
  selectedKeys.value = []
  syncQuery()
  void fetchData()
}

function resetFilters(): void {
  const current = schema.value
  if (!current) return
  const initial = initialFilterValues(current)
  Object.keys(route.query).forEach((key) => delete initial[key])
  draftFilters.value = { ...initial }
  appliedFilters.value = { ...initial }
  page.value = 1
  sort.value = undefined
  syncQuery()
  void fetchData()
}

function removeFilter(key: string): void {
  const nextDraft = { ...draftFilters.value }
  const nextApplied = { ...appliedFilters.value }
  delete nextDraft[key]
  delete nextApplied[key]
  draftFilters.value = nextDraft
  appliedFilters.value = nextApplied
  page.value = 1
  syncQuery()
  void fetchData()
}

function changeSort(next?: { key: string; order: 'asc' | 'desc' }): void {
  sort.value = next
  page.value = 1
  syncQuery()
  void fetchData()
}

function changePage(): void {
  selectedKeys.value = []
  syncQuery()
  void fetchData()
}

function isActionDisabled(action: ActionSchema): boolean {
  return Boolean(action.disabled || loading.value || (action.scope === 'bulk' && selectedRows.value.length === 0))
}

async function executeAction(action: ActionSchema, row?: Record<string, unknown>): Promise<void> {
  const current = schema.value
  if (!current || isActionDisabled(action)) return
  if (action.to) {
    await router.push(action.to)
    return
  }
  if (action.confirm) {
    pendingAction.value = row ? { action, row } : { action }
    return
  }
  const context: ActionContext = {
    pageId: current.id,
    action,
    ...(row ? { row } : {}),
    selectedRows: selectedRows.value,
    query: query.value,
    values: { ...sectionValues.value },
    filters: { ...draftFilters.value },
    refresh: fetchData,
    clearSelection: () => { selectedKeys.value = [] },
  }
  await actionBus.execute(context)
}

async function confirmAction(): Promise<void> {
  const pending = pendingAction.value
  if (!pending || !schema.value) return
  actionLoading.value = true
  try {
    await actionBus.execute({
      pageId: schema.value.id,
      action: pending.action,
      ...(pending.row ? { row: pending.row } : {}),
      selectedRows: selectedRows.value,
      query: query.value,
      values: { ...sectionValues.value },
      filters: { ...draftFilters.value },
      refresh: fetchData,
      clearSelection: () => { selectedKeys.value = [] },
    })
    pendingAction.value = undefined
  } finally {
    actionLoading.value = false
  }
}

function onRowClick(row: Record<string, unknown>): void {
  const view = tableSchema.value?.rowActions?.find((action) => action.id === 'view')
  if (view) void executeAction(view, row)
}

function processNodes(row: Record<string, unknown>, key: string): ProcessNode[] {
  const value = row[key]
  return Array.isArray(value) ? value as ProcessNode[] : []
}

function fieldInputValue(field: FieldSchema): string | number {
  const value = sectionValues.value[field.key]
  return typeof value === 'string' || typeof value === 'number' ? value : ''
}

function fieldSelectValue(field: FieldSchema): SelectValue | null {
  const value = sectionValues.value[field.key]
  return typeof value === 'string' || typeof value === 'number' ? value : null
}

function updateSectionValue(key: string, value: unknown): void {
  sectionValues.value = { ...sectionValues.value, [key]: value }
}

function sectionIsReadonly(section: SectionSchema): boolean {
  return schema.value?.type === 'D' || section.kind === 'rail'
}

watch(() => route.meta.schemaLoader, loadSchema, { immediate: true })
watch([mockScenario, mockDelay], () => {
  if (schema.value?.source) void fetchData()
})
</script>

<template>
  <div v-if="schemaLoading" class="schema-page schema-page--loading">
    <AppSkeleton variant="lines" :rows="3" />
    <AppSkeleton :rows="8" />
  </div>
  <div v-else-if="!schema" class="schema-page">
    <AppEmpty type="error" :title="loadError || '页面配置加载失败'" action-label="重新加载" @action="loadSchema" />
  </div>
  <div
    v-else
    class="schema-page"
    :class="[`schema-page--${schema.type.toLowerCase()}`, { 'schema-page--mobile': schema.type === 'M' }]"
    :data-page-id="schema.id"
    :data-testid="`page-${schema.id.toLowerCase()}`"
  >
    <FilterBar
      v-if="schema.filters?.length && (schema.type === 'L' || schema.type === 'R')"
      v-model="draftFilters"
      :filters="schema.filters"
      :applied-filters="appliedFilters"
      :loading="loading"
      @search="search"
      @reset="resetFilters"
      @remove-filter="removeFilter"
    />

    <section v-if="schema.metrics?.length" class="schema-page__metrics" aria-label="关键指标">
      <MetricCard v-for="metric in schema.metrics" :key="metric.key" :label="metric.label" :value="metric.value" :unit="metric.unit" :tone="metric.tone" />
    </section>

    <div v-if="pageActions.length" class="schema-page__toolbar">
      <div class="schema-page__actions">
        <AppButton
          v-for="action in pageActions"
          :key="action.id"
          :variant="action.variant"
          :size="action.size"
          :disabled="isActionDisabled(action)"
          :data-testid="`act-${action.id}`"
          @click="executeAction(action)"
        >{{ action.label }}</AppButton>
      </div>
    </div>

    <div v-if="selectedKeys.length" class="schema-page__bulk">
      <span>已选 <strong class="num">{{ selectedKeys.length }}</strong> 条</span>
      <AppButton variant="text" @click="selectedKeys = []">清空选择</AppButton>
    </div>

    <template v-if="tableSchema">
      <AppTable
        v-model:selected-keys="selectedKeys"
        :rows="rows"
        :columns="tableSchema.columns"
        :row-key="tableSchema.rowKey"
        :row-actions="tableSchema.rowActions"
        :selectable="tableSchema.selectable"
        :show-index="tableSchema.showIndex"
        :loading="loading"
        :empty="resolvedEmpty"
        :sort="sort"
        :page-start="(page - 1) * pageSize"
        :alert-key="tableSchema.alertKey"
        :testid="`table-${schema.id.toLowerCase()}`"
        @sort="changeSort"
        @row-action="executeAction"
        @row-click="onRowClick"
        @empty-action="loadError ? fetchData() : resetFilters()"
      >
        <template v-for="column in tableSchema.columns.filter((item) => item.type === 'process')" :key="column.key" #[`cell-${column.key}`]="{ row }">
          <ProcessRail :nodes="processNodes(row, column.key)" :delayed="Boolean(row[tableSchema.alertKey ?? ''])" />
        </template>
      </AppTable>
      <AppPagination
        v-model:page="page"
        v-model:page-size="pageSize"
        class="schema-page__pagination"
        :total="total"
        :page-sizes="tableSchema.pageSizes"
        @change="changePage"
      />
    </template>

    <div v-if="schema.sections?.length" class="schema-page__sections">
      <section v-for="section in schema.sections" :key="section.key" class="schema-section">
        <header class="schema-section__header"><h2>{{ section.title }}</h2></header>
        <div v-if="section.kind === 'fields'" class="schema-section__fields">
          <template v-for="field in section.fields" :key="field.key">
            <AppSelect
              v-if="field.type === 'select'"
              :label="field.label"
              :model-value="fieldSelectValue(field)"
              :options="field.options"
              :required="field.required"
              :disabled="sectionIsReadonly(section) || field.readonly"
              @update:model-value="updateSectionValue(field.key, $event)"
            />
            <AppInput
              v-else
              :label="field.label"
              :type="field.type === 'number' ? 'number' : field.type === 'date' ? 'date' : 'text'"
              :model-value="fieldInputValue(field)"
              :required="field.required"
              :readonly="sectionIsReadonly(section) || field.readonly"
              @update:model-value="updateSectionValue(field.key, $event)"
            />
          </template>
        </div>
        <AppEmpty v-else-if="section.kind === 'chart'" title="暂无数据" />
        <div v-else class="schema-section__custom"><slot :name="section.key" :section="section" /></div>
      </section>
    </div>

    <div v-if="schema.type === 'M' && pageActions.length" class="schema-page__mobile-actions">
      <AppButton v-for="action in pageActions" :key="action.id" variant="primary" size="lg" block :disabled="isActionDisabled(action)" @click="executeAction(action)">{{ action.label }}</AppButton>
    </div>

    <AppModal
      :open="Boolean(pendingAction)"
      :title="pendingAction?.action.confirm?.title ?? '确认操作'"
      :confirm-text="pendingAction?.action.label ?? '确定'"
      :confirm-variant="pendingAction?.action.confirm?.danger ? 'danger' : 'primary'"
      :loading="actionLoading"
      close-on-overlay
      @close="pendingAction = undefined"
      @confirm="confirmAction"
    >
      {{ pendingAction?.action.confirm?.content }}
    </AppModal>
  </div>
</template>

<style scoped>
.schema-page {
  min-width: 0;
}

.schema-page--loading {
  display: grid;
  gap: var(--sp-6);
  padding: var(--content-pad);
}

.schema-page__metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--sp-4);
  padding: 0 var(--content-pad) var(--sp-4);
}

.schema-page__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: var(--toolbar-h);
  padding: var(--sp-2) var(--content-pad);
}

.schema-page__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-2);
}

.schema-page__bulk {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  height: var(--ctl-h-lg);
  padding: 0 var(--content-pad);
  border-top: 1px solid var(--line-strong);
  border-bottom: 1px solid var(--line-strong);
  background: var(--brand-50);
}

.schema-page__pagination {
  padding-inline: var(--content-pad);
}

.schema-page__sections {
  display: grid;
  gap: var(--sp-6);
}

.schema-page--f .schema-page__sections,
.schema-page--d .schema-page__sections {
  max-width: 960px;
  margin: 0 auto;
}

.schema-section {
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.schema-section__header {
  padding: var(--sp-3) var(--sp-5);
  border-bottom: 1px solid var(--line);
}

.schema-section__header h2 {
  color: var(--text-1);
  font-size: var(--fs-16);
  font-weight: 700;
}

.schema-section__fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-4) var(--sp-8);
  padding: var(--sp-5);
}

.schema-section__custom:empty {
  display: none;
}

.schema-page--mobile {
  font-size: var(--mob-t-body);
}

.schema-page--mobile .schema-section {
  border-radius: var(--mob-r);
  box-shadow: none;
}

.schema-page--mobile .schema-section__fields {
  grid-template-columns: minmax(0, 1fr);
  padding: var(--mob-pad);
}

.schema-page__mobile-actions {
  position: fixed;
  z-index: var(--z-sticky);
  right: 0;
  bottom: 0;
  left: 0;
  display: grid;
  gap: var(--sp-2);
  padding: var(--mob-gap) var(--mob-pad) calc(var(--mob-gap) + env(safe-area-inset-bottom));
  border-top: 1px solid var(--line);
  background: var(--surface);
}

@media (max-width: 1279px) {
  .schema-page__metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .schema-section__fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
