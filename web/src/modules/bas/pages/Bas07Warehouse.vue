<script setup lang="ts">
/**
 * BAS-07 仓库与库位 —— 双栏常驻工作台。
 *
 * 左栏是仓库列表，右栏是该仓库的库位清单（可原地增删改）。仓库与库位是典型的
 * 「主表 + 短期子表」关系：库位数量不多、几乎总是跟仓库一起维护，所以不做
 * 二级页面，直接右栏内联编辑，配 400px 小抽屉。
 *
 * 数据来源注意两点：
 * 1. `locationCount` / `stockQty` 是后端 `list_page` 算好的富化字段，别在前端
 *    拿 `locations.length` 顶替——列表接口不返回 `locations`。
 * 2. 库位有自己的资源根 `/locations`，删除库位走 `locationApi.remove`，
 *    不是 `warehouseApi`；写操作之后要重新拉仓库详情，否则右栏还是旧的。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useToast } from '@/composables/useToast'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import { emptyPage } from '@/services/masterApi'
import { locationApi, masterOptions, warehouseApi } from '@/services/masterDataApi'
import type {
  LocationRow,
  MasterOption,
  PageData,
  WarehousePayload,
  WarehouseRow,
} from '@/services/masterDataTypes'
import {
  STATUS_LABELS,
  STATUS_OPTIONS,
  WAREHOUSE_TYPE_LABELS,
} from '@/services/masterDataTypes'
import { deptsApi } from '@/services/sysApi'
import '@/modules/cfg/cfg.css'
import '@/modules/bas/bas.css'

import BasEmptyHint from '../components/BasEmptyHint.vue'
import BasFlag from '../components/BasFlag.vue'
import BasStats from '../components/BasStats.vue'
import BasStatusTag from '../components/BasStatusTag.vue'
import { qtyText } from '../format'
import type { BasStatItem } from '../types'

const toast = useToast()

const TYPE_OPTIONS = Object.entries(WAREHOUSE_TYPE_LABELS).map(([value, label]) => ({
  value,
  label,
}))

function typeText(type?: string | null): string {
  if (!type) return '未分类'
  return WAREHOUSE_TYPE_LABELS[type] ?? type
}

/* ------------------------------------------------------------------ 仓库列表 */
const filters = reactive({ keyword: '', status: '' })
const page = ref(1)
const PAGE_SIZE = 50

const {
  data: pageData,
  loading,
  error,
  reload,
} = useAsyncData<PageData<WarehouseRow>>(
  () =>
    warehouseApi.list({
      page: page.value,
      pageSize: PAGE_SIZE,
      keyword: filters.keyword.trim(),
      status: filters.status,
    }),
  emptyPage<WarehouseRow>(PAGE_SIZE),
)

const rows = computed(() => pageData.value.list)
const total = computed(() => pageData.value.total)

const stats = computed<BasStatItem[]>(() => {
  const list = rows.value
  return [
    { key: 'wh', label: '仓库数', value: total.value, unit: '个', icon: 'factory', tone: 'brand' },
    {
      key: 'loc',
      label: '库位数',
      value: list.reduce((acc, row) => acc + Number(row.locationCount ?? 0), 0),
      unit: '个',
      icon: 'grid',
    },
    {
      key: 'default',
      label: '默认仓',
      value: list.filter((row) => Number(row.isDefault) === 1).length,
      unit: '个',
      icon: 'star',
    },
    {
      key: 'stock',
      label: '有库存仓',
      value: list.filter((row) => Number(row.stockQty ?? 0) > 0).length,
      unit: '个',
      icon: 'box',
    },
  ]
})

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

/* ------------------------------------------------------------------ 仓库详情 */
const selectedId = ref<number | null>(null)
const detail = ref<WarehouseRow | null>(null)
const detailLoading = ref(false)
const detailError = ref('')

const detailLocations = computed<LocationRow[]>(() => detail.value?.locations ?? [])

/** 详情接口不返回 `stockQty`/`locationCount` 这两个富化字段，缺的时候回落到列表行。 */
const selectedRow = computed<WarehouseRow | null>(
  () => rows.value.find((row) => row.id === selectedId.value) ?? null,
)
const currentStock = computed(() => detail.value?.stockQty ?? selectedRow.value?.stockQty ?? 0)
const currentLocationCount = computed(
  () => detail.value?.locationCount ?? selectedRow.value?.locationCount ?? detailLocations.value.length,
)

async function loadDetail(id: number): Promise<void> {
  detailLoading.value = true
  detailError.value = ''
  try {
    detail.value = await warehouseApi.detail(id)
  } catch (err) {
    detail.value = null
    detailError.value = errorMessage(err)
  } finally {
    detailLoading.value = false
  }
}

function select(row: WarehouseRow): void {
  if (selectedId.value === row.id && detail.value) return
  selectedId.value = row.id
  void loadDetail(row.id)
}

watch(rows, (list) => {
  if (list.length === 0) {
    selectedId.value = null
    detail.value = null
    return
  }
  if (list.some((row) => row.id === selectedId.value)) return
  const first = list[0]
  if (!first) return
  selectedId.value = first.id
  void loadDetail(first.id)
})

/** 库位变动后只刷新当前仓库详情 + 列表计数，不动选中项。 */
async function refreshDetail(): Promise<void> {
  const id = selectedId.value
  if (id === null) return
  await loadDetail(id)
  await reload()
}

/* ------------------------------------------------------------------ 下拉选项 */
const employeeOptions = ref<MasterOption[]>([])
const deptOptions = ref<MasterOption[]>([])
const optionError = ref('')

async function loadOptions(): Promise<void> {
  optionError.value = ''
  const [employees, depts] = await Promise.allSettled([
    masterOptions('employee', '', 300),
    deptsApi.tree(),
  ])
  if (employees.status === 'fulfilled') employeeOptions.value = employees.value
  if (depts.status === 'fulfilled') {
    // 部门是树结构，这里只需要「能选到任意层级」，拍平即可
    const flat: MasterOption[] = []
    const walk = (nodes: Array<{ id: number; name: string; code?: string; children?: unknown[] }>): void => {
      for (const node of nodes) {
        flat.push({ id: node.id, code: node.code ?? null, label: node.name })
        if (Array.isArray(node.children)) walk(node.children as never)
      }
    }
    walk(depts.value)
    deptOptions.value = flat
  }
  if (employees.status === 'rejected' || depts.status === 'rejected') {
    optionError.value = '部门 / 负责人下拉加载失败，可稍后点「刷新」重试'
  }
}

/* ------------------------------------------------------------------ 仓库表单 */
interface WarehouseForm {
  id: number | null
  code: string
  name: string
  type: string
  address: string
  deptId: number | null
  managerEmployeeId: number | null
  isDefault: boolean
  status: string
  remark: string
}

function blankForm(): WarehouseForm {
  return {
    id: null,
    code: '',
    name: '',
    type: 'RAW',
    address: '',
    deptId: null,
    managerEmployeeId: null,
    isDefault: false,
    status: 'ACTIVE',
    remark: '',
  }
}

const formOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const form = reactive<WarehouseForm>(blankForm())

const isEdit = computed(() => form.id !== null)
const formTitle = computed(() =>
  isEdit.value ? `编辑仓库 · ${form.code}` : '新建仓库',
)

function openCreate(): void {
  Object.assign(form, blankForm())
  formError.value = ''
  formOpen.value = true
}

function openEdit(): void {
  const row = detail.value
  if (!row) return
  Object.assign(form, {
    id: row.id,
    code: row.code,
    name: row.name,
    type: row.type ?? 'RAW',
    address: row.address ?? '',
    deptId: row.deptId ?? null,
    managerEmployeeId: row.managerEmployeeId ?? null,
    isDefault: Number(row.isDefault) === 1,
    status: row.status,
    remark: row.remark ?? '',
  })
  formError.value = ''
  formOpen.value = true
}

function validate(): string {
  if (!form.code.trim()) return '请填写仓库编码'
  if (!form.name.trim()) return '请填写仓库名称'
  return ''
}

function toPayload(): WarehousePayload {
  return {
    code: form.code.trim(),
    name: form.name.trim(),
    type: form.type,
    address: form.address.trim() || null,
    deptId: form.deptId,
    managerEmployeeId: form.managerEmployeeId,
    isDefault: form.isDefault,
    status: form.status,
    remark: form.remark.trim() || null,
  }
}

async function save(): Promise<void> {
  const invalid = validate()
  if (invalid) {
    formError.value = invalid
    return
  }
  saving.value = true
  formError.value = ''
  const payload = toPayload()
  try {
    if (form.id === null) {
      const created = await warehouseApi.create(payload)
      formOpen.value = false
      selectedId.value = created.id
      detail.value = created
      toast.success(`仓库「${created.code}」已创建`)
      await reload()
    } else {
      const updated = await warehouseApi.update(form.id, payload)
      formOpen.value = false
      detail.value = updated
      toast.success(`仓库「${updated.code}」已更新`)
      await reload()
    }
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 仓库删除 */
const delOpen = ref(false)
const delSaving = ref(false)
const delError = ref('')

function openDelete(): void {
  delError.value = ''
  delOpen.value = true
}

async function confirmDelete(): Promise<void> {
  const row = detail.value
  if (!row) return
  delSaving.value = true
  delError.value = ''
  try {
    await warehouseApi.remove(row.id)
    delOpen.value = false
    detail.value = null
    selectedId.value = null
    toast.success(`仓库「${row.code}」已删除`)
    await reload()
  } catch (err) {
    delError.value = errorMessage(err)
  } finally {
    delSaving.value = false
  }
}

/* ------------------------------------------------------------------ 库位内联编辑 */
interface LocationForm {
  id: number | null
  code: string
  name: string
  status: string
  remark: string
}

function blankLocation(): LocationForm {
  return { id: null, code: '', name: '', status: 'ACTIVE', remark: '' }
}

const locOpen = ref(false)
const locSaving = ref(false)
const locError = ref('')
const locForm = reactive<LocationForm>(blankLocation())

const locTitle = computed(() =>
  locForm.id === null ? '新建库位' : `编辑库位 · ${locForm.code}`,
)

function openLocationCreate(): void {
  Object.assign(locForm, blankLocation())
  locError.value = ''
  locOpen.value = true
}

function openLocationEdit(row: LocationRow): void {
  Object.assign(locForm, {
    id: row.id,
    code: row.code,
    name: row.name,
    status: row.status,
    remark: row.remark ?? '',
  })
  locError.value = ''
  locOpen.value = true
}

async function saveLocation(): Promise<void> {
  const warehouseId = selectedId.value
  if (warehouseId === null) return
  if (!locForm.code.trim()) {
    locError.value = '请填写库位编码'
    return
  }
  if (!locForm.name.trim()) {
    locError.value = '请填写库位名称'
    return
  }
  locSaving.value = true
  locError.value = ''
  const payload = {
    code: locForm.code.trim(),
    name: locForm.name.trim(),
    warehouseId,
    status: locForm.status,
    remark: locForm.remark.trim() || null,
  }
  try {
    if (locForm.id === null) {
      await locationApi.create(payload)
      toast.success(`库位「${payload.code}」已创建`)
    } else {
      await locationApi.update(locForm.id, payload)
      toast.success(`库位「${payload.code}」已更新`)
    }
    locOpen.value = false
    await refreshDetail()
  } catch (err) {
    locError.value = errorMessage(err)
  } finally {
    locSaving.value = false
  }
}

const locDelOpen = ref(false)
const locDelSaving = ref(false)
const locDelError = ref('')
const locDelRow = ref<LocationRow | null>(null)

function openLocationDelete(row: LocationRow): void {
  locDelRow.value = row
  locDelError.value = ''
  locDelOpen.value = true
}

async function confirmLocationDelete(): Promise<void> {
  const row = locDelRow.value
  if (!row) return
  locDelSaving.value = true
  locDelError.value = ''
  try {
    await locationApi.remove(row.id)
    locDelOpen.value = false
    locDelRow.value = null
    toast.success(`库位「${row.code}」已删除`)
    await refreshDetail()
  } catch (err) {
    locDelError.value = errorMessage(err)
  } finally {
    locDelSaving.value = false
  }
}

/* ------------------------------------------------------------------ 初始化 */
function reloadAll(): void {
  void reload()
}

onMounted(() => {
  void loadOptions()
  void reload()
})
</script>

<template>
  <CfgLayout
    page-id="BAS-07"
    :loading="loading && rows.length === 0"
    :error="error"
    @retry="reloadAll"
  >
    <template #head>
      <span class="cfg-strong">仓库与库位</span>
      <span class="cfg-muted">
        共 {{ total }} 个仓库 · 左栏选仓库，右栏维护它的库位 · 库存数量来自实时台账
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建仓库</CfgButton>
      <CfgButton icon="refresh" @click="reloadAll">刷新</CfgButton>
    </template>

    <!-- 左栏 -->
    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          仓库列表
          <span class="cfg-muted">共 {{ total }} 条</span>
        </div>
        <div class="cfg-panel__body" style="padding-bottom: 0">
          <div class="cfg-stack">
            <input
              v-model="filters.keyword"
              class="cfg-input"
              type="search"
              placeholder="仓库编码 / 名称，回车查询"
              @keyup.enter="applyFilters"
            />
            <select v-model="filters.status" class="cfg-select" @change="applyFilters">
              <option value="">全部状态</option>
              <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
                {{ item.label }}
              </option>
            </select>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>

        <div class="bas-rail">
          <button
            v-for="row in rows"
            :key="row.id"
            type="button"
            class="bas-rail__item"
            :class="row.id === selectedId ? 'is-active' : ''"
            @click="select(row)"
          >
            <span class="bas-rail__main">
              <span class="bas-rail__name">{{ row.name }}</span>
              <BasFlag :on="Number(row.isDefault) === 1" on-label="默认" />
            </span>
            <span class="bas-rail__meta">
              <span class="bas-code">{{ row.code }}</span>
              <span>{{ typeText(row.type) }}</span>
              <span>{{ row.locationCount ?? 0 }} 库位</span>
              <span>{{ qtyText(row.stockQty) }} 库存</span>
            </span>
          </button>
          <p v-if="rows.length === 0" class="bas-rail__empty">没有符合条件的仓库</p>
        </div>
      </div>
    </template>

    <!-- 右栏 -->
    <div class="cfg-stack" style="gap: 12px">
      <BasStats variant="strip" :items="stats" :loading="loading" />

      <div v-if="detailError" class="cfg-alert">
        <span class="cfg-alert__text">{{ detailError }}</span>
      </div>

      <div v-else-if="detailLoading" class="bas-empty">
        <p class="bas-empty__title">正在加载仓库详情…</p>
      </div>

      <div v-else-if="!detail" class="cfg-panel">
        <div class="cfg-panel__body">
          <BasEmptyHint
            icon="factory"
            title="还没有选中仓库"
            hint="在左栏点一个仓库维护库位；没有数据时点右上角「新建仓库」。"
          />
        </div>
      </div>

      <template v-else>
        <div class="cfg-panel">
          <div class="cfg-panel__head">
            仓库详情
            <span class="cfg-muted">{{ detail.code }}</span>
          </div>
          <div class="cfg-panel__body">
            <div class="bas-detail">
              <div class="bas-detail__bar">
                <div class="bas-detail__title">
                  <h3>{{ detail.name }}</h3>
                  <span class="bas-chip">{{ typeText(detail.type) }}</span>
                  <BasFlag :on="Number(detail.isDefault) === 1" on-label="默认仓" />
                  <BasStatusTag :status="detail.status" />
                </div>
                <div class="bas-detail__actions">
                  <CfgButton icon="edit" @click="openEdit">编辑仓库</CfgButton>
                  <CfgButton icon="trash" @click="openDelete">删除仓库</CfgButton>
                </div>
              </div>

              <div class="bas-detail__grid">
                <div class="cfg-kv">
                  <span class="cfg-kv__label">仓库地址</span>
                  <span class="cfg-kv__value">{{ detail.address || '—' }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">所属部门</span>
                  <span class="cfg-kv__value">
                    {{ deptOptions.find((item) => item.id === detail?.deptId)?.label ?? '—' }}
                  </span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">负责人</span>
                  <span class="cfg-kv__value">
                    {{ employeeOptions.find((item) => item.id === detail?.managerEmployeeId)?.label ?? '—' }}
                  </span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">库位数</span>
                  <span class="cfg-kv__value">{{ currentLocationCount }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">当前库存</span>
                  <span class="cfg-kv__value">{{ qtyText(currentStock) }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">备注</span>
                  <span class="cfg-kv__value">{{ detail.remark || '—' }}</span>
                </div>
              </div>
            </div>
          </div>

          <div class="cfg-panel__body" style="padding-top: 0">
            <div class="cfg-toolbar" style="justify-content: space-between; align-items: center">
              <span class="cfg-strong">库位（{{ detailLocations.length }}）</span>
              <CfgButton icon="plus" @click="openLocationCreate">新增库位</CfgButton>
            </div>
            <div class="bas-crud__wrap" style="max-height: 320px">
              <table class="cfg-table">
                <thead>
                  <tr>
                    <th style="width: 140px">库位编码</th>
                    <th>库位名称</th>
                    <th style="width: 90px">状态</th>
                    <th style="width: 120px">备注</th>
                    <th style="width: 120px; text-align: right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in detailLocations" :key="row.id">
                    <td class="cfg-mono">{{ row.code }}</td>
                    <td>{{ row.name }}</td>
                    <td><BasStatusTag :status="row.status" /></td>
                    <td class="cfg-muted">{{ row.remark || '—' }}</td>
                    <td>
                      <div class="cfg-ops" style="justify-content: flex-end">
                        <button class="cfg-link" type="button" @click="openLocationEdit(row)">编辑</button>
                        <button class="cfg-link cfg-link--danger" type="button" @click="openLocationDelete(row)">
                          删除
                        </button>
                      </div>
                    </td>
                  </tr>
                  <tr v-if="detailLocations.length === 0">
                    <td colspan="5">
                      <span class="cfg-muted">这个仓库还没有库位，点「新增库位」开始维护。</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="cfg-muted" style="margin-top: 8px">
              库位只在其所属仓库下可见；有库存的库位后端会拒绝删除。
            </p>
          </div>
        </div>
      </template>
    </div>
  </CfgLayout>

  <!-- 仓库抽屉 -->
  <AppDrawer
    :open="formOpen"
    :title="formTitle"
    :width="480"
    show-footer
    :loading="saving"
    @close="formOpen = false"
  >
    <div class="bas-form-grid">
      <CfgField label="仓库编码" required hint="同一租户内唯一，如 WH03">
        <input v-model="form.code" class="cfg-input" placeholder="WH03" maxlength="64" />
      </CfgField>
      <CfgField label="仓库名称" required>
        <input v-model="form.name" class="cfg-input" placeholder="半成品仓" maxlength="100" />
      </CfgField>
      <CfgField label="仓库类型" hint="影响默认出入库策略">
        <select v-model="form.type" class="cfg-select">
          <option v-for="item in TYPE_OPTIONS" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="状态">
        <select v-model="form.status" class="cfg-select">
          <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="所属部门" hint="留空表示全厂共用">
        <select v-model="form.deptId" class="cfg-select">
          <option :value="null">不指定</option>
          <option v-for="item in deptOptions" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </CfgField>
      <CfgField label="负责人" hint="留空表示暂不指定">
        <select v-model="form.managerEmployeeId" class="cfg-select">
          <option :value="null">不指定</option>
          <option v-for="item in employeeOptions" :key="item.id" :value="item.id">
            {{ item.code }} {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="仓库地址" class="bas-field--full">
        <input v-model="form.address" class="cfg-input" placeholder="选填" maxlength="200" />
      </CfgField>
      <CfgField label="默认仓" hint="同一租户只应有一个默认仓" class="bas-field--full">
        <label class="cfg-check">
          <input v-model="form.isDefault" type="checkbox" />
          <span>设为默认仓库</span>
        </label>
      </CfgField>
      <CfgField label="备注" class="bas-field--full">
        <input v-model="form.remark" class="cfg-input" placeholder="选填" maxlength="200" />
      </CfgField>
    </div>

    <p v-if="optionError" class="cfg-muted" style="margin-top: 12px">{{ optionError }}</p>
    <p v-if="formError" class="cfg-danger" style="margin-top: 12px">{{ formError }}</p>

    <template #footer>
      <CfgButton :disabled="saving" @click="formOpen = false">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" @click="save">保存</CfgButton>
    </template>
  </AppDrawer>

  <!-- 仓库删除 -->
  <AppDrawer
    :open="delOpen"
    :title="detail ? `删除仓库 · ${detail.code}` : '删除仓库'"
    :width="480"
    show-footer
    :loading="delSaving"
    @close="delOpen = false"
  >
    <p class="cfg-muted">删除后仓库及其库位会一起失效；仓库还有库存或已被单据引用时，后端会拒绝删除。</p>
    <table v-if="detail" class="cfg-table" style="margin-top: 12px">
      <tbody>
        <tr>
          <th style="width: 120px">仓库编码</th>
          <td>{{ detail.code }}</td>
        </tr>
        <tr>
          <th>仓库名称</th>
          <td>{{ detail.name }}</td>
        </tr>
        <tr>
          <th>库位数</th>
          <td>{{ currentLocationCount }}</td>
        </tr>
        <tr>
          <th>当前库存</th>
          <td>{{ qtyText(currentStock) }}</td>
        </tr>
      </tbody>
    </table>
    <p v-if="delError" class="cfg-danger" style="margin-top: 12px">{{ delError }}</p>

    <template #footer>
      <CfgButton :disabled="delSaving" @click="delOpen = false">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="delSaving" @click="confirmDelete">
        确认删除
      </CfgButton>
    </template>
  </AppDrawer>

  <!-- 库位抽屉 -->
  <AppDrawer
    :open="locOpen"
    :title="locTitle"
    :width="400"
    show-footer
    :loading="locSaving"
    @close="locOpen = false"
  >
    <div class="cfg-stack">
      <CfgField label="库位编码" required hint="同一仓库内唯一，如 A-02">
        <input v-model="locForm.code" class="cfg-input" placeholder="A-02" maxlength="64" />
      </CfgField>
      <CfgField label="库位名称" required>
        <input v-model="locForm.name" class="cfg-input" placeholder="A 区 02 货位" maxlength="100" />
      </CfgField>
      <CfgField label="状态">
        <select v-model="locForm.status" class="cfg-select">
          <option v-for="item in STATUS_OPTIONS" :key="String(item.value)" :value="item.value">
            {{ item.label }}
          </option>
        </select>
      </CfgField>
      <CfgField label="备注">
        <input v-model="locForm.remark" class="cfg-input" placeholder="选填" maxlength="200" />
      </CfgField>
    </div>
    <p v-if="locError" class="cfg-danger" style="margin-top: 12px">{{ locError }}</p>

    <template #footer>
      <CfgButton :disabled="locSaving" @click="locOpen = false">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="locSaving" @click="saveLocation">保存</CfgButton>
    </template>
  </AppDrawer>

  <!-- 库位删除 -->
  <AppDrawer
    :open="locDelOpen"
    :title="locDelRow ? `删除库位 · ${locDelRow.code}` : '删除库位'"
    :width="400"
    show-footer
    :loading="locDelSaving"
    @close="locDelOpen = false"
  >
    <p class="cfg-muted">删除后该库位不再可用。若库位上仍有库存或已被单据引用，后端会拒绝删除。</p>
    <table v-if="locDelRow" class="cfg-table" style="margin-top: 12px">
      <tbody>
        <tr>
          <th style="width: 100px">库位编码</th>
          <td>{{ locDelRow.code }}</td>
        </tr>
        <tr>
          <th>库位名称</th>
          <td>{{ locDelRow.name }}</td>
        </tr>
        <tr>
          <th>状态</th>
          <td>{{ STATUS_LABELS[locDelRow.status] ?? locDelRow.status }}</td>
        </tr>
      </tbody>
    </table>
    <p v-if="locDelError" class="cfg-danger" style="margin-top: 12px">{{ locDelError }}</p>

    <template #footer>
      <CfgButton :disabled="locDelSaving" @click="locDelOpen = false">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="locDelSaving" @click="confirmLocationDelete">
        确认删除
      </CfgButton>
    </template>
  </AppDrawer>
</template>
