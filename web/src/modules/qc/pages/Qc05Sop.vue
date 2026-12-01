<script setup lang="ts">
/**
 * QC-05 E-SOP 作业指导书
 *
 * 数据源：`GET /sop-docs`、`GET /sop-docs/{id}/versions`、`GET /sop-docs/resolve`。
 * 支持手工建档、发布新版本（旧版本自动归档）、按工序/产品定位当前生效版本；
 * 「报工前必读」开关用于报工时强制阅读确认。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { fetchOptions, formatDate, sopApi } from '@/services/qualityApi'
import type { ApiOption } from '@/services/qualityApi'
import { SOP_STATUS, SOP_STATUS_TONE, SOP_TARGET, toOptions } from '@/services/qualityTypes'
import type { SopDoc, SopResolve } from '@/services/qualityTypes'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'

const store = useAppStore()

const STATUS_OPTIONS = toOptions(SOP_STATUS)
const TARGET_OPTIONS = toOptions(SOP_TARGET)

const filters = reactive({
  keyword: '',
  status: '',
  processId: '' as string | number,
})
const page = ref(1)
const pageSize = ref(20)

const processes = ref<ApiOption[]>([])
const products = ref<ApiOption[]>([])

const docs = useAsyncData(
  () =>
    sopApi.list({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      processId: filters.processId || undefined,
    }),
  { list: [] as SopDoc[], total: 0, page: 1, pageSize: 20, totalPages: 1 },
)

const requiredCount = computed(
  () => docs.data.value.list.filter((row) => Boolean(row.requiredBeforeReport)).length,
)
const activeCount = computed(
  () => docs.data.value.list.filter((row) => row.isCurrent && row.status === 'ACTIVE').length,
)

const columns: TableColumn[] = [
  { key: 'code', title: '文件编号', minWidth: 140, type: 'text' },
  { key: 'name', title: '名称', minWidth: 180 },
  { key: 'processName', title: '工序', width: 110 },
  { key: 'versionNo', title: '版本', width: 80 },
  { key: 'status', title: '状态', width: 96 },
  { key: 'isCurrent', title: '生效', width: 84 },
  { key: 'requiredBeforeReport', title: '报工前必读', width: 108 },
  { key: 'effectiveDate', title: '生效日期', width: 116 },
  { key: 'ops', title: '操作', width: 190, fixed: 'right' },
]

function rows(): Record<string, unknown>[] {
  return docs.data.value.list as unknown as Record<string, unknown>[]
}

/** 表格插槽的 row 为通用 Record，这里收敛成作业指导书类型。 */
function asDoc(row: unknown): SopDoc {
  return row as SopDoc
}

/* ------------------------------------------------------------------ 新建 / 编辑 */
const drawerOpen = ref(false)
const saving = ref(false)
const editing = ref<SopDoc | null>(null)
const formError = ref('')

const form = reactive({
  code: '',
  name: '',
  processId: '' as string | number,
  productId: '' as string | number,
  versionNo: 'V1.0',
  targetType: 'PROCESS',
  status: 'DRAFT',
  effectiveDate: new Date().toISOString().slice(0, 10),
  requiredBeforeReport: false,
  content: '',
  fileUrl: '',
})

function resetForm(): void {
  form.code = ''
  form.name = ''
  form.processId = ''
  form.productId = ''
  form.versionNo = 'V1.0'
  form.targetType = 'PROCESS'
  form.status = 'DRAFT'
  form.effectiveDate = new Date().toISOString().slice(0, 10)
  form.requiredBeforeReport = false
  form.content = ''
  form.fileUrl = ''
  formError.value = ''
}

function openCreate(): void {
  editing.value = null
  resetForm()
  drawerOpen.value = true
}

async function openEdit(row: SopDoc): Promise<void> {
  editing.value = row
  resetForm()
  const detail = await sopApi.detail(row.id)
  if (!detail) {
    store.notify('未获取到作业指导书详情', 'error')
    return
  }
  form.code = detail.code
  form.name = detail.name
  form.processId = detail.processId ?? ''
  form.productId = detail.productId ?? ''
  form.versionNo = detail.versionNo
  form.targetType = detail.targetType ?? 'PROCESS'
  form.status = detail.status ?? 'DRAFT'
  form.effectiveDate = detail.effectiveDate ? String(detail.effectiveDate).slice(0, 10) : ''
  form.requiredBeforeReport = Boolean(Number(detail.requiredBeforeReport ?? 0))
  form.content = detail.content ?? ''
  form.fileUrl = detail.fileUrl ?? ''
  drawerOpen.value = true
}

async function save(): Promise<void> {
  formError.value = ''
  if (!form.code.trim() || !form.name.trim()) {
    formError.value = '文件编号与名称必填'
    return
  }
  saving.value = true
  try {
    const payload = {
      code: form.code.trim(),
      name: form.name.trim(),
      processId: form.processId ? Number(form.processId) : null,
      productId: form.productId ? Number(form.productId) : null,
      versionNo: form.versionNo || 'V1.0',
      targetType: form.targetType,
      status: form.status,
      effectiveDate: form.effectiveDate || null,
      requiredBeforeReport: form.requiredBeforeReport,
      content: form.content || null,
      fileUrl: form.fileUrl || null,
    }
    if (editing.value) {
      await sopApi.update(editing.value.id, payload)
      store.notify('作业指导书已保存', 'success')
    } else {
      await sopApi.create(payload)
      store.notify('作业指导书已建档', 'success')
    }
    drawerOpen.value = false
    docs.reload()
    if (selected.value && editing.value && selected.value.id === editing.value.id) loadVersions(editing.value.id)
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 版本 */
const selected = ref<SopDoc | null>(null)
const versions = ref<SopDoc[]>([])
const versionsLoading = ref(false)

async function loadVersions(id: number): Promise<void> {
  versionsLoading.value = true
  try {
    const data = await sopApi.versions(id)
    versions.value = data.items ?? []
  } catch (error) {
    store.notify(errorMessage(error), 'error')
    versions.value = []
  } finally {
    versionsLoading.value = false
  }
}

function selectDoc(row: SopDoc): void {
  selected.value = row
  loadVersions(row.id)
}

const versionOpen = ref(false)
const versionSaving = ref(false)
const versionError = ref('')
const versionForm = reactive({
  versionNo: '',
  name: '',
  content: '',
  effectiveDate: '',
  requiredBeforeReport: false,
})

function openVersion(doc: SopDoc): void {
  selected.value = doc
  versionForm.versionNo = nextVersion(doc.versionNo)
  versionForm.name = doc.name
  versionForm.content = doc.content ?? ''
  versionForm.effectiveDate = new Date().toISOString().slice(0, 10)
  versionForm.requiredBeforeReport = Boolean(Number(doc.requiredBeforeReport ?? 0))
  versionError.value = ''
  versionOpen.value = true
}

/** V1.0 → V1.1，V1.9 → V1.10。 */
function nextVersion(current: string): string {
  const match = /^v?(\d+)\.(\d+)$/i.exec(String(current ?? '').trim())
  if (!match) return 'V1.0'
  return `V${match[1]}.${Number(match[2]) + 1}`
}

async function submitVersion(): Promise<void> {
  if (!selected.value) return
  versionError.value = ''
  versionSaving.value = true
  try {
    await sopApi.createVersion(selected.value.id, {
      versionNo: versionForm.versionNo,
      name: versionForm.name,
      content: versionForm.content,
      effectiveDate: versionForm.effectiveDate || null,
      requiredBeforeReport: versionForm.requiredBeforeReport,
    })
    store.notify(`新版本 ${versionForm.versionNo} 已发布，旧版本自动归档`, 'success')
    versionOpen.value = false
    docs.reload()
    loadVersions(selected.value.id)
  } catch (error) {
    versionError.value = errorMessage(error)
  } finally {
    versionSaving.value = false
  }
}

/* ------------------------------------------------------------------ 按工序定位 */
const resolveProcessId = ref<string | number>('')
const resolveProductId = ref<string | number>('')
const resolved = ref<SopResolve | null>(null)
const resolving = ref(false)
const resolveError = ref('')

async function doResolve(): Promise<void> {
  if (!resolveProcessId.value && !resolveProductId.value) {
    resolveError.value = '请至少选择工序或产品'
    return
  }
  resolving.value = true
  resolveError.value = ''
  try {
    resolved.value = await sopApi.resolve({
      processId: resolveProcessId.value ? Number(resolveProcessId.value) : undefined,
      productId: resolveProductId.value ? Number(resolveProductId.value) : undefined,
    })
  } catch (error) {
    resolveError.value = errorMessage(error)
    resolved.value = null
  } finally {
    resolving.value = false
  }
}

/* ------------------------------------------------------------------ 其他 */
function applyFilters(): void {
  page.value = 1
  docs.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.processId = ''
  applyFilters()
}

function preview(doc: SopDoc): string {
  const text = String(doc.content ?? '').trim()
  if (!text) return '（未填写正文，可上传附件文件）'
  return text.length > 220 ? `${text.slice(0, 220)}…` : text
}

onMounted(async () => {
  docs.reload()
  const [processList, productList] = await Promise.all([fetchOptions('process'), fetchOptions('product')])
  processes.value = processList
  products.value = productList
})
</script>

<template>
  <CfgLayout
    page-id="QC-05"
    :loading="docs.loading.value && !docs.data.value.list.length"
    :error="docs.error.value"
    @retry="docs.reload()"
  >
    <template #head>
      <QcKpi label="文件数" :value="docs.data.value.total" />
      <QcKpi label="本页生效" :value="activeCount" tone="brand" />
      <QcKpi label="报工前必读" :value="requiredCount" tone="warn" />
      <span class="cfg-muted">每次发布新版本，旧版本自动归档；报工页按工序/产品取当前生效版本。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="docs.reload()">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建作业指导书</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="文件编号 / 名称">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="工序">
              <select v-model="filters.processId" class="cfg-select" @change="applyFilters">
                <option value="">全部工序</option>
                <option v-for="item in processes" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" block @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          作业指导书
          <span class="cfg-muted">共 {{ docs.data.value.total }} 个文件</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="rows()"
            :columns="columns"
            row-key="id"
            :loading="docs.loading.value"
            testid="qc-05-sop-table"
            :empty="{ type: 'default', title: '还没有作业指导书', description: '点击「新建作业指导书」上传首份文件' }"
          >
            <template #cell-code="{ value }">
              <span class="cfg-mono" style="font-weight: 600">{{ value }}</span>
            </template>
            <template #cell-name="{ row }">
              <button type="button" class="cfg-link" style="border: 0; background: none; padding: 0" @click="selectDoc(asDoc(row))">
                {{ row.name }}
              </button>
            </template>
            <template #cell-processName="{ value }">
              <span :class="value ? '' : 'cfg-muted'">{{ value ?? '通用' }}</span>
            </template>
            <template #cell-versionNo="{ value }">
              <span class="cfg-mono">{{ value }}</span>
            </template>
            <template #cell-status="{ value }">
              <QcStatusTag :code="String(value)" :dict="SOP_STATUS" :tones="SOP_STATUS_TONE" dot />
            </template>
            <template #cell-isCurrent="{ row }">
              <AppTag v-if="row.isCurrent" tone="done" size="sm">当前版本</AppTag>
              <span v-else class="cfg-muted">历史版本</span>
            </template>
            <template #cell-requiredBeforeReport="{ row }">
              <AppTag v-if="row.requiredBeforeReport" tone="warning" size="sm">必读</AppTag>
              <span v-else class="cfg-muted">不强制</span>
            </template>
            <template #cell-effectiveDate="{ value }">
              <span class="cfg-muted">{{ formatDate(value) }}</span>
            </template>
            <template #cell-ops="{ row }">
              <div class="cfg-ops">
                <CfgAction tone="neutral" icon="file" @click.stop="selectDoc(asDoc(row))">版本</CfgAction>
                <CfgAction tone="neutral" icon="edit" @click.stop="openEdit(asDoc(row))">编辑</CfgAction>
                <CfgAction tone="brand" icon="plus" @click.stop="openVersion(asDoc(row))">发新版</CfgAction>
              </div>
            </template>
          </AppTable>
          <div style="display: flex; justify-content: flex-end; padding: var(--sp-2) 0 0">
            <AppPagination
              v-model:page="page"
              v-model:page-size="pageSize"
              :total="docs.data.value.total"
              @change="docs.reload()"
            />
          </div>
        </div>
      </div>

      <!-- 版本历史 -->
      <div v-if="selected" class="cfg-panel">
        <div class="cfg-panel__head">
          版本历史 · {{ selected.name }}
          <span class="cfg-muted">{{ versions.length }} 个版本</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="versionsLoading" class="cfg-muted">正在加载版本…</div>
          <div v-else class="cfg-stack">
            <article
              v-for="item in versions"
              :key="item.id"
              class="qc-version"
              :class="{ 'is-current': item.isCurrent }"
            >
              <div class="qc-version__no cfg-mono">{{ item.versionNo }}</div>
              <div class="qc-version__body">
                <div class="cfg-inline" style="gap: var(--sp-2)">
                  <strong>{{ item.name }}</strong>
                  <AppTag v-if="item.isCurrent" tone="done" size="sm">当前</AppTag>
                  <QcStatusTag :code="item.status" :dict="SOP_STATUS" :tones="SOP_STATUS_TONE" size="sm" />
                  <span class="cfg-muted">生效 {{ formatDate(item.effectiveDate) }}</span>
                  <AppTag v-if="item.requiredBeforeReport" tone="warning" size="sm">报工前必读</AppTag>
                </div>
                <div class="qc-version__content">{{ preview(item) }}</div>
              </div>
            </article>
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">按工序定位</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="工序">
              <select v-model="resolveProcessId" class="cfg-select">
                <option value="">不指定</option>
                <option v-for="item in processes" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="产品">
              <select v-model="resolveProductId" class="cfg-select">
                <option value="">不指定</option>
                <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgButton variant="primary" icon="hash" :loading="resolving" block @click="doResolve">定位生效版本</CfgButton>
            <div v-if="resolveError" class="cfg-danger">{{ resolveError }}</div>
            <div v-if="resolved" class="cfg-stack">
              <div v-if="!resolved.found" class="cfg-muted">该工序/产品暂未配置作业指导书。</div>
              <template v-else>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">文件</span>
                  <span class="cfg-kv__value">{{ resolved.doc?.name }}</span>
                </div>
                <div class="cfg-kv">
                  <span class="cfg-kv__label">版本</span>
                  <span class="cfg-kv__value cfg-mono">{{ resolved.doc?.versionNo }}</span>
                </div>
                <AppTag :tone="resolved.required ? 'warning' : 'neutral'" size="sm">
                  {{ resolved.required ? '报工前必须阅读确认' : '非强制阅读' }}
                </AppTag>
                <div class="qc-sop-content">{{ resolved.doc?.content || '（该版本未填写正文）' }}</div>
              </template>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">规则说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row"><span>版本</span><span class="cfg-muted">发布新版本后旧版自动归档</span></div>
          <div class="cfg-row"><span>定位</span><span class="cfg-muted">优先按产品+工序，其次按工序</span></div>
          <div class="cfg-row"><span>必读</span><span class="cfg-muted">报工时需确认已阅读</span></div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 新建 / 编辑 -->
  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑 · ${editing.code}` : '新建作业指导书'"
    :width="640"
    :loading="saving"
    confirm-text="保存"
    show-footer
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>

      <div class="qc-section-title">文件信息</div>
      <div class="qc-grid">
        <CfgField label="文件编号" required>
          <input v-model="form.code" class="cfg-input" placeholder="如 SOP-OP10" />
        </CfgField>
        <CfgField label="名称" required>
          <input v-model="form.name" class="cfg-input" placeholder="如 OP10 车削作业指导书" />
        </CfgField>
        <CfgField label="版本号">
          <input v-model="form.versionNo" class="cfg-input" placeholder="V1.0" />
        </CfgField>
        <CfgField label="适用范围">
          <select v-model="form.targetType" class="cfg-select">
            <option v-for="item in TARGET_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="工序">
          <select v-model="form.processId" class="cfg-select">
            <option value="">通用</option>
            <option v-for="item in processes" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="产品">
          <select v-model="form.productId" class="cfg-select">
            <option value="">通用</option>
            <option v-for="item in products" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="状态">
          <select v-model="form.status" class="cfg-select">
            <option v-for="item in STATUS_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </CfgField>
        <CfgField label="生效日期">
          <input v-model="form.effectiveDate" class="cfg-input" type="date" />
        </CfgField>
      </div>

      <label class="cfg-check">
        <input v-model="form.requiredBeforeReport" type="checkbox" />
        <span>报工前必须阅读确认</span>
      </label>

      <CfgField label="正文内容" hint="支持纯文本步骤说明；也可只上传附件">
        <textarea v-model="form.content" class="cfg-input" rows="8" placeholder="1. 检查工装夹具…&#10;2. 装夹工件…&#10;3. 首件自检…" />
      </CfgField>
      <CfgField label="附件地址">
        <input v-model="form.fileUrl" class="cfg-input" placeholder="https://…（选填）" />
      </CfgField>
    </div>
  </AppDrawer>

  <!-- 发布新版本 -->
  <AppModal
    :open="versionOpen"
    title="发布新版本"
    :width="560"
    :loading="versionSaving"
    confirm-text="发布并归档旧版"
    @close="versionOpen = false"
    @confirm="submitVersion"
  >
    <div class="cfg-stack">
      <div v-if="versionError" class="cfg-alert">
        <span class="cfg-alert__text">{{ versionError }}</span>
      </div>
      <p class="cfg-muted" style="margin: 0">
        发布后当前版本自动归档，新版本立即成为报工定位取用的版本。
      </p>
      <div class="qc-grid">
        <CfgField label="版本号" required>
          <input v-model="versionForm.versionNo" class="cfg-input" />
        </CfgField>
        <CfgField label="生效日期">
          <input v-model="versionForm.effectiveDate" class="cfg-input" type="date" />
        </CfgField>
      </div>
      <CfgField label="名称">
        <input v-model="versionForm.name" class="cfg-input" />
      </CfgField>
      <label class="cfg-check">
        <input v-model="versionForm.requiredBeforeReport" type="checkbox" />
        <span>报工前必须阅读确认</span>
      </label>
      <CfgField label="正文内容">
        <textarea v-model="versionForm.content" class="cfg-input" rows="10" />
      </CfgField>
    </div>
  </AppModal>
</template>
