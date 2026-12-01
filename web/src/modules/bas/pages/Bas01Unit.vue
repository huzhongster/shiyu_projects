<script setup lang="ts">
/**
 * BAS-01 计量单位（F-PLT-002）
 *
 * 接口：
 * - `GET /units`            分页列表（keyword / dimension / status）
 * - `GET /units/options`    下拉选项
 * - `GET /units/{id}/usage` 被引用情况——删除守卫，被产品引用时不允许删除
 * - `POST /units`、`PUT /units/{id}`、`DELETE /units/{id}`
 *
 * 换算口径（与 `app/services/uom.py` 一致）：1 辅助单位 = `rate` × 1 同类别的基准单位，
 * 因此「卷 → 米」只能是 LENGTH + LENGTH；跨类别一律被后端以 40001 拒掉。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useToast } from '@/composables/useToast'
import {
  CONVERT_TYPE_LABELS,
  DIMENSION_LABELS,
  DIMENSION_OPTIONS,
  STATUS_LABELS,
  emptyPage,
  masterApi,
} from '@/services/masterApi'
import type { PageData, UnitRow, UnitUsage } from '@/services/masterApi'
import { downloadCsv } from '@/services/reportApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/bas/bas.css'

const toast = useToast()

/* ------------------------------------------------------------------ 查询 */
const filters = reactive({ keyword: '', dimension: '', status: '' })
const page = ref(1)
const pageSize = ref(20)

const {
  data: pageData,
  loading,
  error,
  reload,
} = useAsyncData<PageData<UnitRow>>(
  () => masterApi.units({
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword.trim(),
    dimension: filters.dimension,
    status: filters.status,
  }),
  emptyPage<UnitRow>(20),
)

const rows = computed(() => pageData.value.list)
const total = computed(() => pageData.value.total)
const activeCount = computed(() => rows.value.filter((row) => row.status === 'ACTIVE').length)
const entryCount = computed(() => rows.value.filter((row) => Boolean(row.allowEntry)).length)

function applyFilters(): void {
  page.value = 1
  void reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.dimension = ''
  filters.status = ''
  page.value = 1
  void reload()
}

function reloadAll(): void {
  void reload()
}

const columns: TableColumn[] = [
  { key: 'code', title: '编码', width: 110, primary: true },
  { key: 'name', title: '名称', width: 130 },
  { key: 'dimension', title: '计量类别', width: 110 },
  { key: 'rate', title: '换算率', width: 110, align: 'right', type: 'number' },
  { key: 'decimalPlaces', title: '小数位', width: 80, align: 'right', type: 'number' },
  { key: 'convertType', title: '换算方式', width: 110 },
  { key: 'allowEntry', title: '可录入', width: 90 },
  { key: 'status', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 130, fixed: 'right' },
]

function dimensionLabel(value: unknown): string {
  return DIMENSION_LABELS[String(value)] ?? String(value ?? '—')
}

function convertTypeLabel(value: unknown): string {
  return CONVERT_TYPE_LABELS[String(value)] ?? String(value ?? '—')
}

function ratioText(row: UnitRow): string {
  const unit = row.name
  if (row.isBase) return `1 ${unit} = 基准单位`
  return `1 ${unit} = ${row.rate} ${DIMENSION_LABELS[row.dimension] ?? ''}基准`.trim()
}

function exportCsv(): void {
  const headers = ['编码', '名称', '计量类别', '换算率', '小数位', '换算方式', '可录入', '状态']
  const keys = ['code', 'name', 'dimension', 'rate', 'decimalPlaces', 'convertType', 'allowEntry', 'status']
  const data = rows.value.map((row) => ({
    ...row,
    dimension: dimensionLabel(row.dimension),
    convertType: convertTypeLabel(row.convertType),
    allowEntry: row.allowEntry ? '是' : '否',
    status: STATUS_LABELS[row.status] ?? row.status,
  }))
  downloadCsv('计量单位.csv', headers, keys, data)
  toast.success(`已导出当前筛选下第 ${page.value} 页 ${data.length} 条单位`)
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
interface UnitForm {
  id: number | null
  code: string
  name: string
  dimension: string
  rate: string
  decimalPlaces: string
  convertType: string
  allowEntry: boolean
  status: string
  remark: string
  version: number | undefined
}

function blankForm(): UnitForm {
  return {
    id: null,
    code: '',
    name: '',
    dimension: 'COUNT',
    rate: '1',
    decimalPlaces: '0',
    convertType: 'FIXED',
    allowEntry: true,
    status: 'ACTIVE',
    remark: '',
    version: undefined,
  }
}

const formOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const form = reactive<UnitForm>(blankForm())

const isEdit = computed(() => form.id !== null)
const formTitle = computed(() => (isEdit.value ? `编辑单位 · ${form.name}` : '新建计量单位'))

function openCreate(): void {
  Object.assign(form, blankForm())
  formError.value = ''
  formOpen.value = true
}

function openEdit(row: UnitRow): void {
  Object.assign(form, {
    id: row.id,
    code: row.code,
    name: row.name,
    dimension: row.dimension,
    rate: String(row.rate),
    decimalPlaces: String(row.decimalPlaces),
    convertType: row.convertType || 'FIXED',
    allowEntry: Boolean(row.allowEntry),
    status: row.status,
    remark: row.remark ?? '',
    version: row.version,
  })
  formError.value = ''
  formOpen.value = true
}

function validate(): string {
  if (!form.code.trim()) return '请填写单位编码'
  if (!form.name.trim()) return '请填写单位名称'
  const rate = Number(form.rate)
  if (!Number.isFinite(rate) || rate <= 0) return '换算率必须大于 0'
  const places = Number(form.decimalPlaces)
  if (!Number.isInteger(places) || places < 0 || places > 6) return '小数位数必须是 0~6 的整数'
  return ''
}

async function save(): Promise<void> {
  const invalid = validate()
  if (invalid) {
    formError.value = invalid
    return
  }
  saving.value = true
  formError.value = ''
  const payload = {
    code: form.code.trim(),
    name: form.name.trim(),
    dimension: form.dimension,
    rate: Number(form.rate),
    decimalPlaces: Number(form.decimalPlaces),
    convertType: form.convertType,
    allowEntry: form.allowEntry ? 1 : 0,
    status: form.status,
    remark: form.remark.trim() || null,
    ...(isEdit.value && form.version !== undefined ? { version: form.version } : {}),
  }
  try {
    if (form.id === null) {
      await masterApi.createUnit(payload)
      toast.success(`单位「${payload.name}」已创建`)
    } else {
      await masterApi.updateUnit(form.id, payload)
      toast.success(`单位「${payload.name}」已更新`)
    }
    formOpen.value = false
    await reload()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 删除守卫 */
const delOpen = ref(false)
const delTarget = ref<UnitRow | null>(null)
const delUsage = ref<UnitUsage | null>(null)
const delLoading = ref(false)
const delSaving = ref(false)
const delError = ref('')

const delBlocked = computed(() => Boolean(delUsage.value?.used))

async function openDelete(row: UnitRow): Promise<void> {
  delTarget.value = row
  delUsage.value = null
  delError.value = ''
  delOpen.value = true
  delLoading.value = true
  try {
    delUsage.value = await masterApi.unitUsage(row.id)
  } catch (err) {
    delError.value = errorMessage(err)
  } finally {
    delLoading.value = false
  }
}

async function confirmDelete(): Promise<void> {
  const target = delTarget.value
  if (!target || delBlocked.value) return
  delSaving.value = true
  delError.value = ''
  try {
    await masterApi.deleteUnit(target.id)
    toast.success(`单位「${target.name}」已删除`)
    delOpen.value = false
    await reload()
  } catch (err) {
    delError.value = errorMessage(err)
  } finally {
    delSaving.value = false
  }
}

onMounted(reloadAll)
</script>

<template>
  <CfgLayout
    page-id="BAS-01"
    :loading="loading && rows.length === 0"
    :error="error"
    @retry="reloadAll"
  >
    <template #head>
      <span class="cfg-strong">计量单位</span>
      <span class="cfg-muted">
        共 {{ total }} 个 · 本页启用 {{ activeCount }} 个 · 可录入 {{ entryCount }} 个 ·
        口径：1 辅助单位 = 换算率 × 1 同类别基准单位
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建单位</CfgButton>
      <CfgButton icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton icon="file" @click="exportCsv">导出 CSV</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="编码 / 名称">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="计量类别">
              <select v-model="filters.dimension" class="cfg-select" @change="applyFilters">
                <option value="">全部类别</option>
                <option v-for="code in DIMENSION_OPTIONS" :key="code" :value="code">
                  {{ DIMENSION_LABELS[code] }}（{{ code }}）
                </option>
              </select>
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option value="ACTIVE">启用</option>
                <option value="INACTIVE">停用</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">换算规则</div>
        <div class="cfg-panel__body">
          <p class="bas-hint">
            换算率以<b>基准单位</b>为分母：<b>1 卷 = 500 米</b> 即「卷」的
            <b>rate = 500</b>、类别 <b>LENGTH</b>。
            跨类别（件 → 千克）不会被接受；换率变更只影响之后的单据，历史单据按
            <b>unit_rate_snapshot</b> 保持原值。
          </p>
          <p class="cfg-muted" style="margin-top: 8px">
            已被产品引用的单位不能删除——点「删除」会先查引用数。
          </p>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        单位列表
        <span class="cfg-muted">共 {{ total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows"
          :columns="columns"
          row-key="id"
          :loading="loading"
          empty="没有符合条件的计量单位"
          testid="bas-units"
          :page-start="(pageData.page - 1) * pageData.pageSize"
        >
          <template #cell-name="{ row }">
            <div>{{ row.name }}</div>
            <div class="cfg-muted">{{ ratioText(row) }}</div>
          </template>
          <template #cell-dimension="{ row }">
            {{ dimensionLabel(row.dimension) }}
            <span class="cfg-muted">（{{ row.dimension }}）</span>
          </template>
          <template #cell-rate="{ row }">
            <span class="bas-ratio">
              {{ row.rate }}
              <span v-if="row.isBase" class="bas-flag">基准</span>
            </span>
          </template>
          <template #cell-convertType="{ row }">{{ convertTypeLabel(row.convertType) }}</template>
          <template #cell-allowEntry="{ row }">
            <AppTag v-if="row.allowEntry" tone="done" size="sm" dot>可录入</AppTag>
            <AppTag v-else tone="neutral" size="sm" dot>仅换算</AppTag>
          </template>
          <template #cell-status="{ row }">
            <AppTag :tone="row.status === 'ACTIVE' ? 'done' : 'neutral'" size="sm" dot>
              {{ STATUS_LABELS[row.status] ?? row.status }}
            </AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <button class="cfg-link" type="button" @click="openEdit(row)">编辑</button>
              <button class="cfg-link cfg-link--danger" type="button" @click="openDelete(row)">
                删除
              </button>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="total"
          @change="reload()"
        />
      </div>
    </div>
  </CfgLayout>

  <!-- 新建 / 编辑抽屉 -->
  <AppDrawer
    :open="formOpen"
    :title="formTitle"
    :width="480"
    show-footer
    :loading="saving"
    @close="formOpen = false"
  >
    <div class="bas-form-grid">
      <CfgField label="单位编码" required hint="大写字母 / 数字，如 ROLL">
        <input v-model="form.code" class="cfg-input" placeholder="ROLL" maxlength="32" />
      </CfgField>
      <CfgField label="单位名称" required>
        <input v-model="form.name" class="cfg-input" placeholder="卷" maxlength="32" />
      </CfgField>
      <CfgField label="计量类别" required hint="决定能与哪些单位互换">
        <select v-model="form.dimension" class="cfg-select">
          <option v-for="code in DIMENSION_OPTIONS" :key="code" :value="code">
            {{ DIMENSION_LABELS[code] }}（{{ code }}）
          </option>
        </select>
      </CfgField>
      <CfgField label="换算方式">
        <select v-model="form.convertType" class="cfg-select">
          <option value="FIXED">固定换算（FIXED）</option>
          <option value="FLOAT">浮动换算（FLOAT）</option>
        </select>
      </CfgField>
      <CfgField label="换算率" required hint="1 本单位 = 换算率 × 1 基准单位">
        <input v-model="form.rate" class="cfg-input" type="number" min="0" step="0.000001" />
      </CfgField>
      <CfgField label="小数位数" hint="0 ~ 6">
        <input v-model="form.decimalPlaces" class="cfg-input" type="number" min="0" max="6" step="1" />
      </CfgField>
      <CfgField label="状态">
        <select v-model="form.status" class="cfg-select">
          <option value="ACTIVE">启用</option>
          <option value="INACTIVE">停用</option>
        </select>
      </CfgField>
      <CfgField label="允许录入" hint="关闭后不出现在单据单位下拉里">
        <label class="cfg-check">
          <input v-model="form.allowEntry" type="checkbox" />
          <span>可作为录入单位</span>
        </label>
      </CfgField>
      <div class="bas-form-grid--full">
        <CfgField label="备注">
          <input v-model="form.remark" class="cfg-input" placeholder="选填" maxlength="200" />
        </CfgField>
      </div>
    </div>
    <p v-if="formError" class="cfg-danger" style="margin-top: 12px">{{ formError }}</p>

    <template #footer>
      <CfgButton :disabled="saving" @click="formOpen = false">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" @click="save">保存</CfgButton>
    </template>
  </AppDrawer>

  <!-- 删除确认（先查引用） -->
  <AppDrawer
    :open="delOpen"
    :title="delTarget ? `删除单位 · ${delTarget.name}` : '删除单位'"
    :width="480"
    show-footer
    :loading="delSaving"
    @close="delOpen = false"
  >
    <p v-if="delLoading" class="cfg-muted">正在检查引用关系…</p>
    <template v-else>
      <p class="cfg-muted">
        删除前会检查该单位是否被产品的主单位或辅助单位引用；被引用时后端返回 40014。
      </p>
      <table v-if="delUsage" class="cfg-table" style="margin-top: 12px">
        <tbody>
          <tr>
            <th style="width: 140px">单位</th>
            <td>{{ delUsage.unitName }}（#{{ delUsage.unitId }}）</td>
          </tr>
          <tr>
            <th>作为主单位的产品数</th>
            <td>{{ delUsage.productCount }}</td>
          </tr>
          <tr>
            <th>作为辅助单位的产品数</th>
            <td>{{ delUsage.auxProductCount }}</td>
          </tr>
          <tr>
            <th>结论</th>
            <td>
              <AppTag v-if="delBlocked" tone="warning" size="sm" dot>不可删除</AppTag>
              <AppTag v-else tone="done" size="sm" dot>可删除</AppTag>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="delBlocked" class="cfg-danger" style="margin-top: 12px">
        该单位仍被 {{ delUsage?.productCount }} 个产品引用，请先在 BAS-02 把产品单位改成别的单位。
      </p>
      <p v-if="delError" class="cfg-danger" style="margin-top: 12px">{{ delError }}</p>
    </template>

    <template #footer>
      <CfgButton :disabled="delSaving" @click="delOpen = false">取消</CfgButton>
      <CfgButton
        variant="primary"
        icon="trash"
        :loading="delSaving"
        :disabled="delLoading || delBlocked"
        @click="confirmDelete"
      >
        确认删除
      </CfgButton>
    </template>
  </AppDrawer>
</template>
