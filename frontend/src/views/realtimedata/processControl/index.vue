<script setup lang="ts">
/**
 * 过程控制（由原 `processParam` + `spcControl` 合并）。
 *
 * 只调用后端真实存在的接口：
 *  - `GET/POST/PUT/DELETE /api/quality/specifications*`  规范限配置
 *  - `GET  /api/quality/capability/dashboard`            能力看板（快照 + 待算）
 *  - `POST /api/quality/capability/calculate/{dev}/{metric}`  单点现算（无 body）
 *  - `POST /api/quality/capability/calculate-all`             批量现算（无 body）
 *
 * 注意：覆盖率只按「可统计点位」作分母（常量列不算）；没有当前规范限的
 * 点位 Cpk 必须渲染成 “—”，统一走 `formatCapability`。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { dayjs, ElMessage, ElMessageBox } from 'element-plus'
import { Delete, Edit, MagicStick, Plus, Refresh, Search } from '@element-plus/icons-vue'
import DataTable, { type DataTableColumn } from '@/components/DataTable.vue'
import SpecForm from './SpecForm.vue'
import SpecBootstrapDialog from './SpecBootstrapDialog.vue'
import {
  calculateAllCapability,
  calculateCapability,
  deleteSpecification,
  getCapabilityDashboard,
  getSpecCoverage,
  getSpecification,
  getSpecifications,
  type SpecCoverageResult,
  type SpecRecord,
} from '@/api/diecast'
import {
  CAPABILITY_INDEX_OPTIONS,
  DIECAST_DEVICES,
  formatCapability,
  getCapabilityColor,
} from '@/config/diecast'
import { takeSpecPrefill } from '@/store'

const { t } = useI18n()

const activeTab = ref<'spec' | 'capability'>('spec')

/* ------------------------------------------------------------------ */
/* 规范限配置                                                          */
/* ------------------------------------------------------------------ */

const specRows = ref<SpecRecord[]>([])
const specLoading = ref(false)
const specTotal = ref(0)
const specPagination = reactive({ page: 1, page_size: 20 })
const specFormRef = ref<InstanceType<typeof SpecForm>>()
const specFilters = reactive({ device: '', keyword: '' })
const bootstrapVisible = ref(false)
const coverage = ref<SpecCoverageResult | null>(null)

const sourceLabel = (value?: string | null) => (
  { manual: '手动', drawing: '图纸', standard: '标准', derived: '推导', customer: '客户' }[
    String(value || 'manual')
  ] || String(value || '—')
)

/**
 * 规范限性质。
 *
 * 老配置里没有 `limitClass` 字段，按 `cc_specs.resolve` 的默认口径
 * **有就等于工程限**；只有显式写了 provisional 才是试运行限。
 */
const limitClassOf = (row: SpecRecord): 'engineering' | 'provisional' | 'none' => {
  const lc = row.limitClass as string | undefined
  if (lc === 'provisional' || lc === 'engineering') return lc
  const hasEdge = row.lsl !== null && row.lsl !== undefined
    || row.usl !== null && row.usl !== undefined
  return hasEdge ? 'engineering' : 'none'
}

const loadCoverage = async () => {
  try {
    coverage.value = await getSpecCoverage()
  }
  catch {
    coverage.value = null
  }
}

/** 覆盖率低于 30% 提醒“还有一堆点位算不出 Cpk”。 */
const coverageClass = computed(() => {
  const v = coverage.value?.totals?.coverage ?? 0
  if (v >= 0.8) return 'cov-high'
  if (v >= 0.3) return 'cov-mid'
  return 'cov-low'
})

/** 表单保存 / 派生限写入之后：表、覆盖率都刷新。 */
const handleSpecSaved = () => {
  loadSpecs()
  loadCoverage()
}

/**
 * 从点位详情抽屉「去配置规范限」跳过来。
 *
 * 先查一下这个键是不是已经有规范限：有就走编辑（PUT），没有才走新建
 * —— 直接新建会撞 409。
 */
const openPrefill = async (deviceId: string, param: string) => {
  activeTab.value = 'spec'
  try {
    const got: any = await getSpecification(deviceId, param)
    const spec = got?.spec || got
    if (spec) {
      // ⚠️ 单个点位接口返回的是下划线字段（source_type / drawing_no），
      // 列表接口返回的是驼峰（sourceType / drawingNo）—— 这里统一成驼峰，
      // 否则表单的「限值来源」会回落成「手动」、图号/批次丢失。
      openForm({
        ...spec,
        device_id: deviceId,
        metric_field: param,
        sourceType: spec.sourceType ?? spec.source_type,
        materialBatch: spec.materialBatch ?? spec.material_batch,
        drawingNo: spec.drawingNo ?? spec.drawing_no,
      } as SpecRecord)
      return
    }
  }
  catch {
    // 查不到/不存在就继续走新建
  }
  specFormRef.value?.prefill(deviceId, param)
}

const specColumns = computed<DataTableColumn[]>(() => [
  { prop: 'device_id', label: '设备编号', width: 12 },
  { prop: 'metric_field', label: '指标字段', minWidth: 14 },
  { prop: 'lsl', label: '下限 LSL', width: 10, render: (_c, row) => formatCapability(row.lsl) },
  { prop: 'usl', label: '上限 USL', width: 10, render: (_c, row) => formatCapability(row.usl) },
  { prop: 'target', label: '目标值', width: 10, render: (_c, row) => formatCapability(row.target) },
  { prop: 'unit', label: '单位', width: 8, render: (_c, row) => row.unit || '—' },
  { prop: 'sourceType', label: '来源', width: 9, render: (_c, row) => sourceLabel(row.sourceType) },
  { prop: 'limitClass', label: '限类型', width: 12, slot: 'limitClass' },
  { prop: 'enabled', label: '启用', width: 8, slot: 'enabled' },
  { prop: 'updatedBy', label: '更新人', width: 10, render: (_c, row) => row.updatedBy || '—' },
  { label: t('common.action'), width: 14, fixed: 'right', slot: 'actions' },
])

const loadSpecs = async () => {
  specLoading.value = true
  try {
    const page = await getSpecifications({
      device: specFilters.device || undefined,
      keyword: specFilters.keyword || undefined,
      page: specPagination.page,
      page_size: specPagination.page_size,
    })
    specRows.value = (page.items || []).map((row: any) => ({
      ...row,
      sourceType: row.source_type ?? row.sourceType,
      limitClass: row.limit_class ?? row.limitClass,
      requiresReview: row.requires_review ?? row.requiresReview,
      updatedBy: row.updated_by ?? row.updatedBy,
      materialBatch: row.material_batch ?? row.materialBatch,
      drawingNo: row.drawing_no ?? row.drawingNo,
    }))
    specTotal.value = page.total
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || t('error.load_failed'))
  }
  finally {
    specLoading.value = false
  }
}

const searchSpecs = () => {
  specPagination.page = 1
  loadSpecs()
}

const openForm = (row: SpecRecord | null) => {
  specFormRef.value?.init(row)
}

const confirmDelete = (row: SpecRecord) => {
  ElMessageBox.confirm(`确定删除 ${row.device_id} / ${row.metric_field} 的规范限吗？`, t('common.delete'), {
    confirmButtonText: t('common.delete'),
    cancelButtonText: t('common.cancel'),
    type: 'warning',
  })
    .then(() => deleteSpecification(row.device_id, row.metric_field))
    .then(() => {
      ElMessage.success(t('common.delete_success'))
      loadSpecs()
    })
    .catch(() => {})
}

const handleSpecPagination = (payload: { currentPage: number, pageSize: number }) => {
  specPagination.page = payload.currentPage
  specPagination.page_size = payload.pageSize
  loadSpecs()
}

/* ------------------------------------------------------------------ */
/* 过程能力                                                            */
/* ------------------------------------------------------------------ */

interface CapabilityRow {
  device_id: string
  param: string
  metric_field?: string
  index_type?: string
  index_value?: number | null
  cpk_value?: number | null
  capability_level?: string | null
  sample_size?: number | null
  calculated_at?: string | null
  status?: string
  source?: string
}

const capLoading = ref(false)
const capRows = ref<CapabilityRow[]>([])
const capStatusCounts = ref<Record<string, number>>({})
const capLevels = ref<Record<string, number>>({})
const capFilters = reactive({ device: '', index_type: 'CPK' })

const capColumns = computed<DataTableColumn[]>(() => [
  { prop: 'device_id', label: '设备编号', width: 12 },
  { prop: 'param', label: '点位', minWidth: 16 },
  {
    prop: 'index_value',
    label: `${capFilters.index_type} 值`,
    width: 12,
    slot: 'cpk',
  },
  { prop: 'capability_level', label: '能力等级', width: 10, render: (_c, row) => row.capability_level || '—' },
  { prop: 'sample_size', label: '样本数', width: 9, render: (_c, row) => row.sample_size ?? '—' },
  {
    prop: 'calculated_at',
    label: '计算时间',
    width: 15,
    render: (_c, row) => (row.calculated_at ? dayjs(row.calculated_at).format('YYYY-MM-DD HH:mm:ss') : '—'),
  },
  { label: t('common.action'), width: 12, fixed: 'right', slot: 'actions' },
])

const loadCapability = async () => {
  capLoading.value = true
  try {
    const res: any = await getCapabilityDashboard({
      device: capFilters.device || undefined,
      index_type: capFilters.index_type,
      include_missing: true,
    })
    capRows.value = res.items || []
    capStatusCounts.value = res.status_counts || {}
    capLevels.value = (res.items || []).reduce((acc: Record<string, number>, row: CapabilityRow) => {
      const key = row.capability_level_label || row.capability_level
      if (key) acc[key] = (acc[key] || 0) + 1
      return acc
    }, {})
  }
  catch (error: any) {
    capRows.value = []
    capPending.value = []
    ElMessage.error(error?.msg || error?.message || t('error.load_failed'))
  }
  finally {
    capLoading.value = false
  }
}

const recalcOne = async (row: CapabilityRow) => {
  try {
    await calculateCapability(row.device_id, row.metric_field || row.param, {
      index_type: capFilters.index_type,
      persist: true,
      only_configured: true,
    })
    ElMessage.success('已重算')
    loadCapability()
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || '重算失败')
  }
}

const recalcAll = async () => {
  try {
    const res: any = await calculateAllCapability({
      device: capFilters.device || undefined,
      index_type: capFilters.index_type,
      persist: true,
    })
    ElMessage.success(`批量重算完成：${res?.count ?? res?.total ?? '—'} 条`)
    loadCapability()
  }
  catch (error: any) {
    ElMessage.error(error?.msg || error?.message || '批量重算失败')
  }
}

const switchTab = (name: string | number) => {
  if (name === 'capability' && !capRows.value.length) loadCapability()
}

onMounted(async () => {
  await loadSpecs()
  loadCoverage()
  // 从「点位能力详情」抽屉跳转过来时，直接打开已预填的表单
  const prefill = takeSpecPrefill()
  if (prefill) await openPrefill(prefill.deviceId, prefill.param)
})
</script>

<template>
  <main class="page-container">
    <el-tabs v-model="activeTab" class="pc-tabs" @tab-change="switchTab">
      <!-- ============ 规范限配置 ============ -->
      <el-tab-pane label="规范限配置" name="spec">
        <section class="toolbar">
          <el-select v-model="specFilters.device" class="filter-item" clearable placeholder="设备" @change="searchSpecs">
            <el-option
              v-for="item in DIECAST_DEVICES"
              :key="item.deviceId"
              :label="`${item.name}（${item.deviceId}）`"
              :value="item.deviceId"
            />
          </el-select>
          <el-input
            v-model="specFilters.keyword"
            class="filter-item"
            clearable
            placeholder="设备/点位/备注关键字"
            :prefix-icon="Search"
            @keyup.enter="searchSpecs"
          />
          <el-button type="primary" :icon="Search" @click="searchSpecs">{{ t('common.search') }}</el-button>
          <div class="toolbar-right">
            <el-button :icon="MagicStick" @click="bootstrapVisible = true">一键生成试运行规范限</el-button>
            <el-button type="primary" :icon="Plus" @click="openForm(null)">{{ t('common.add') }}</el-button>
            <el-button :icon="Refresh" :title="t('common.refresh')" @click="loadSpecs" />
          </div>
        </section>

        <div v-if="coverage" class="coverage-bar">
          <span>
            规范限覆盖率
            <b :class="coverageClass">{{ (coverage.totals.coverage * 100).toFixed(1) }}%</b>
            （{{ coverage.totals.has_spec_count }} / {{ coverage.totals.analyzable_count }} 个可统计点位）
          </span>
          <span class="coverage-bar__ok">工程限 <b>{{ coverage.totals.engineering_count }}</b></span>
          <span class="coverage-bar__warn">试运行限 <b>{{ coverage.totals.provisional_count }}</b></span>
          <span class="coverage-bar__warn">未配置 <b>{{ coverage.totals.missing_count }}</b></span>
          <span class="coverage-bar__tip">试运行限不可用于合格判定</span>
        </div>

        <DataTable
          :loading="specLoading"
          :data="specRows"
          :columns="specColumns"
          show-index
          row-key="key"
          :pagination="{
            currentPage: specPagination.page,
            pageSize: specPagination.page_size,
            total: specTotal,
            pageSizes: [20, 50, 100],
          }"
          @pagination-change="handleSpecPagination"
        >
          <template #limitClass="{ row }">
            <el-tooltip
              :disabled="limitClassOf(row) !== 'provisional'"
              content="由历史基准反推并冻结的派生限，只能看漂移，不可用于合格判定"
              placement="top"
            >
              <el-tag
                :type="limitClassOf(row) === 'engineering' ? 'danger'
                  : (limitClassOf(row) === 'provisional' ? 'warning' : 'info')"
                size="small"
              >
                {{ limitClassOf(row) === 'engineering' ? '工程限'
                  : (limitClassOf(row) === 'provisional' ? '试运行限' : '未配置') }}
              </el-tag>
            </el-tooltip>
            <el-tag v-if="row.requiresReview" type="warning" size="small" effect="plain" class="ml4">
              待复核
            </el-tag>
          </template>
          <template #enabled="{ row }">
            <el-tag :type="row.enabled === false ? 'info' : 'success'">
              {{ row.enabled === false ? '停用' : '启用' }}
            </el-tag>
          </template>
          <template #actions="{ row }">
            <el-button link type="primary" :icon="Edit" @click="openForm(row)">{{ t('common.edit') }}</el-button>
            <el-button link type="danger" :icon="Delete" @click="confirmDelete(row)">{{ t('common.delete') }}</el-button>
          </template>
        </DataTable>

        <p class="hint">
          规范限分三档：<b>工程限</b>（图纸/客户/标准，可判合格）、
          <b>试运行限</b>（历史基准派生并冻结，只看漂移，不可判合格）、
          <b>未配置</b>（Cp/Cpk 算不出来）。
          规范限只影响 Cp/Cpk；控制图（SPC）不需要规范限也能算。
        </p>
      </el-tab-pane>

      <!-- ============ 过程能力 ============ -->
      <el-tab-pane label="过程能力" name="capability">
        <section class="toolbar">
          <el-select v-model="capFilters.device" class="filter-item" clearable placeholder="设备" @change="loadCapability">
            <el-option
              v-for="item in DIECAST_DEVICES"
              :key="item.deviceId"
              :label="`${item.name}（${item.deviceId}）`"
              :value="item.deviceId"
            />
          </el-select>
          <el-select v-model="capFilters.index_type" class="filter-item" @change="loadCapability">
            <el-option v-for="item in CAPABILITY_INDEX_OPTIONS" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-button type="primary" :icon="Refresh" @click="loadCapability">{{ t('common.refresh') }}</el-button>
          <div class="toolbar-right">
            <el-button :icon="Refresh" @click="recalcAll">批量重算（已配规范限）</el-button>
          </div>
        </section>

        <div class="cap-summary">
          <span>已算 <b>{{ capStatusCounts.ok || 0 }}</b> 条</span>
          <span>待算/缺规范限 <b>{{ (capStatusCounts.not_calculated || 0) + (capStatusCounts.spec_missing || 0) }}</b> 条</span>
          <span v-for="(count, level) in capLevels" :key="level">{{ level }}：<b>{{ count }}</b></span>
        </div>

        <DataTable
          :loading="capLoading"
          :data="capRows"
          :columns="capColumns"
          show-index
          row-key="record_id"
        >
          <template #cpk="{ row }">
            <span class="cpk-value" :style="{ color: getCapabilityColor(row.index_value ?? row.cpk_value) }">
              {{ formatCapability(row.index_value ?? row.cpk_value) }}
            </span>
          </template>
          <template #actions="{ row }">
            <el-button link type="primary" @click="recalcOne(row)">重算</el-button>
          </template>
        </DataTable>
      </el-tab-pane>
    </el-tabs>

    <SpecForm ref="specFormRef" @saved="handleSpecSaved" />
    <SpecBootstrapDialog v-model="bootstrapVisible" @applied="handleSpecSaved" />
  </main>
</template>

<style scoped lang="scss">
.coverage-bar {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  padding: 6px 12px;
  margin-bottom: 6px;
  font-size: 12px;
  color: #606266;
  background: #fafafa;
  border-radius: 6px;

  b { color: #303133; }
  &__ok b { color: #10b981; }
  &__warn b { color: #e6a23c; }
  &__tip {
    margin-left: auto;
    color: #c0c4cc;
  }
}

.cov-high { color: #10b981 !important; }
.cov-mid { color: #e6a23c !important; }
.cov-low { color: #ef4444 !important; }

.ml4 { margin-left: 4px; }

.pc-tabs {
  height: 100%;
  display: flex;
  flex-direction: column;

  :deep(.el-tabs__content) {
    flex: 1;
    overflow: hidden;
  }

  :deep(.el-tab-pane) {
    height: 100%;
    display: flex;
    flex-direction: column;
  }
}

.filter-item {
  width: 220px;
}

.hint {
  margin: var(--spac-sm) 0 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.cap-summary {
  display: flex;
  flex-wrap: wrap;
  gap: var(--spac-base);
  padding: var(--spac-xs) 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);

  b {
    color: var(--text-color);
  }
}

.cpk-value {
  font-weight: 600;
}
</style>
