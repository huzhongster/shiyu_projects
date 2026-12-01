<script setup lang="ts">
/**
 * QC-07 抽样方案（QM-003 / QM-010）
 *
 * 数据源：
 * * `GET /quality/sampling/plans`（方案列表）、`GET /quality/sampling/plans/{id}`；
 * * `POST /quality/sampling/preview`（按批量试算样本量与 Ac/Re，不落库）；
 * * `GET /quality/sampling/aql-table`（GB/T 2828.1 字码表与常用 AQL）。
 *
 * 判定口径：批量 → 样本量字码 → 样本量 n → 接受数 Ac（泊松近似，接收概率 ≥ 95%）
 * → 「不良数 ≤ Ac 判合格」。FULL 为全检；FIXED 用固定抽样数。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import { emptyPage, qcAqlApi, toNumber } from '@/services/qcAqlApi'
import type { AqlTable, SamplingPlan, SamplingPlanPayload, SamplingPreview } from '@/services/qcAqlApi'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { Tone } from '@/services/qualityTypes'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'

const store = useAppStore()

const SCOPE_DICT: Record<string, string> = {
  GENERAL: '通用',
  IQC: '来料检验',
  IPQC: '过程巡检',
  FQC: '完工检验',
  OQC: '出货检验',
}
const STATUS_DICT: Record<string, string> = { ACTIVE: '生效中', INACTIVE: '已停用' }
const STATUS_TONES: Record<string, Tone> = { ACTIVE: 'done', INACTIVE: 'idle' }
const SCOPE_OPTIONS = Object.entries(SCOPE_DICT).map(([value, label]) => ({ value, label }))
const LEVEL_OPTIONS = [
  { value: 'I', label: '一般检验水平 I（放宽）' },
  { value: 'II', label: '一般检验水平 II（默认）' },
  { value: 'III', label: '一般检验水平 III（加严）' },
  { value: 'AQL', label: '按 AQL 优先（II 水平）' },
  { value: 'FULL', label: '全检' },
  { value: 'FIXED', label: '固定抽样数' },
]
const AQL_PRESETS = [0.65, 1.0, 1.5, 2.5, 4.0, 6.5]

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', scope: '', status: '' })
const page = ref(1)
const pageSize = ref(20)

function query(): Record<string, unknown> {
  return {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    scope: filters.scope || undefined,
    status: filters.status || undefined,
  }
}

const plans = useAsyncData(() => qcAqlApi.plans(query()), emptyPage<SamplingPlan>())
const activeCount = computed(() => plans.data.value.list.filter((row) => row.status === 'ACTIVE').length)
const defaultCount = computed(() => plans.data.value.list.filter((row) => isDefaultPlan(row)).length)

/** `isDefault` 后端返回布尔，历史数据可能是 0/1，统一收口。 */
function isDefaultPlan(row: SamplingPlan): boolean {
  return row.isDefault === true || Number(row.isDefault) === 1
}
const fullCount = computed(() => plans.data.value.list.filter((row) => row.level === 'FULL').length)

const columns: TableColumn[] = [
  { key: 'code', title: '方案编码', minWidth: 140 },
  { key: 'name', title: '方案名称', minWidth: 180 },
  { key: 'scope', title: '适用环节', width: 110 },
  { key: 'level', title: '检验水平', minWidth: 150 },
  { key: 'aql', title: 'AQL(%)', width: 90, align: 'right', type: 'number' },
  { key: 'fixedSampleSize', title: '固定抽样', width: 100, align: 'right', type: 'number' },
  { key: 'maxSampleSize', title: '抽样上限', width: 100, align: 'right', type: 'number' },
  { key: 'isDefault', title: '默认', width: 76 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'ops', title: '操作', width: 210, fixed: 'right' },
]

function rows(): SamplingPlan[] {
  return plans.data.value.list
}

function reloadAll(): void {
  plans.reload()
}

function applyFilters(): void {
  page.value = 1
  plans.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.scope = ''
  filters.status = ''
  applyFilters()
}

function exportCsv(): void {
  downloadCsv(
    `抽样方案-${new Date().toISOString().slice(0, 10)}`,
    ['方案编码', '名称', '环节', '检验水平', 'AQL', '固定抽样数', '抽样上限', '默认', '状态'],
    ['code', 'name', 'scope', 'levelLabel', 'aql', 'fixedSampleSize', 'maxSampleSize', 'isDefault', 'status'],
    rows() as unknown as Record<string, unknown>[],
  )
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
const drawerOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const editingId = ref<number | null>(null)

const form = reactive({
  code: '',
  name: '',
  scope: 'GENERAL',
  level: 'II',
  aql: 1.0 as number | string,
  aqlCritical: '' as number | string,
  fixedSampleSize: '' as number | string,
  maxSampleSize: '' as number | string,
  isDefault: false,
  status: 'ACTIVE',
  note: '',
})

function resetForm(): void {
  editingId.value = null
  formError.value = ''
  form.code = ''
  form.name = ''
  form.scope = 'GENERAL'
  form.level = 'II'
  form.aql = 1.0
  form.aqlCritical = ''
  form.fixedSampleSize = ''
  form.maxSampleSize = ''
  form.isDefault = false
  form.status = 'ACTIVE'
  form.note = ''
}

function openCreate(): void {
  resetForm()
  drawerOpen.value = true
}

function openEdit(row: SamplingPlan): void {
  resetForm()
  editingId.value = row.id
  form.code = row.code
  form.name = row.name
  form.scope = row.scope ?? 'GENERAL'
  form.level = row.level ?? 'II'
  form.aql = toNumber(row.aql)
  form.aqlCritical = row.aqlCritical ?? ''
  form.fixedSampleSize = row.fixedSampleSize ?? ''
  form.maxSampleSize = row.maxSampleSize ?? ''
  form.isDefault = row.isDefault === true || Number(row.isDefault) === 1
  form.status = row.status ?? 'ACTIVE'
  form.note = row.note ?? ''
  drawerOpen.value = true
}

async function save(): Promise<void> {
  formError.value = ''
  if (!form.code.trim()) {
    formError.value = '请填写方案编码'
    return
  }
  if (!form.name.trim()) {
    formError.value = '请填写方案名称'
    return
  }
  if (form.level === 'FIXED' && !toNumber(form.fixedSampleSize)) {
    formError.value = '固定抽样数水平必须填写抽样数量'
    return
  }
  const payload: SamplingPlanPayload = {
    code: form.code.trim(),
    name: form.name.trim(),
    scope: form.scope,
    level: form.level,
    aql: toNumber(form.aql),
    aqlCritical: form.aqlCritical === '' ? null : toNumber(form.aqlCritical),
    fixedSampleSize: form.fixedSampleSize === '' ? null : toNumber(form.fixedSampleSize),
    maxSampleSize: form.maxSampleSize === '' ? null : toNumber(form.maxSampleSize),
    isDefault: form.isDefault,
    status: form.status,
    note: form.note || null,
  }
  saving.value = true
  try {
    if (editingId.value) {
      await qcAqlApi.updatePlan(editingId.value, payload)
      store.notify('抽样方案已更新', 'success')
    } else {
      await qcAqlApi.createPlan(payload)
      store.notify('抽样方案已创建', 'success')
    }
    drawerOpen.value = false
    reloadAll()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

async function remove(row: SamplingPlan): Promise<void> {
  if (!window.confirm(`确认删除抽样方案 ${row.code}？删除后不可恢复。`)) return
  try {
    await qcAqlApi.deletePlan(row.id)
    store.notify('抽样方案已删除', 'success')
    reloadAll()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 试算 */
const previewOpen = ref(false)
const previewLoading = ref(false)
const previewError = ref('')
const result = ref<SamplingPreview | null>(null)
const previewForm = reactive({
  lotSize: 500 as number | string,
  level: 'II',
  aql: 1.0 as number | string,
  scope: 'GENERAL',
  planId: '' as number | string,
})

function openPreview(row?: SamplingPlan): void {
  previewOpen.value = true
  previewError.value = ''
  result.value = null
  if (row) {
    previewForm.planId = row.id
    previewForm.level = row.level
    previewForm.aql = toNumber(row.aql)
    previewForm.scope = row.scope
  } else {
    previewForm.planId = ''
    previewForm.level = 'II'
    previewForm.aql = 1.0
  }
  void runPreview()
}

async function runPreview(): Promise<void> {
  if (!(toNumber(previewForm.lotSize) > 0)) {
    previewError.value = '请填写大于 0 的批量'
    result.value = null
    return
  }
  previewLoading.value = true
  previewError.value = ''
  try {
    result.value = await qcAqlApi.preview({
      lotSize: toNumber(previewForm.lotSize),
      level: previewForm.planId ? undefined : previewForm.level,
      aql: previewForm.planId ? undefined : toNumber(previewForm.aql),
      scope: previewForm.scope,
      samplingPlanId: previewForm.planId ? Number(previewForm.planId) : undefined,
    })
  } catch (error) {
    result.value = null
    previewError.value = errorMessage(error)
  } finally {
    previewLoading.value = false
  }
}

const resultSummary = computed(() => {
  if (!result.value) return ''
  if (result.value.fullInspection) return `批量 ${result.value.lotSize} 全部检验（n = ${result.value.sampleSize}）`
  return `字码 ${result.value.codeLetter ?? '—'} → 抽检 ${result.value.sampleSize} 件，Ac ${result.value.ac} / Re ${result.value.re}`
})

function sampleRatio(previewResult: SamplingPreview): string {
  if (!previewResult.lotSize) return '—'
  return `${((previewResult.sampleSize / previewResult.lotSize) * 100).toFixed(1)}%`
}

/* ------------------------------------------------------------------ 字码表 */
const aqlTable = ref<AqlTable | null>(null)

const lotRangeRows = computed(() => {
  const table = aqlTable.value
  if (!table) return []
  return table.lotRanges.map((item) => ({
    range: item.high ? `${item.low} ~ ${item.high}` : `${item.low} 以上`,
    letters: item.letters.join(' / '),
  }))
})

const levelHint = computed(
  () => LEVEL_OPTIONS.find((item) => item.value === previewForm.level)?.label ?? '—',
)

onMounted(async () => {
  reloadAll()
  try {
    aqlTable.value = await qcAqlApi.aqlTable()
  } catch {
    aqlTable.value = null
  }
})
</script>

<template>
  <CfgLayout
    page-id="QC-07"
    :loading="plans.loading.value && !plans.data.value.list.length"
    :error="plans.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <QcKpi label="方案总数" :value="plans.data.value.total" />
      <QcKpi label="本页生效中" :value="activeCount" tone="brand" />
      <QcKpi label="本页默认方案" :value="defaultCount" />
      <QcKpi label="本页全检方案" :value="fullCount" tone="warn" />
      <span class="cfg-muted">依据 GB/T 2828.1：批量定字码 → 字码定样本量 → AQL 定 Ac。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="sliders" @click="openPreview()">抽样试算</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建方案</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="方案编码 / 名称">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="适用环节">
              <select v-model="filters.scope" class="cfg-select" @change="applyFilters">
                <option value="">全部环节</option>
                <option v-for="item in SCOPE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="(label, code) in STATUS_DICT" :key="code" :value="code">{{ label }}</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">常用 AQL 值（%）</div>
        <div class="cfg-panel__body">
          <div class="cfg-inline" style="flex-wrap: wrap; gap: 6px">
            <button
              v-for="value in aqlTable?.aqls ?? AQL_PRESETS"
              :key="value"
              class="cfg-chip"
              type="button"
              @click="previewForm.aql = value; runPreview()"
            >
              {{ value }}
            </button>
          </div>
          <div class="cfg-muted" style="margin-top: 8px">
            AQL 越小越严。取值需与客户合同/行业标准一致，默认 1.0。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        抽样方案
        <span class="cfg-muted">共 {{ plans.data.value.total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="plans.loading.value"
          empty="还没有抽样方案，点击右上角「新建方案」"
          testid="qc-sampling-plans"
        >
          <template #cell-code="{ row }">
            <button class="cfg-link cfg-mono" type="button" @click="openPreview(row)">{{ row.code }}</button>
          </template>
          <template #cell-name="{ row }">{{ row.name }}</template>
          <template #cell-scope="{ row }">
            {{ SCOPE_DICT[String(row.scope)] ?? row.scope }}
          </template>
          <template #cell-level="{ row }">{{ row.levelLabel ?? row.level }}</template>
          <template #cell-aql="{ row }">{{ toNumber(row.aql).toFixed(2) }}</template>
          <template #cell-fixedSampleSize="{ row }">
            {{ row.fixedSampleSize ? `${row.fixedSampleSize} 件` : '—' }}
          </template>
          <template #cell-maxSampleSize="{ row }">
            {{ row.maxSampleSize ? `≤ ${row.maxSampleSize}` : '—' }}
          </template>
          <template #cell-isDefault="{ row }">
            <span v-if="isDefaultPlan(row)" class="cfg-chip cfg-chip--static">默认</span>
            <span v-else class="cfg-muted">—</span>
          </template>
          <template #cell-status="{ row }">
            <QcStatusTag :code="String(row.status)" :dict="STATUS_DICT" :tones="STATUS_TONES" dot />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="neutral" @click="openPreview(row)">试算</CfgAction>
              <CfgAction tone="brand" @click="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="danger" @click="remove(row)">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="plans.data.value.total"
          @change="plans.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">批量 → 字码</div>
        <div class="cfg-panel__body">
          <div v-if="!lotRangeRows.length" class="cfg-muted">字码表未加载</div>
          <div v-for="item in lotRangeRows" :key="item.range" class="cfg-row" style="padding: 2px 0">
            <span class="cfg-muted">{{ item.range }}</span>
            <span class="cfg-mono">{{ item.letters }}</span>
          </div>
          <div class="cfg-muted" style="margin-top: 8px">
            三列依次为水平 I / II / III 的字码；默认按 II 级。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 试算 -->
  <AppDrawer
    :open="previewOpen"
    title="抽样试算"
    :width="640"
    :loading="previewLoading"
    show-footer
    confirm-text="重新试算"
    @close="previewOpen = false"
    @confirm="runPreview"
  >
    <div class="cfg-stack">
      <div v-if="previewError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ previewError }}</span>
      </div>
      <div class="qc-grid">
        <CfgField label="批量（送检总数）" required>
          <input v-model="previewForm.lotSize" class="cfg-input" type="number" min="1" step="1" />
        </CfgField>
        <CfgField label="适用环节">
          <select v-model="previewForm.scope" class="cfg-select" :disabled="Boolean(previewForm.planId)">
            <option v-for="item in SCOPE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="检验水平">
          <select v-model="previewForm.level" class="cfg-select" :disabled="Boolean(previewForm.planId)">
            <option v-for="item in LEVEL_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="AQL（%）">
          <input
            v-model="previewForm.aql"
            class="cfg-input"
            type="number"
            min="0"
            step="0.05"
            :disabled="Boolean(previewForm.planId)"
          />
        </CfgField>
      </div>
      <div class="cfg-muted">
        {{ previewForm.planId ? `按方案 #${previewForm.planId} 试算（水平与 AQL 取自方案）` : levelHint }}
      </div>

      <div v-if="result" class="cfg-panel">
        <div class="cfg-panel__head">
          试算结果
          <span class="cfg-muted">{{ result.source === 'PLAN' ? `命中方案 ${result.planCode}` : '未命中方案，按临时参数计算' }}</span>
        </div>
        <div class="cfg-panel__body">
          <div class="qc-grid">
            <div class="cfg-kv">
              <span class="cfg-kv__label">样本量字码</span>
              <span class="cfg-kv__value cfg-mono">{{ result.codeLetter ?? '—' }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">抽样数 n</span>
              <span class="cfg-kv__value">{{ result.sampleSize }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">接受数 Ac</span>
              <span class="cfg-kv__value">{{ result.ac }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">拒收数 Re</span>
              <span class="cfg-kv__value">{{ result.re }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">抽样比例</span>
              <span class="cfg-kv__value">{{ sampleRatio(result) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">判定方式</span>
              <span class="cfg-kv__value">
                {{ result.fullInspection ? '全检' : result.capped ? '受上限约束' : '标准抽样' }}
              </span>
            </div>
          </div>
          <div class="cfg-alert" style="margin-top: 12px">
            <span class="cfg-alert__text">{{ resultSummary }}</span>
          </div>
          <div class="cfg-muted" style="margin-top: 8px">
            不良数 ≤ {{ result.ac }} 判合格；≥ {{ result.re }} 判不合格。关键项（CTQ）不合格时无论计数一律判不合格。
          </div>
        </div>
      </div>
    </div>
  </AppDrawer>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editingId ? '编辑抽样方案' : '新建抽样方案'"
    :width="640"
    :loading="saving"
    :confirm-text="editingId ? '保存修改' : '创建方案'"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>
      <div class="qc-grid">
        <CfgField label="方案编码" required hint="唯一，例如 SP-FQC-01">
          <input v-model="form.code" class="cfg-input" type="text" placeholder="SP-XXXX" :disabled="Boolean(editingId)" />
        </CfgField>
        <CfgField label="方案名称" required>
          <input v-model="form.name" class="cfg-input" type="text" placeholder="例如 成品二级抽查" />
        </CfgField>
        <CfgField label="适用环节" hint="IQC/FQC/OQC 会与检验卡点联动">
          <select v-model="form.scope" class="cfg-select">
            <option v-for="item in SCOPE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="检验水平">
          <select v-model="form.level" class="cfg-select">
            <option v-for="item in LEVEL_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="AQL（%）" hint="常用 0.65 / 1.0 / 1.5 / 2.5">
          <input v-model="form.aql" class="cfg-input" type="number" min="0" step="0.05" />
        </CfgField>
        <CfgField label="致命缺陷 AQL（%）" hint="留空沿用 AQL">
          <input v-model="form.aqlCritical" class="cfg-input" type="number" min="0" step="0.05" />
        </CfgField>
        <CfgField label="固定抽样数" hint="仅「固定抽样数」水平必填">
          <input v-model="form.fixedSampleSize" class="cfg-input" type="number" min="1" step="1" />
        </CfgField>
        <CfgField label="抽样上限" hint="破坏性检验用，超出则按上限抽">
          <input v-model="form.maxSampleSize" class="cfg-input" type="number" min="1" step="1" />
        </CfgField>
        <CfgField label="是否默认" hint="同环节只能有一个默认方案">
          <label class="cfg-inline" style="gap: 6px">
            <input v-model="form.isDefault" type="checkbox" />
            <span class="cfg-muted">设为该环节默认方案</span>
          </label>
        </CfgField>
        <CfgField label="状态">
          <select v-model="form.status" class="cfg-select">
            <option v-for="(label, code) in STATUS_DICT" :key="code" :value="code">{{ label }}</option>
          </select>
        </CfgField>
      </div>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="3" placeholder="例如：客户合同约定 AQL 1.0，关键项 0.65" />
      </CfgField>
    </div>
  </AppDrawer>
</template>
