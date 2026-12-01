<script setup lang="ts">
/**
 * CFG-01 自定义字段
 * 左：业务实体分组（含字段数量）；中：字段列表；右：表单实时预览。
 */
import { computed, onMounted, ref, watch } from 'vue'

import DynamicField from '@/components/dynamic/DynamicField.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { customFieldsApi, toRows } from '@/services/configApi'
import type { CustomField, PageData } from '@/services/configApi'
import { entityCatalog, invalidateMeta } from '@/services/metaApi'
import type { EntityCatalogItem, MetaField, MetaFieldOption } from '@/services/metaApi'
import type { TableColumn } from '@/types/ui'
import CfgAction from '../components/CfgAction.vue'
import CfgButton from '../components/CfgButton.vue'
import CfgIcon from '../components/CfgIcon.vue'
import CfgLayout from '../components/CfgLayout.vue'
import { entityIcon, entityLabel, fieldTypeLabel, groupEntities } from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import Cfg01FieldDrawer from './Cfg01FieldDrawer.vue'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const blankPage: PageData<CustomField> = { list: [], total: 0, page: 1, pageSize: 200, totalPages: 1 }
const { data, loading, error, reload } = useAsyncData(() => customFieldsApi.list({}), blankPage)

const entity = ref('')
const keyword = ref('')
const page = ref(1)
const pageSize = ref(20)

/** 后端可扩展实体目录（`GET /meta/entities`），建字段的实体下拉以此为准。 */
const catalog = ref<EntityCatalogItem[]>([])

/**
 * 实体分组：优先用后端目录的实体名与中文名，保留分组/图标的中文分栏；
 * 目录里多出来的实体补到「其他实体」，目录里没有的（理论上不会有）自然隐去。
 */
const groups = computed(() => groupEntities(catalog.value))

const counts = computed<Record<string, number>>(() => {
  const map: Record<string, number> = {}
  data.value.list.forEach((field) => {
    map[field.entity] = (map[field.entity] ?? 0) + 1
  })
  return map
})

const scoped = computed<CustomField[]>(() => {
  const kw = keyword.value.trim().toLowerCase()
  return data.value.list
    .filter((field) => {
      if (entity.value && field.entity !== entity.value) return false
      if (!kw) return true
      return field.label.toLowerCase().includes(kw) || field.fieldKey.toLowerCase().includes(kw)
    })
    .sort((a, b) => Number(a.sortNo ?? 0) - Number(b.sortNo ?? 0) || a.id - b.id)
})

const total = computed(() => scoped.value.length)
const pageRows = computed(() => scoped.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value))

watch([entity, keyword], () => {
  page.value = 1
})

const tableColumns: TableColumn[] = [
  { key: 'label', title: '字段名称', primary: true, width: 200 },
  { key: 'fieldKey', title: '字段标识', width: 180 },
  { key: 'fieldType', title: '字段类型', width: 110 },
  { key: 'required', title: '必填', width: 70, align: 'center' },
  { key: 'sortNo', title: '排序', width: 70, type: 'number', align: 'right' },
  { key: 'reportable', title: '进报表', width: 80, align: 'center' },
  { key: 'searchable', title: '可筛选', width: 80, align: 'center' },
  { key: 'enabled', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 200, align: 'right' },
]

const previewFields = computed(() =>
  data.value.list
    .filter((field) => field.entity === (entity.value || 'work_order') && field.enabled)
    .sort((a, b) => Number(a.sortNo ?? 0) - Number(b.sortNo ?? 0)),
)

/** 预览表单的草稿值（只在前端内存里，不落库）。 */
const previewValues = ref<Record<string, unknown>>({})

/** 自定义字段的可选项可能是数组 / 逗号分隔字符串。 */
function normalizeOptions(raw: unknown): MetaFieldOption[] | null {
  const list = typeof raw === 'string' ? raw.split(',') : Array.isArray(raw) ? raw : null
  if (!list) return null
  const options = list
    .map((item) => {
      if (item && typeof item === 'object') {
        const option = item as { value?: unknown; label?: unknown }
        const value = option.value ?? option.label ?? ''
        return { value: String(value), label: String(option.label ?? value) }
      }
      return { value: String(item).trim(), label: String(item).trim() }
    })
    .filter((option) => option.value !== '')
  return options.length > 0 ? options : null
}

/** 字段定义 → `DynamicField` 需要的元数据形状（预览用，不请求接口）。 */
function metaFieldOf(field: CustomField): MetaField {
  return {
    key: field.fieldKey,
    column: null,
    fieldKey: field.fieldKey,
    label: field.label,
    type: String(field.fieldType || 'TEXT').toUpperCase() as MetaField['type'],
    source: 'custom',
    required: Boolean(field.required),
    readOnly: false,
    hidden: false,
    options: normalizeOptions(field.options),
    defaultValue: field.defaultValue,
    sortNo: Number(field.sortNo ?? 0),
    reportable: field.reportable !== false,
    searchable: Boolean(field.searchable),
    layer: field.layer ?? null,
    layerLabel: null,
  }
}

const LAYER_LABELS: Record<string, string> = { HOT: '热层', WARM: '温层', COLD: '冷层' }

function layerLabel(value: unknown): string {
  const layer = String((value as { layer?: unknown } | null)?.layer ?? '').toUpperCase()
  return LAYER_LABELS[layer] ?? '—'
}

/* ------------------------------------------------------------ 抽屉 / 删除 */
const drawerOpen = ref(false)
const editing = ref<CustomField | null>(null)
const saving = ref(false)
const drawerError = ref('')

const pendingDelete = ref<CustomField | null>(null)
const deleting = ref(false)

function findField(row: Record<string, unknown>): CustomField | undefined {
  return data.value.list.find((field) => field.id === Number(row.id))
}

function openCreate(): void {
  editing.value = null
  drawerError.value = ''
  drawerOpen.value = true
}

function openEdit(row: Record<string, unknown>): void {
  const target = findField(row)
  if (!target) return
  editing.value = target
  drawerError.value = ''
  drawerOpen.value = true
}

function closeDrawer(): void {
  if (saving.value) return
  drawerOpen.value = false
}

async function handleSave(payload: Record<string, unknown>): Promise<void> {
  saving.value = true
  drawerError.value = ''
  const isEdit = Boolean(editing.value)
  try {
    if (editing.value) await customFieldsApi.update(editing.value.id, payload)
    else await customFieldsApi.create(payload)
    drawerOpen.value = false
    editing.value = null
    store.notify(isEdit ? '字段已更新' : '字段已创建', 'success')
    invalidateMeta()
    await reload()
  } catch (err) {
    drawerError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

async function toggleEnabled(row: Record<string, unknown>): Promise<void> {
  const target = findField(row)
  if (!target) return
  try {
    await customFieldsApi.update(target.id, { enabled: !target.enabled })
    store.notify(target.enabled ? '字段已停用' : '字段已启用', 'success')
    invalidateMeta()
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/** 进报表 / 可筛选：走 `PUT /config/custom-fields/{id}/layer`（含配额校验）。 */
async function toggleFlag(row: Record<string, unknown>, key: 'reportable' | 'searchable'): Promise<void> {
  const target = findField(row)
  if (!target) return
  const payload = {
    reportable: key === 'reportable' ? !target.reportable : Boolean(target.reportable),
    searchable: key === 'searchable' ? !target.searchable : Boolean(target.searchable),
  }
  try {
    const result = await customFieldsApi.declare(target.id, payload)
    const name = key === 'reportable' ? '进报表' : '可筛选'
    store.notify(
      result?.job ? `${name}已开启，字段升列任务已排队` : `${name}已${payload[key] ? '开启' : '关闭'}`,
      'success',
    )
    invalidateMeta()
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function confirmDelete(): Promise<void> {
  const target = pendingDelete.value
  if (!target) return
  deleting.value = true
  try {
    await customFieldsApi.remove(target.id)
    pendingDelete.value = null
    store.notify('字段已删除', 'success')
    invalidateMeta()
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

onMounted(reload)

onMounted(async () => {
  try {
    catalog.value = await entityCatalog()
  } catch {
    catalog.value = []
  }
})
</script>

<template>
  <CfgLayout
    page-id="CFG-01"
    :loading="loading"
    :error="error"
    @retry="reload"
  >
    <template #head>
      <span class="cfg-muted">为业务实体扩展字段，字段会同步出现在表单、列表与移动端卡片中。</span>
    </template>
    <template #head-actions>
      <input v-model="keyword" class="cfg-input" style="width: 220px" type="search" placeholder="搜索字段名称/标识" />
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建字段</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          业务实体
          <span class="cfg-muted">{{ data.list.length }} 个字段</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-list">
            <button
              type="button"
              class="cfg-list__item"
              :class="{ 'is-active': entity === '' }"
              @click="entity = ''"
            >
              <span class="cfg-list__icon"><CfgIcon name="grid" :size="15" /></span>
              <span class="cfg-list__item-main">全部实体</span>
              <span class="cfg-list__count">{{ data.list.length }}</span>
            </button>
            <template v-for="group in groups" :key="group.label">
              <span class="cfg-list__group">{{ group.label }}</span>
              <button
                v-for="option in group.options"
                :key="String(option.value)"
                type="button"
                class="cfg-list__item"
                :class="{ 'is-active': entity === String(option.value) }"
                @click="entity = String(option.value)"
              >
                <span class="cfg-list__icon">
                  <CfgIcon :name="entityIcon(option.value)" :size="15" />
                </span>
                <span class="cfg-list__item-main">{{ option.label }}</span>
                <span class="cfg-list__count">{{ counts[String(option.value)] ?? 0 }}</span>
              </button>
            </template>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <span>{{ entity ? `${entityLabel(entity)} · 自定义字段` : '全部自定义字段' }}</span>
        <span class="cfg-muted">共 {{ total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="toRows(pageRows)"
          :columns="tableColumns"
          row-key="id"
          :loading="loading"
          :page-start="(page - 1) * pageSize"
          testid="cfg-01-table"
          :empty="{ type: 'default', title: '还没有自定义字段', description: '点击右上角「新建字段」为业务实体扩展字段' }"
        >
          <template #cell-fieldKey="{ value }">
            <span class="cfg-mono">{{ value }}</span>
          </template>
          <template #cell-fieldType="{ value }">
            <span>{{ fieldTypeLabel(value) }}</span>
          </template>
          <template #cell-required="{ value }">
            <span :class="value === 'true' ? 'cfg-strong' : 'cfg-muted'">{{ value === 'true' ? '是' : '否' }}</span>
          </template>
          <template #cell-reportable="{ row }">
            <button
              type="button"
              class="cfg-flag"
              :class="{ 'is-on': Boolean(row.reportable) }"
              :title="Boolean(row.reportable) ? '点击关闭「进报表」' : '点击开启「进报表」'"
              @click.stop="toggleFlag(row, 'reportable')"
            >
              {{ Boolean(row.reportable) ? '是' : '否' }}
            </button>
          </template>
          <template #cell-searchable="{ row }">
            <button
              type="button"
              class="cfg-flag"
              :class="{ 'is-on': Boolean(row.searchable) }"
              :title="Boolean(row.searchable) ? '点击关闭「可筛选」' : '点击开启「可筛选」'"
              @click.stop="toggleFlag(row, 'searchable')"
            >
              {{ Boolean(row.searchable) ? '是' : '否' }}
            </button>
          </template>
          <template #cell-enabled="{ row }">
            <AppTag :tone="row.enabled ? 'done' : 'idle'" dot>{{ row.enabled ? '已启用' : '已停用' }}</AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops cfg-ops--wide">
              <CfgAction tone="brand" icon="edit" @click.stop="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="warn" icon="power" @click.stop="toggleEnabled(row)">
                {{ row.enabled ? '停用' : '启用' }}
              </CfgAction>
              <CfgAction tone="danger" icon="trash" @click.stop="pendingDelete = findField(row) ?? null">
                删除
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="padding: var(--sp-2) var(--sp-3)">
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="total"
            :page-sizes="[10, 20, 50, 100]"
          />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          表单预览
          <span class="cfg-muted">{{ entityLabel(entity || 'work_order') }}</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="previewFields.length === 0" class="cfg-empty">该实体还没有启用中的自定义字段</div>
          <div v-else class="cfg-col">
            <div v-for="field in previewFields" :key="field.id" class="cfg-stack">
              <div class="cfg-preview-card">
                <span class="cfg-preview-card__label">
                  <em v-if="field.required" style="margin-right: 2px; color: var(--danger); font-style: normal">*</em>{{ field.label }}
                </span>
                <span class="cfg-preview-card__type">{{ fieldTypeLabel(field.fieldType) }} · {{ LAYER_LABELS[String(field.layer ?? '').toUpperCase()] ?? '—' }}</span>
              </div>
              <DynamicField
                :field="metaFieldOf(field)"
                :model-value="previewValues[field.fieldKey]"
                :show-label="false"
                @update:model-value="(value: unknown) => (previewValues[field.fieldKey] = value)"
              />
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">字段类型分布</div>
        <div class="cfg-panel__body">
          <div v-for="field in previewFields" :key="`t-${field.id}`" class="cfg-row">
            <span>{{ field.label }}</span>
            <span class="cfg-muted">{{ fieldTypeLabel(field.fieldType) }} · {{ layerLabel(field) }}</span>
          </div>
          <div v-if="previewFields.length === 0" class="cfg-muted">暂无数据</div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <Cfg01FieldDrawer
    :open="drawerOpen"
    :field="editing"
    :default-entity="entity || 'work_order'"
    :entities="catalog"
    :saving="saving"
    :error="drawerError"
    @close="closeDrawer"
    @save="handleSave"
  />

  <AppModal
    :open="Boolean(pendingDelete)"
    title="删除自定义字段"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pendingDelete = null"
    @confirm="confirmDelete"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除字段「{{ pendingDelete?.label }}」吗？删除后该字段将从表单与列表中移除，历史数据不会被物理清除。
    </p>

    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pendingDelete = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDelete">删除</CfgButton>
    </template>
  </AppModal>
</template>
