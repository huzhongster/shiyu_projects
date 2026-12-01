<script setup lang="ts">
/**
 * CFG-07 列表配置与筛选方案
 * Tab1：列表视图（列宽/排序/默认筛选）；Tab2：筛选方案。
 */
import { computed, onMounted, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { filterSchemesApi, toRows, viewsApi } from '@/services/configApi'
import type { FilterScheme, ViewConfig } from '@/services/configApi'
import type { TableColumn, TabItem } from '@/types/ui'
import CfgAction from '../components/CfgAction.vue'
import CfgButton from '../components/CfgButton.vue'
import CfgLayout from '../components/CfgLayout.vue'
import CfgField from '../components/CfgField.vue'
import CfgJson from '../components/CfgJson.vue'
import { ENTITY_OPTIONS, entityLabel } from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const tab = ref('views')

const views = useAsyncData<ViewConfig[]>(() => viewsApi.list(), [])
const schemes = useAsyncData<FilterScheme[]>(() => filterSchemesApi.list(), [])

const tabs = computed<TabItem[]>(() => [
  { key: 'views', label: '列表视图', count: views.data.value.length },
  { key: 'schemes', label: '筛选方案', count: schemes.data.value.length },
])

const viewColumns: TableColumn[] = [
  { key: 'name', title: '视图名称', primary: true, width: 180 },
  { key: 'entity', title: '适用实体', width: 140 },
  { key: 'columns', title: '列配置', minWidth: 200 },
  { key: 'isDefault', title: '默认', width: 80, align: 'center' },
  { key: 'isShared', title: '共享', width: 80, align: 'center' },
  { key: 'ops', title: '操作', width: 160, align: 'right' },
]

const schemeColumns: TableColumn[] = [
  { key: 'name', title: '方案名称', primary: true, width: 180 },
  { key: 'entity', title: '适用实体', width: 140 },
  { key: 'filters', title: '筛选条件', minWidth: 220 },
  { key: 'isDefault', title: '默认', width: 80, align: 'center' },
  { key: 'isShared', title: '共享', width: 80, align: 'center' },
  { key: 'ops', title: '操作', width: 160, align: 'right' },
]

const viewPage = ref(1)
const schemePage = ref(1)
const pageSize = ref(20)

const viewRows = computed(() =>
  views.data.value.slice((viewPage.value - 1) * pageSize.value, viewPage.value * pageSize.value),
)
const schemeRows = computed(() =>
  schemes.data.value.slice((schemePage.value - 1) * pageSize.value, schemePage.value * pageSize.value),
)

watch(tab, (value) => {
  if (value === 'schemes' && schemes.data.value.length === 0) void schemes.reload()
})

/** 列配置摘要：`code / productName / plannedEnd`。 */
function summarizeColumns(value: unknown): string {
  if (!Array.isArray(value)) return '-'
  const keys = value
    .map((item) => {
      if (item && typeof item === 'object') {
        const record = item as Record<string, unknown>
        return String(record.key ?? record.field ?? '')
      }
      return String(item)
    })
    .filter(Boolean)
  return keys.length ? keys.join(' / ') : '-'
}

function summarizeFilters(value: unknown): string {
  if (!Array.isArray(value)) return '-'
  const parts = value
    .map((item) => {
      if (item && typeof item === 'object') {
        const record = item as Record<string, unknown>
        const key = String(record.key ?? '')
        const operator = record.op ? String(record.op) : ''
        const raw = record.value
        const text = Array.isArray(raw) ? raw.map(String).join(',') : String(raw ?? '')
        return key ? `${key}${operator ? ` ${operator}` : ''} ${text}`.trim() : ''
      }
      return String(item)
    })
    .filter(Boolean)
  return parts.length ? parts.join('；') : '-'
}

/* ------------------------------------------------------------ 视图抽屉 */
const viewDrawer = ref(false)
const editingView = ref<ViewConfig | null>(null)
const viewSaving = ref(false)
const viewError = ref('')
const viewFormError = ref('')
const viewForm = ref({
  entity: 'work_order',
  name: '',
  columns: [] as unknown,
  sort: null as unknown,
  filters: [] as unknown,
  isDefault: false,
  isShared: false,
})

function findView(row: Record<string, unknown>): ViewConfig | undefined {
  return views.data.value.find((item) => item.id === Number(row.id))
}

function openCreateView(): void {
  editingView.value = null
  viewError.value = ''
  viewFormError.value = ''
  viewForm.value = {
    entity: 'work_order',
    name: '',
    columns: [{ key: 'code', width: 160, hidden: false, order: 1 }],
    sort: { key: 'code', order: 'desc' },
    filters: [],
    isDefault: false,
    isShared: false,
  }
  viewDrawer.value = true
}

function openEditView(row: Record<string, unknown>): void {
  const target = findView(row)
  if (!target) return
  editingView.value = target
  viewError.value = ''
  viewFormError.value = ''
  viewForm.value = {
    entity: target.entity,
    name: target.name,
    columns: target.columns,
    sort: target.sort,
    filters: target.filters,
    isDefault: Boolean(target.isDefault),
    isShared: Boolean(target.isShared),
  }
  viewDrawer.value = true
}

async function submitView(): Promise<void> {
  viewFormError.value = ''
  viewError.value = ''
  if (!viewForm.value.name.trim()) {
    viewFormError.value = '请填写视图名称'
    return
  }
  const payload: Record<string, unknown> = {
    entity: viewForm.value.entity,
    name: viewForm.value.name.trim(),
    columns: viewForm.value.columns,
    sort: viewForm.value.sort,
    filters: viewForm.value.filters,
    isDefault: viewForm.value.isDefault,
    isShared: viewForm.value.isShared,
  }
  viewSaving.value = true
  const isEdit = Boolean(editingView.value)
  try {
    if (editingView.value) await viewsApi.save({ ...payload, id: editingView.value.id })
    else await viewsApi.save(payload)
    viewDrawer.value = false
    editingView.value = null
    store.notify(isEdit ? '视图已更新' : '视图已创建', 'success')
    await views.reload()
  } catch (err) {
    viewError.value = errorMessage(err)
  } finally {
    viewSaving.value = false
  }
}

/* ------------------------------------------------------------ 方案抽屉 */
const schemeDrawer = ref(false)
const editingScheme = ref<FilterScheme | null>(null)
const schemeSaving = ref(false)
const schemeError = ref('')
const schemeFormError = ref('')
const schemeForm = ref({
  entity: 'work_order',
  name: '',
  filters: [] as unknown,
  isDefault: false,
  isShared: false,
})

function findScheme(row: Record<string, unknown>): FilterScheme | undefined {
  return schemes.data.value.find((item) => item.id === Number(row.id))
}

function openCreateScheme(): void {
  editingScheme.value = null
  schemeError.value = ''
  schemeFormError.value = ''
  schemeForm.value = {
    entity: 'work_order',
    name: '',
    filters: [{ key: 'status', op: 'in', value: ['待处理', '执行中'] }],
    isDefault: false,
    isShared: false,
  }
  schemeDrawer.value = true
}

function openEditScheme(row: Record<string, unknown>): void {
  const target = findScheme(row)
  if (!target) return
  editingScheme.value = target
  schemeError.value = ''
  schemeFormError.value = ''
  schemeForm.value = {
    entity: target.entity,
    name: target.name,
    filters: target.filters,
    isDefault: Boolean(target.isDefault),
    isShared: Boolean(target.isShared),
  }
  schemeDrawer.value = true
}

async function submitScheme(): Promise<void> {
  schemeFormError.value = ''
  schemeError.value = ''
  if (!schemeForm.value.name.trim()) {
    schemeFormError.value = '请填写方案名称'
    return
  }
  const payload: Record<string, unknown> = {
    entity: schemeForm.value.entity,
    name: schemeForm.value.name.trim(),
    filters: schemeForm.value.filters,
    isDefault: schemeForm.value.isDefault,
    isShared: schemeForm.value.isShared,
  }
  schemeSaving.value = true
  const isEdit = Boolean(editingScheme.value)
  try {
    if (editingScheme.value) await filterSchemesApi.save({ ...payload, id: editingScheme.value.id })
    else await filterSchemesApi.save(payload)
    schemeDrawer.value = false
    editingScheme.value = null
    store.notify(isEdit ? '筛选方案已更新' : '筛选方案已创建', 'success')
    await schemes.reload()
  } catch (err) {
    schemeError.value = errorMessage(err)
  } finally {
    schemeSaving.value = false
  }
}

/* ------------------------------------------------------------ 删除 */
const pendingView = ref<ViewConfig | null>(null)
const pendingScheme = ref<FilterScheme | null>(null)
const deleting = ref(false)

async function confirmDeleteView(): Promise<void> {
  const target = pendingView.value
  if (!target) return
  deleting.value = true
  try {
    await viewsApi.remove(target.id)
    pendingView.value = null
    store.notify('视图已删除', 'success')
    await views.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

async function confirmDeleteScheme(): Promise<void> {
  const target = pendingScheme.value
  if (!target) return
  deleting.value = true
  try {
    await filterSchemesApi.remove(target.id)
    pendingScheme.value = null
    store.notify('筛选方案已删除', 'success')
    await schemes.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  void views.reload()
  void schemes.reload()
})
</script>

<template>
  <CfgLayout page-id="CFG-07" :loading="views.loading.value" :error="views.error.value" @retry="views.reload">
    <template #head>
      <AppTabs v-model="tab" :items="tabs" />
    </template>
    <template #head-actions>
      <CfgButton v-if="tab === 'views'" variant="primary" icon="plus" @click="openCreateView">新建视图</CfgButton>
      <CfgButton v-else variant="primary" icon="plus" @click="openCreateScheme">新建筛选方案</CfgButton>
    </template>

    <div v-if="tab === 'views'" class="cfg-panel">
      <div class="cfg-panel__head">
        <span>列表视图</span>
        <span class="cfg-muted">共 {{ views.data.value.length }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="toRows(viewRows)"
          :columns="viewColumns"
          row-key="id"
          :loading="views.loading.value"
          :page-start="(viewPage - 1) * pageSize"
          testid="cfg-07-views"
          :empty="{ type: 'default', title: '暂无列表视图', description: '点击右上角「新建视图」添加' }"
        >
          <template #cell-entity="{ value }">{{ entityLabel(value) }}</template>
          <template #cell-columns="{ value }"><span class="cfg-mono">{{ summarizeColumns(value) }}</span></template>
          <template #cell-isDefault="{ row }">
            <AppTag v-if="row.isDefault" tone="done">默认</AppTag>
            <span v-else class="cfg-muted">-</span>
          </template>
          <template #cell-isShared="{ row }">
            <AppTag v-if="row.isShared" tone="neutral">共享</AppTag>
            <span v-else class="cfg-muted">私有</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops cfg-ops--wide">
              <CfgAction tone="brand" icon="edit" @click.stop="openEditView(row)">编辑</CfgAction>
              <CfgAction tone="danger" icon="trash" @click.stop="pendingView = findView(row) ?? null">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="padding: var(--sp-2) var(--sp-3)">
          <AppPagination v-model:page="viewPage" v-model:page-size="pageSize" :total="views.data.value.length" />
        </div>
      </div>
    </div>

    <div v-else class="cfg-panel">
      <div class="cfg-panel__head">
        <span>筛选方案</span>
        <span class="cfg-muted">共 {{ schemes.data.value.length }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="toRows(schemeRows)"
          :columns="schemeColumns"
          row-key="id"
          :loading="schemes.loading.value"
          :page-start="(schemePage - 1) * pageSize"
          testid="cfg-07-schemes"
          :empty="{ type: 'default', title: '暂无筛选方案', description: '点击右上角「新建筛选方案」添加' }"
        >
          <template #cell-entity="{ value }">{{ entityLabel(value) }}</template>
          <template #cell-filters="{ value }"><span class="cfg-mono">{{ summarizeFilters(value) }}</span></template>
          <template #cell-isDefault="{ row }">
            <AppTag v-if="row.isDefault" tone="done">默认</AppTag>
            <span v-else class="cfg-muted">-</span>
          </template>
          <template #cell-isShared="{ row }">
            <AppTag v-if="row.isShared" tone="neutral">共享</AppTag>
            <span v-else class="cfg-muted">私有</span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops cfg-ops--wide">
              <CfgAction tone="brand" icon="edit" @click="openEditScheme(row)">编辑</CfgAction>
              <CfgAction tone="danger" icon="trash" @click="pendingScheme = findScheme(row) ?? null">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="padding: var(--sp-2) var(--sp-3)">
          <AppPagination v-model:page="schemePage" v-model:page-size="pageSize" :total="schemes.data.value.length" />
        </div>
      </div>
    </div>
  </CfgLayout>

  <AppDrawer
    :open="viewDrawer"
    :title="editingView ? `编辑视图 · ${editingView.name}` : '新建列表视图'"
    :width="640"
    show-footer
    confirm-text="保存"
    :loading="viewSaving"
    @close="viewDrawer = false"
    @confirm="submitView"
  >
    <div class="cfg-stack">
      <div class="cfg-inline" style="gap: var(--sp-3)">
        <CfgField label="适用实体" required>
          <select v-model="viewForm.entity" class="cfg-select" style="width: 180px">
            <option v-for="option in ENTITY_OPTIONS" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="视图名称" required>
          <input v-model="viewForm.name" class="cfg-input" placeholder="我的工单" style="width: 220px" />
        </CfgField>
      </div>
      <CfgField label="列配置" hint="数组，元素形如 { key, width, hidden, order }">
        <CfgJson v-model="viewForm.columns" :rows="6" />
      </CfgField>
      <CfgField label="默认排序" hint="形如 { key: 'code', order: 'desc' }">
        <CfgJson v-model="viewForm.sort" :rows="4" />
      </CfgField>
      <CfgField label="默认筛选" hint="数组，元素形如 { key, op, value }">
        <CfgJson v-model="viewForm.filters" :rows="5" />
      </CfgField>
      <div class="cfg-inline">
        <label class="cfg-check"><input v-model="viewForm.isDefault" type="checkbox" />设为默认视图</label>
        <label class="cfg-check"><input v-model="viewForm.isShared" type="checkbox" />共享给同租户</label>
      </div>
      <p v-if="viewFormError" class="cfg-field__error">{{ viewFormError }}</p>
      <p v-else-if="viewError" class="cfg-field__error">{{ viewError }}</p>
    </div>

    <template #footer>
      <CfgButton variant="ghost" :disabled="viewSaving" @click="viewDrawer = false">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="viewSaving" @click="submitView">保存</CfgButton>
    </template>
  </AppDrawer>

  <AppDrawer
    :open="schemeDrawer"
    :title="editingScheme ? `编辑筛选方案 · ${editingScheme.name}` : '新建筛选方案'"
    :width="640"
    show-footer
    confirm-text="保存"
    :loading="schemeSaving"
    @close="schemeDrawer = false"
    @confirm="submitScheme"
  >
    <div class="cfg-stack">
      <div class="cfg-inline" style="gap: var(--sp-3)">
        <CfgField label="适用实体" required>
          <select v-model="schemeForm.entity" class="cfg-select" style="width: 180px">
            <option v-for="option in ENTITY_OPTIONS" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="方案名称" required>
          <input v-model="schemeForm.name" class="cfg-input" placeholder="本周未完成" style="width: 220px" />
        </CfgField>
      </div>
      <CfgField label="筛选条件" hint="数组，元素形如 { key, op, value }，op 支持 eq/in/gt/lt/like">
        <CfgJson v-model="schemeForm.filters" :rows="8" />
      </CfgField>
      <div class="cfg-inline">
        <label class="cfg-check"><input v-model="schemeForm.isDefault" type="checkbox" />设为默认方案</label>
        <label class="cfg-check"><input v-model="schemeForm.isShared" type="checkbox" />共享给同租户</label>
      </div>
      <p v-if="schemeFormError" class="cfg-field__error">{{ schemeFormError }}</p>
      <p v-else-if="schemeError" class="cfg-field__error">{{ schemeError }}</p>
    </div>

    <template #footer>
      <CfgButton variant="ghost" :disabled="schemeSaving" @click="schemeDrawer = false">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="schemeSaving" @click="submitScheme">保存</CfgButton>
    </template>
  </AppDrawer>

  <AppModal
    :open="Boolean(pendingView)"
    title="删除列表视图"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pendingView = null"
    @confirm="confirmDeleteView"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">确定删除视图「{{ pendingView?.name }}」吗？</p>

    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pendingView = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDeleteView">删除</CfgButton>
    </template>
  </AppModal>

  <AppModal
    :open="Boolean(pendingScheme)"
    title="删除筛选方案"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pendingScheme = null"
    @confirm="confirmDeleteScheme"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">确定删除筛选方案「{{ pendingScheme?.name }}」吗？</p>

    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pendingScheme = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDeleteScheme">删除</CfgButton>
    </template>
  </AppModal>
</template>
