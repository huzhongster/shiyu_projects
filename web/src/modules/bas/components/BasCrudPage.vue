<script setup lang="ts" generic="TRow extends { id: number }, TPayload">
/**
 * 标准 CRUD 基础数据页渲染器。
 *
 * 页面形态固定为：顶部 KPI 条 → 筛选栏 → 表格 → 480/640 抽屉表单 → 删除确认抽屉。
 * 每个具体页面只提供配置（见 `../crud.ts`），不再各写一套 SFC，避免四个页面在
 * 「必填校验、错误提示、删除失败原因」这些细节上逐渐走形。
 *
 * 几条与后端约定保持一致的实现选择：
 * - 表单留空的字段**不提交**，让后端用自己的默认值（自动编码、状态默认启用）；
 * - 数字字段留空也走上面的规则，而不是提交 0（0 会把后端兜底值顶掉）；
 * - 下拉的「不指定」选项值是 `null`，会被显式提交，这样才清得掉外键；
 * - 删除不猜能不能删，被引用时把后端 40015 的 message 原样展示。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useToast } from '@/composables/useToast'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import type { CfgIconName } from '@/modules/cfg/components/icons'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import { emptyPage } from '@/services/masterApi'
import type { CrudResource } from '@/services/masterDataApi'
import type { PageData } from '@/services/masterDataTypes'
import { STATUS_OPTIONS } from '@/services/masterDataTypes'
import '@/modules/cfg/cfg.css'
import '@/modules/bas/bas.css'

import BasEmptyHint from './BasEmptyHint.vue'
import BasStats from './BasStats.vue'
import BasStatusTag from './BasStatusTag.vue'
import type { CrudColumn, CrudField } from '../crud'
import { cellText } from '../format'
import type { BasStatItem } from '../types'

const props = defineProps<{
  pageId: string
  title: string
  subtitle: string
  /** 量词，如「工序」，用于抽屉标题与提示 */
  noun: string
  api: CrudResource<TRow, TPayload>
  columns: CrudColumn<TRow>[]
  fields: CrudField[]
  stats?: (rows: TRow[], total: number) => BasStatItem[]
  searchPlaceholder?: string
  emptyText?: string
  deleteHint?: string
  refLink?: { label: string; path: (row: TRow) => string }
  formWidth?: 400 | 480 | 640
  /** 标题里用来标识该行的列键，默认 code（员工用 employeeNo） */
  titleKey?: string
  /** 只读说明（如工序的报工权限不在本页维护） */
  readOnlyNote?: string
}>()

const toast = useToast()

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '' })
const page = ref(1)
/** 主数据规模小，一次取满 50 条，超出时提示缩小范围而不是做分页器。 */
const PAGE_SIZE = 50

const { data: pageData, loading, error, reload } = useAsyncData<PageData<TRow>>(
  () =>
    props.api.list({
      page: page.value,
      pageSize: PAGE_SIZE,
      keyword: filters.keyword.trim(),
      status: filters.status,
    }),
  emptyPage<TRow>(PAGE_SIZE),
)

const rows = computed<TRow[]>(() => pageData.value.list ?? [])
const total = computed(() => pageData.value.total ?? rows.value.length)
const truncated = computed(() => total.value > rows.value.length)

const hasStatus = computed(() => props.columns.some((column) => column.key === 'status'))

const statItems = computed<BasStatItem[]>(() =>
  props.stats ? props.stats(rows.value, total.value) : [],
)

function applyFilters(): void {
  page.value = 1
  void reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  page.value = 1
  void reload()
}

function colText(column: CrudColumn<TRow>, row: TRow): string {
  return column.text ? column.text(row) : cellText(row, column.key)
}

function rowText(row: unknown, key: string): string {
  return row ? cellText(row, key) : '—'
}

/* ------------------------------------------------------------------ 表单 */
type Draft = Record<string, string | boolean>

const drawerOpen = ref(false)
const editingId = ref<number | null>(null)
const saving = ref(false)
const formError = ref('')
const form = reactive<{ values: Draft }>({ values: {} })
const errors = reactive<Record<string, string>>({})

const editingRow = ref<TRow | null>(null)

/** 抽屉标题里用来标识这一行的那一列；员工这类实体没有 `code`，需要换键。 */
const titleKey = computed(() => props.titleKey ?? 'code')

function rowTitle(row: unknown): string {
  return rowText(row, titleKey.value) || rowText(row, 'name')
}

const formTitle = computed(() =>
  editingId.value === null
    ? `新建${props.noun}`
    : `编辑${props.noun} · ${rowTitle(editingRow.value)}`,
)

const visibleFields = computed<CrudField[]>(() =>
  props.fields.filter((field) => !field.visible || field.visible(form.values)),
)

function clearErrors(): void {
  for (const key of Object.keys(errors)) delete errors[key]
}

function blankDraft(): Draft {
  const out: Draft = {}
  for (const field of props.fields) {
    if (field.type === 'checkbox') out[field.key] = field.initial === true
    else if (field.initial !== undefined) out[field.key] = String(field.initial)
    else if (field.type === 'select') out[field.key] = String(field.options?.[0]?.value ?? '')
    else out[field.key] = ''
  }
  return out
}

function fillDraft(row: TRow): Draft {
  const record = row as unknown as Record<string, unknown>
  const out: Draft = {}
  for (const field of props.fields) {
    const raw = record[field.key]
    if (field.type === 'checkbox') out[field.key] = Number(raw) === 1 || raw === true
    else out[field.key] = raw === null || raw === undefined ? '' : String(raw)
  }
  return out
}

function draftText(key: string): string {
  const value = form.values[key]
  if (typeof value === 'string') return value
  return value === true ? '1' : ''
}

function draftBool(key: string): boolean {
  return form.values[key] === true
}

function setDraft(key: string, event: Event): void {
  form.values[key] = (event.target as HTMLInputElement).value
}

function toggleDraft(key: string, event: Event): void {
  form.values[key] = (event.target as HTMLInputElement).checked
}

function openCreate(): void {
  editingId.value = null
  editingRow.value = null
  clearErrors()
  formError.value = ''
  form.values = blankDraft()
  drawerOpen.value = true
}

function openEdit(row: TRow): void {
  editingId.value = row.id
  editingRow.value = row
  clearErrors()
  formError.value = ''
  form.values = fillDraft(row)
  drawerOpen.value = true
}

function validate(): boolean {
  clearErrors()
  let ok = true
  for (const field of visibleFields.value) {
    if (field.required && draftText(field.key).trim() === '') {
      errors[field.key] = `请填写${field.label}`
      ok = false
    }
  }
  if (!ok) formError.value = '还有必填项没有填写'
  return ok
}

function buildPayload(): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const field of visibleFields.value) {
    const raw = form.values[field.key]
    if (field.type === 'checkbox') {
      out[field.key] = raw === true
      continue
    }
    const text = typeof raw === 'string' ? raw.trim() : ''
    if (field.type === 'select') {
      const matched = field.options?.find((item) => String(item.value) === text)
      // 下拉必须显式提交：`null` 表示清空外键，不能像文本框那样省略
      out[field.key] = matched ? matched.value : text === '' ? null : text
      continue
    }
    // 留空 = 不提交，交给后端兜底（自动编码 / 默认工时 / 默认状态）
    if (text === '') continue
    out[field.key] = field.type === 'number' ? Number(text) : text
  }
  return out
}

async function save(): Promise<void> {
  formError.value = ''
  if (!validate()) return
  const creating = editingId.value === null
  saving.value = true
  try {
    const payload = buildPayload() as unknown as TPayload
    if (creating) await props.api.create(payload)
    else await props.api.update(editingId.value as number, payload as Partial<TPayload>)
    drawerOpen.value = false
    toast.success(creating ? `${props.noun}已创建` : `${props.noun}已保存`)
    await reload()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 删除 */
const delOpen = ref(false)
const delSaving = ref(false)
const delError = ref('')
const delRow = ref<TRow | null>(null)

/** 删除确认抽屉里展示的字段（存在才展示）。 */
const DEL_KEYS = ['code', 'employeeNo', 'name', 'orderCount', 'refCount', 'lineCount'] as const

const delSummary = computed(() =>
  DEL_KEYS.filter((key) => props.columns.some((column) => column.key === key)).map((key) => {
    const column = props.columns.find((item) => item.key === key)
    const row = delRow.value
    return {
      key,
      label: column?.label ?? key,
      // 走列自己的 `text`，这样「被引用」也会带上「44 处」而不是光秃秃的 44
      value: column && row ? colText(column, row as TRow) : rowText(row, key),
    }
  }),
)

function askDelete(row: TRow): void {
  delRow.value = row
  delError.value = ''
  delOpen.value = true
}

/** 被引用删不掉时给一条去业务单据的入口；没有则返回空串。 */
const refTarget = computed(() => {
  const row = delRow.value
  if (!row || !props.refLink) return ''
  return props.refLink.path(row)
})

async function confirmDelete(): Promise<void> {
  const row = delRow.value
  if (!row) return
  delSaving.value = true
  delError.value = ''
  try {
    await props.api.remove(row.id)
    delOpen.value = false
    delRow.value = null
    toast.success(`${props.noun}已删除`)
    await reload()
  } catch (err) {
    delError.value = errorMessage(err)
  } finally {
    delSaving.value = false
  }
}

/* ------------------------------------------------------------------ 其它 */
const emptyIcon: CfgIconName = 'inbox'
const width = computed(() => props.formWidth ?? 480)

onMounted(() => {
  void reload()
})
</script>

<template>
  <CfgLayout
    :page-id="pageId"
    :loading="loading && rows.length === 0"
    :error="error"
    @retry="reload"
  >
    <template #head>
      <span class="cfg-strong">{{ title }}</span>
      <span class="cfg-muted">共 {{ total }} 条 · {{ subtitle }}</span>
    </template>
    <template #head-actions>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建{{ noun }}</CfgButton>
      <CfgButton icon="refresh" @click="reload">刷新</CfgButton>
    </template>

    <div class="cfg-stack" style="gap: 12px">
      <BasStats v-if="stats" variant="strip" :items="statItems" :loading="loading" />

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          {{ noun }}列表
          <span class="cfg-muted">共 {{ total }} 条</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="bas-crud__toolbar">
            <input
              v-model="filters.keyword"
              class="cfg-input"
              type="search"
              :placeholder="searchPlaceholder ?? '编码 / 名称，回车查询'"
              @keyup.enter="applyFilters"
            />
            <select v-if="hasStatus" v-model="filters.status" class="cfg-select" @change="applyFilters">
              <option value="">全部状态</option>
              <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
            <CfgButton @click="resetFilters">重置</CfgButton>
            <span v-if="truncated" class="cfg-muted">
              仅显示前 {{ rows.length }} 条，请用关键字缩小范围
            </span>
          </div>
        </div>

        <div v-if="rows.length === 0" class="cfg-panel__body">
          <BasEmptyHint
            :icon="emptyIcon"
            :title="`还没有${noun}数据`"
            :hint="emptyText ?? '点上方的「新建」按钮添加第一条记录。'"
          />
        </div>
        <div v-else class="bas-crud__wrap">
          <table class="cfg-table">
            <thead>
              <tr>
                <th v-for="column in columns" :key="column.key" :style="column.width ? { width: `${column.width}px` } : undefined">
                  {{ column.label }}
                </th>
                <th class="bas-crud__ops">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id">
                <td
                  v-for="column in columns"
                  :key="column.key"
                  :style="{ textAlign: column.align ?? 'left' }"
                  :class="[
                    column.mono ? 'cfg-mono' : '',
                    column.strong ? 'cfg-strong' : '',
                    column.align === 'right' ? 'bas-crud__num' : '',
                  ]"
                >
                  <BasStatusTag v-if="column.tag" :status="column.tag(row)" />
                  <template v-else>{{ colText(column, row) }}</template>
                </td>
                <td class="bas-crud__ops">
                  <button type="button" class="cfg-link" @click="openEdit(row)">
                    <CfgIcon name="edit" :size="12" /> 编辑
                  </button>
                  <button type="button" class="cfg-link cfg-link--danger" @click="askDelete(row)">
                    <CfgIcon name="trash" :size="12" /> 删除
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- 表单抽屉 -->
    <AppDrawer :open="drawerOpen" :title="formTitle" :width="width" :loading="saving" show-footer @close="drawerOpen = false">
      <div class="cfg-stack">
        <p v-if="readOnlyNote" class="bas-hint">{{ readOnlyNote }}</p>
        <p v-if="formError" class="cfg-danger">{{ formError }}</p>
        <div class="bas-form-grid">
          <CfgField
            v-for="field in visibleFields"
            :key="field.key"
            :label="field.label"
            :required="field.required"
            :hint="field.hint"
            :error="errors[field.key] ?? ''"
            :class="field.full ? 'bas-field--full' : ''"
          >
            <select
              v-if="field.type === 'select'"
              class="cfg-select"
              :value="draftText(field.key)"
              @change="setDraft(field.key, $event)"
            >
              <option v-for="option in field.options ?? []" :key="String(option.value)" :value="String(option.value ?? '')">
                {{ option.label }}
              </option>
            </select>
            <textarea
              v-else-if="field.type === 'textarea'"
              class="cfg-textarea"
              rows="2"
              :placeholder="field.placeholder ?? '选填'"
              :value="draftText(field.key)"
              @input="setDraft(field.key, $event)"
            />
            <label v-else-if="field.type === 'checkbox'" class="cfg-check bas-field__check">
              <input type="checkbox" :checked="draftBool(field.key)" @change="toggleDraft(field.key, $event)" />
              <span>{{ field.placeholder ?? '启用' }}</span>
            </label>
            <div v-else-if="field.type === 'number'" class="bas-field__num">
              <input
                class="cfg-input"
                type="number"
                :min="field.min"
                :step="field.step ?? 'any'"
                :placeholder="field.placeholder ?? '0'"
                :value="draftText(field.key)"
                @input="setDraft(field.key, $event)"
              />
              <span v-if="field.suffix" class="cfg-muted">{{ field.suffix }}</span>
            </div>
            <input
              v-else
              class="cfg-input"
              :type="field.type === 'date' ? 'date' : 'text'"
              :placeholder="field.placeholder ?? ''"
              :value="draftText(field.key)"
              @input="setDraft(field.key, $event)"
            />
          </CfgField>
        </div>
      </div>
      <template #footer>
        <CfgButton @click="drawerOpen = false">取消</CfgButton>
        <CfgButton variant="primary" icon="save" :loading="saving" @click="save">保存</CfgButton>
      </template>
    </AppDrawer>

    <!-- 删除确认 -->
    <AppDrawer
      :open="delOpen"
      :title="`删除${noun} · ${rowTitle(delRow)}`"
      :width="400"
      :loading="delSaving"
      show-footer
      @close="delOpen = false"
    >
      <div class="cfg-stack">
        <p class="cfg-muted">
          {{ deleteHint ?? '删除后不可恢复；若已被业务单据引用，后端会拒绝并说明原因。' }}
        </p>
        <table class="cfg-table">
          <tbody>
            <tr v-for="item in delSummary" :key="item.key">
              <th>{{ item.label }}</th>
              <td>{{ item.value }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="delError" class="cfg-danger">{{ delError }}</p>
        <RouterLink v-if="delError && refLink && refTarget" :to="refTarget" class="cfg-link">
          {{ refLink.label }}
        </RouterLink>
      </div>
      <template #footer>
        <CfgButton @click="delOpen = false">取消</CfgButton>
        <CfgButton variant="danger" icon="trash" :loading="delSaving" @click="confirmDelete">确认删除</CfgButton>
      </template>
    </AppDrawer>
  </CfgLayout>
</template>
