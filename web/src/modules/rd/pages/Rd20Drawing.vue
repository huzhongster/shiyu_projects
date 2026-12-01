<script setup lang="ts">
/**
 * RD-20 图纸台账（RD-001~009）
 *
 * 一图多版本 + 受控审批 + 权限水印 + 派工快照。
 *
 * 交互要点：
 * - 列表点击图纸号进详情抽屉，版本区按 `seq` 倒序，只有 DRAFT 能编辑/删除；
 * - 「受控」版本才能被派工快照钉住（BR-46/47），作废后仍需可查；
 * - 预览与下载都先调 `access` 留痕：后端拒绝时直接把 `reason` 展示给用户，
 *   前端不做权限判断，避免与后端策略漂移；
 * - 水印文本由后端下发（含查看人/时间/租户），这里只负责叠加显示。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { formatDateTime } from '@/services/qualityApi'
import type { Tone } from '@/services/qualityTypes'
import {
  drawingApi,
  emptyPage,
  openBlob,
  releaseBlob,
  uploadFile,
} from '@/services/drawingApi'
import type {
  Drawing,
  DrawingAccessLog,
  DrawingMeta,
  DrawingStats,
  DrawingVersion,
  UploadResult,
} from '@/services/drawingApi'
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
import '../rd.css'

const store = useAppStore()

const FALLBACK_STATUS: Record<string, string> = {
  DRAFT: '草稿', PENDING: '待审批', CONTROLLED: '受控', OBSOLETE: '已作废',
}
const FALLBACK_TONES: Record<string, Tone> = {
  DRAFT: 'neutral', PENDING: 'warning', CONTROLLED: 'done', OBSOLETE: 'idle',
}
const FALLBACK_CATEGORY: Record<string, string> = {
  PART: '零件图', ASSEMBLY: '装配图', PROCESS: '工序图', PACKAGE: '包装图',
}

/* ------------------------------------------------------------------ 列表 */
const filters = reactive({ keyword: '', status: '', category: '' })
const page = ref(1)
const pageSize = ref(20)
const ocrMode = ref(false)

const list = useAsyncData(() =>
  ocrMode.value
    ? drawingApi.search({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      category: filters.category || undefined,
    })
    : drawingApi.page({
      page: page.value,
      pageSize: pageSize.value,
      keyword: filters.keyword || undefined,
      status: filters.status || undefined,
      category: filters.category || undefined,
    }),
  { ...emptyPage<Drawing>(20), ocrHits: [] as Array<{ drawingId: number; versionId: number; version: string; snippet: string }> },
)

const stats = useAsyncData<DrawingStats>(() => drawingApi.stats(), {
  total: 0, controlled: 0, pending: 0, draft: 0, obsolete: 0,
  changed7d: 0, deniedAccess: 0, allowDownload: 0, buckets: [],
})

const meta = ref<DrawingMeta | null>(null)

function rows(): Drawing[] {
  return list.data.value.list
}

function reload(): void {
  list.reload()
  stats.reload()
}

function applyFilters(): void {
  page.value = 1
  list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.category = ''
  ocrMode.value = false
  applyFilters()
}

const columns: TableColumn[] = [
  { key: 'drawingNo', title: '图纸号', minWidth: 150 },
  { key: 'name', title: '图纸名称', minWidth: 170 },
  { key: 'category', title: '类别', width: 100 },
  { key: 'productName', title: '产品', minWidth: 130 },
  { key: 'currentVersion', title: '受控版本', width: 110 },
  { key: 'versionCount', title: '版本数', width: 84, align: 'right', type: 'number' },
  { key: 'lastChangedAt', title: '最近变更', width: 150 },
  { key: 'status', title: '状态', width: 100 },
  { key: 'ops', title: '操作', width: 200, fixed: 'right' },
]

function statusDict(): Record<string, string> {
  return meta.value?.status ?? FALLBACK_STATUS
}

function categoryDict(): Record<string, string> {
  return meta.value?.category ?? FALLBACK_CATEGORY
}

/* ------------------------------------------------------------------ 详情 */
const detailOpen = ref(false)
const detailBusy = ref(false)
const detail = ref<Drawing | null>(null)
const accessLogs = ref<DrawingAccessLog[]>([])
const accessTotal = ref(0)

async function openDetail(row: Drawing): Promise<void> {
  detailOpen.value = true
  detailBusy.value = true
  detail.value = row
  try {
    const [doc, logs] = await Promise.all([
      drawingApi.detail(row.id),
      drawingApi.accessLogs({ drawingId: row.id, pageSize: 20 }),
    ])
    detail.value = doc
    accessLogs.value = logs.list
    accessTotal.value = logs.total
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    detailBusy.value = false
  }
}

async function refreshDetail(): Promise<void> {
  if (!detail.value) return
  const id = detail.value.id
  detail.value = await drawingApi.detail(id)
  const logs = await drawingApi.accessLogs({ drawingId: id, pageSize: 20 })
  accessLogs.value = logs.list
  accessTotal.value = logs.total
  reload()
}

const versions = computed<DrawingVersion[]>(() => detail.value?.versions ?? [])

function canSubmit(row: DrawingVersion): boolean {
  return row.status === 'DRAFT' || row.status === 'REJECTED'
}

/* ------------------------------------------------------------------ 新建 */
const formOpen = ref(false)
const formBusy = ref(false)
const formError = ref('')
const editing = ref<Drawing | null>(null)
const form = reactive({
  drawingNo: '', name: '', category: 'PART', productCode: '', productName: '',
  ownerName: '', allowDownload: false, allowPrint: true, note: '',
})

function openCreate(): void {
  editing.value = null
  formError.value = ''
  Object.assign(form, {
    drawingNo: '', name: '', category: 'PART', productCode: '', productName: '',
    ownerName: '', allowDownload: meta.value?.allowDownloadDefault ?? false,
    allowPrint: true, note: '',
  })
  formOpen.value = true
}

function openEdit(row: Drawing): void {
  editing.value = row
  formError.value = ''
  Object.assign(form, {
    drawingNo: row.drawingNo,
    name: row.name,
    category: row.category,
    productCode: row.productCode ?? '',
    productName: row.productName ?? '',
    ownerName: row.ownerName ?? '',
    allowDownload: row.allowDownload,
    allowPrint: row.allowPrint,
    note: row.note ?? '',
  })
  formOpen.value = true
}

async function saveForm(): Promise<void> {
  formBusy.value = true
  formError.value = ''
  try {
    const body = { ...form }
    if (editing.value) {
      await drawingApi.update(editing.value.id, body)
      store.notify(`图纸 ${form.drawingNo} 已更新`, 'success')
    } else {
      const created = await drawingApi.create(body)
      store.notify(`图纸 ${created.drawingNo} 已创建，请上传首个版本`, 'success')
    }
    formOpen.value = false
    reload()
    if (detailOpen.value) await refreshDetail()
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    formBusy.value = false
  }
}

/* ------------------------------------------------------------------ 上传版本 */
const uploadOpen = ref(false)
const uploadBusy = ref(false)
const uploadError = ref('')
const uploadTarget = ref<Drawing | null>(null)
const picked = ref<File | null>(null)
const uploaded = ref<UploadResult | null>(null)
const versionForm = reactive({ version: '', changeNote: '', allowDownload: null as boolean | null })

function openUpload(row: Drawing): void {
  uploadTarget.value = row
  picked.value = null
  uploaded.value = null
  uploadError.value = ''
  versionForm.version = nextVersion(row.currentVersion)
  versionForm.changeNote = ''
  versionForm.allowDownload = null
  uploadOpen.value = true
}

function nextVersion(current?: string | null): string {
  const matched = /^([A-Za-z]*)(\d+)$/.exec(current ?? '')
  if (matched) return `${matched[1]}${Number(matched[2]) + 1}`
  if (current) return `${current}.1`
  return 'V1'
}

function onPick(event: Event): void {
  const input = event.target as HTMLInputElement
  picked.value = input.files?.[0] ?? null
}

async function doUpload(): Promise<void> {
  if (!picked.value) {
    uploadError.value = '请先选择图纸文件'
    return
  }
  uploadBusy.value = true
  uploadError.value = ''
  try {
    uploaded.value = await uploadFile(picked.value)
    store.notify(`文件已上传：${uploaded.value.originName}`, 'success')
  } catch (error) {
    uploadError.value = errorMessage(error)
  } finally {
    uploadBusy.value = false
  }
}

async function addVersion(): Promise<void> {
  if (!uploadTarget.value || !uploaded.value) {
    uploadError.value = '请先上传文件'
    return
  }
  if (!versionForm.version.trim()) {
    uploadError.value = '请填写版本号'
    return
  }
  uploadBusy.value = true
  uploadError.value = ''
  try {
    await drawingApi.addVersion(uploadTarget.value.id, {
      version: versionForm.version.trim(),
      fileKey: uploaded.value.fileKey,
      originName: uploaded.value.originName,
      fileSize: uploaded.value.fileSize,
      contentType: uploaded.value.contentType,
      previewKind: uploaded.value.previewKind,
      changeNote: versionForm.changeNote || null,
      allowDownload: versionForm.allowDownload,
    })
    store.notify('版本已新增，提交后可进入受控审批', 'success')
    uploadOpen.value = false
    reload()
    if (detailOpen.value) await refreshDetail()
  } catch (error) {
    uploadError.value = errorMessage(error)
  } finally {
    uploadBusy.value = false
  }
}

/* ------------------------------------------------------------------ 版本动作 */
const acting = ref(false)

async function versionAction(
  version: DrawingVersion,
  action: 'submit' | 'approve' | 'reject' | 'obsolete' | 'restore',
): Promise<void> {
  if (!detail.value) return
  const labels: Record<string, string> = {
    submit: '提交审批', approve: '审批通过', reject: '驳回', obsolete: '作废', restore: '恢复受控',
  }
  if ((action === 'obsolete' || action === 'reject') && !window.confirm(`确认${labels[action]}版本 ${version.version}？`)) return
  acting.value = true
  try {
    const id = detail.value.id
    if (action === 'submit') await drawingApi.submitVersion(id, version.id)
    if (action === 'approve') await drawingApi.approveVersion(id, version.id)
    if (action === 'reject') await drawingApi.rejectVersion(id, version.id, { reason: '图纸评审未通过' })
    if (action === 'obsolete') await drawingApi.obsoleteVersion(id, version.id, { reason: '已被新版本替代' })
    if (action === 'restore') await drawingApi.restoreVersion(id, version.id)
    store.notify(`版本 ${version.version} ${labels[action]}成功`, 'success')
    await refreshDetail()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    acting.value = false
  }
}

/* ------------------------------------------------------------------ 预览 / 下载 */
const previewOpen = ref(false)
const previewBusy = ref(false)
const previewError = ref('')
const previewUrl = ref<string | null>(null)
const previewTitle = ref('')
const previewWatermark = ref<string | null>(null)
const previewRow = ref<Drawing | null>(null)
const previewVersion = ref<DrawingVersion | null>(null)
const previewKind = ref('CAD')
const previewMeta = ref<{ version: string; originName: string; allowDownload: boolean } | null>(
  { version: '', originName: '', allowDownload: false },
)

async function openPreview(row: Drawing, version?: DrawingVersion): Promise<void> {
  previewOpen.value = true
  previewBusy.value = true
  previewError.value = ''
  previewTitle.value = `${row.drawingNo} ${version?.version ?? row.currentVersion ?? ''}`
  previewRow.value = row
  previewVersion.value = version ?? null
  releaseBlob(previewUrl.value)
  previewUrl.value = null
  try {
    const result = await drawingApi.access(row.id, {
      action: 'VIEW',
      versionId: version?.id ?? null,
    })
    previewKind.value = result.previewKind
    previewWatermark.value = result.watermark ?? null
    previewMeta.value = {
      version: result.version,
      originName: result.originName ?? '',
      allowDownload: result.allowDownload,
    }
    if (result.previewKind !== 'CAD') previewUrl.value = await openBlob(result.url)
    if (detailOpen.value) await refreshDetail()
  } catch (error) {
    previewError.value = errorMessage(error)
  } finally {
    previewBusy.value = false
  }
}

function closePreview(): void {
  previewOpen.value = false
  releaseBlob(previewUrl.value)
  previewUrl.value = null
}

function previewOfDetail(row: DrawingVersion): void {
  if (detail.value) void openPreview(detail.value, row)
}

async function download(row: Drawing, version?: DrawingVersion): Promise<void> {
  try {
    const result = await drawingApi.access(row.id, {
      action: 'DOWNLOAD',
      versionId: version?.id ?? null,
    })
    const url = await openBlob(drawingApi.downloadUrl(row.id, result.versionId))
    const link = document.createElement('a')
    link.href = url
    link.download = result.originName ?? 'drawing'
    link.click()
    window.setTimeout(() => releaseBlob(url), 4000)
    store.notify('下载已开始，操作已留痕', 'success')
    if (detailOpen.value) await refreshDetail()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  }
}

/* ------------------------------------------------------------------ 删除 */
const deleting = ref<number | null>(null)

async function remove(row: Drawing): Promise<void> {
  if (!window.confirm(`确认删除图纸 ${row.drawingNo}？版本与关联将一并删除。`)) return
  deleting.value = row.id
  try {
    await drawingApi.remove(row.id)
    store.notify('图纸已删除', 'success')
    if (detail.value?.id === row.id) detailOpen.value = false
    reload()
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    deleting.value = null
  }
}

function formatSize(size?: number | null): string {
  const value = size ?? 0
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`
  if (value >= 1024) return `${(value / 1024).toFixed(0)} KB`
  return `${value} B`
}

onMounted(async () => {
  reload()
  try {
    meta.value = await drawingApi.meta()
  } catch {
    meta.value = null
  }
})
</script>

<template>
  <CfgLayout
    page-id="RD-20"
    :loading="list.loading.value && !rows().length"
    :error="list.error.value"
    @retry="reload"
  >
    <template #head>
      <div class="rd-kpis">
        <QcKpi label="图纸总数" :value="stats.data.value.total" tone="brand" />
        <QcKpi label="受控版本" :value="stats.data.value.controlled" />
        <QcKpi label="待审批" :value="stats.data.value.pending" tone="warn" />
        <QcKpi label="7 日变更" :value="stats.data.value.changed7d" />
        <QcKpi label="拒绝访问次数" :value="stats.data.value.deniedAccess" tone="danger" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建图纸</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="图纸号 / 名称 / 产品 / OCR 全文">
              <input v-model="filters.keyword" class="cfg-input" type="search" placeholder="回车查询" @keyup.enter="applyFilters" />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option v-for="(label, code) in statusDict()" :key="code" :value="code">{{ label }}</option>
              </select>
            </CfgField>
            <CfgField label="类别">
              <select v-model="filters.category" class="cfg-select" @change="applyFilters">
                <option value="">全部类别</option>
                <option v-for="(label, code) in categoryDict()" :key="code" :value="code">{{ label }}</option>
              </select>
            </CfgField>
            <label class="cfg-check">
              <input v-model="ocrMode" type="checkbox" @change="applyFilters" />
              <span>同时检索 OCR 全文</span>
            </label>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        图纸台账
        <span class="cfg-muted">共 {{ list.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="rows()"
          :columns="columns"
          row-key="id"
          :loading="list.loading.value"
          empty="还没有图纸，先新建一张再上传文件"
          testid="rd-drawings"
        >
          <template #cell-drawingNo="{ row }">
            <button class="cfg-link" type="button" @click.stop="openDetail(row)">
              <span class="cfg-mono">{{ row.drawingNo }}</span>
            </button>
            <span v-if="!row.allowDownloadEffective" class="cfg-chip" style="margin-left: 6px">禁下载</span>
          </template>
          <template #cell-name="{ row }">{{ row.name }}</template>
          <template #cell-category="{ row }">
            {{ row.categoryLabel ?? categoryDict()[row.category] ?? row.category }}
          </template>
          <template #cell-productName="{ row }">
            <span :class="row.productName ? '' : 'cfg-muted'">{{ row.productName ?? '—' }}</span>
          </template>
          <template #cell-currentVersion="{ row }">
            <span class="cfg-mono">{{ row.currentVersion ?? '—' }}</span>
          </template>
          <template #cell-versionCount="{ row }">{{ row.versionCount ?? 0 }}</template>
          <template #cell-lastChangedAt="{ row }">
            <span class="cfg-muted">{{ formatDateTime(row.lastChangedAt) }}</span>
          </template>
          <template #cell-status="{ row }">
            <QcStatusTag
              :code="String(row.status)"
              :dict="statusDict()"
              :tones="meta?.statusTones ?? FALLBACK_TONES"
              dot
            />
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" icon="file" @click.stop="openPreview(row)">预览</CfgAction>
              <CfgAction tone="neutral" icon="layers" @click.stop="openUpload(row)">新版本</CfgAction>
              <CfgAction tone="neutral" icon="edit" @click.stop="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="danger" icon="trash" :disabled="deleting === row.id" @click.stop="remove(row)">
                删除
              </CfgAction>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="list.data.value.total"
          @change="list.reload()"
        />
      </div>

      <div v-if="ocrMode && (list.data.value.ocrHits ?? []).length" class="cfg-panel__body">
        <div class="qc-section-title">OCR 全文命中（{{ (list.data.value.ocrHits ?? []).length }} 处）</div>
        <div class="cfg-stack">
          <div v-for="hit in (list.data.value.ocrHits ?? [])" :key="hit.versionId" class="rd-hint">
            <strong class="cfg-mono">{{ hit.version }}</strong>
            · {{ hit.snippet }}
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">图纸口径</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">
            受控图纸不能覆盖：任何修改都必须新增版本再走审批，
            已被派工的工单读取的是**派工时的快照**，换版只推送提醒。
          </div>
          <div class="cfg-row"><span>草稿</span><span class="cfg-muted">可自由替换文件</span></div>
          <div class="cfg-row"><span>待审批</span><span class="cfg-muted">锁定文件，等待工程主管</span></div>
          <div class="cfg-row"><span>受控</span><span class="cfg-muted">可被派工快照引用</span></div>
          <div class="cfg-row"><span>已作废</span><span class="cfg-muted">保留追溯，不能再被引用</span></div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">权限与水印</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">
            水印 {{ meta?.watermarkEnabled ? '已开启' : '已关闭' }}，
            单个文件上限 {{ meta?.maxMb ?? 100 }} MB，
            支持 {{ (meta?.extensions ?? []).join(' / ') || 'PDF / 图片 / CAD' }}。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <!-- 详情抽屉 -->
  <AppDrawer :open="detailOpen" :title="`图纸详情 · ${detail?.drawingNo ?? ''}`" :width="1040" :loading="detailBusy" @close="detailOpen = false">
    <div v-if="detail" class="cfg-stack">
      <div class="cfg-kv"><span class="cfg-kv__label">图纸名称</span><span class="cfg-kv__value">{{ detail.name }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">类别 / 产品</span><span class="cfg-kv__value">{{ detail.categoryLabel ?? detail.category }} · {{ detail.productName ?? '未关联产品' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">当前受控</span><span class="cfg-kv__value cfg-mono">{{ detail.currentVersion ?? '无受控版本' }}</span></div>
      <div class="cfg-kv"><span class="cfg-kv__label">负责人</span><span class="cfg-kv__value">{{ detail.ownerName ?? '—' }}</span></div>
      <div class="cfg-kv">
        <span class="cfg-kv__label">访问策略</span>
        <span class="cfg-kv__value">
          下载 {{ detail.allowDownloadEffective ? '允许' : '禁止' }} · 打印 {{ detail.allowPrintEffective ? '允许' : '禁止' }}
        </span>
      </div>

      <div class="qc-section-title">版本（{{ versions.length }}）</div>
      <AppTable
        :rows="versions"
        :columns="[
          { key: 'version', title: '版本', width: 90 },
          { key: 'status', title: '状态', width: 100 },
          { key: 'previewKind', title: '类型', width: 90 },
          { key: 'originName', title: '文件', minWidth: 180 },
          { key: 'fileSize', title: '大小', width: 90, align: 'right' },
          { key: 'uploadedByName', title: '上传人', width: 110 },
          { key: 'changeNote', title: '变更说明', minWidth: 150 },
          { key: 'ops', title: '操作', width: 220, fixed: 'right' },
        ]"
        row-key="id"
        :show-index="false"
        empty="还没有上传任何版本"
        testid="rd-drawing-versions"
      >
        <template #cell-version="{ row }">
          <span class="cfg-mono">{{ row.version }}</span>
          <span v-if="row.isControlled" class="cfg-chip" style="margin-left: 6px">受控</span>
        </template>
        <template #cell-status="{ row }">
          <QcStatusTag
            :code="String(row.status)"
            :dict="meta?.versionStatus ?? statusDict()"
            :tones="{ DRAFT: 'neutral', PENDING: 'warning', CONTROLLED: 'done', REJECTED: 'delay', OBSOLETE: 'idle' }"
            dot
          />
        </template>
        <template #cell-previewKind="{ row }">{{ row.previewLabel ?? row.previewKind }}</template>
        <template #cell-originName="{ row }"><span class="cfg-mono">{{ row.originName ?? '—' }}</span></template>
        <template #cell-fileSize="{ row }">{{ formatSize(row.fileSize) }}</template>
        <template #cell-uploadedByName="{ row }">{{ row.uploadedByName ?? '—' }}</template>
        <template #cell-changeNote="{ row }">
          <span :class="row.changeNote ? '' : 'cfg-muted'">{{ row.changeNote ?? '—' }}</span>
        </template>
        <template #cell-ops="{ row }">
          <div class="cfg-ops">
            <CfgAction tone="brand" icon="file" @click.stop="previewOfDetail(row)">预览</CfgAction>
            <CfgAction v-if="canSubmit(row)" tone="neutral" icon="check" :disabled="acting" @click.stop="versionAction(row, 'submit')">
              提交
            </CfgAction>
            <CfgAction v-if="row.status === 'PENDING'" tone="neutral" icon="check" :disabled="acting" @click.stop="versionAction(row, 'approve')">
              批准
            </CfgAction>
            <CfgAction v-if="row.status === 'PENDING'" tone="danger" icon="close" :disabled="acting" @click.stop="versionAction(row, 'reject')">
              驳回
            </CfgAction>
            <CfgAction v-if="row.isControlled" tone="danger" icon="power" :disabled="acting" @click.stop="versionAction(row, 'obsolete')">
              作废
            </CfgAction>
            <CfgAction v-if="row.status === 'OBSOLETE'" tone="neutral" icon="reset" :disabled="acting" @click.stop="versionAction(row, 'restore')">
              恢复
            </CfgAction>
          </div>
        </template>
      </AppTable>

      <div class="qc-section-title">访问留痕（{{ accessTotal }}）</div>
      <AppTable
        :rows="accessLogs"
        :columns="[
          { key: 'createdAt', title: '时间', width: 150 },
          { key: 'actionLabel', title: '动作', width: 100 },
          { key: 'userName', title: '操作人', width: 110 },
          { key: 'watermark', title: '水印', minWidth: 200 },
          { key: 'reason', title: '说明', minWidth: 140 },
        ]"
        row-key="id"
        :show-index="false"
        empty="尚无访问记录"
        testid="rd-drawing-access"
      >
        <template #cell-createdAt="{ row }"><span class="cfg-muted">{{ formatDateTime(row.createdAt) }}</span></template>
        <template #cell-actionLabel="{ row }">
          <span :class="row.denied ? 'cfg-danger' : ''">{{ row.actionLabel ?? row.action }}</span>
        </template>
        <template #cell-userName="{ row }">{{ row.userName ?? '—' }}</template>
        <template #cell-watermark="{ row }"><span class="cfg-muted">{{ row.watermark ?? '—' }}</span></template>
        <template #cell-reason="{ row }"><span class="cfg-muted">{{ row.reason ?? '—' }}</span></template>
      </AppTable>
    </div>
  </AppDrawer>

  <!-- 新建 / 编辑 -->
  <AppModal
    :open="formOpen"
    :title="editing ? `编辑图纸 · ${editing.drawingNo}` : '新建图纸'"
    :width="720"
    :loading="formBusy"
    @close="formOpen = false"
    @confirm="saveForm"
  >
    <div class="cfg-stack">
      <div v-if="formError" class="cfg-alert cfg-alert--danger"><span class="cfg-alert__text">{{ formError }}</span></div>
      <CfgField label="图纸号" required>
        <input v-model="form.drawingNo" class="cfg-input" :disabled="!!editing" placeholder="如 DWG-1024" />
      </CfgField>
      <CfgField label="图纸名称" required>
        <input v-model="form.name" class="cfg-input" placeholder="如 主轴箱装配图" />
      </CfgField>
      <CfgField label="类别">
        <select v-model="form.category" class="cfg-select">
          <option v-for="(label, code) in categoryDict()" :key="code" :value="code">{{ label }}</option>
        </select>
      </CfgField>
      <CfgField label="关联产品编码">
        <input v-model="form.productCode" class="cfg-input" placeholder="可留空" />
      </CfgField>
      <CfgField label="关联产品名称">
        <input v-model="form.productName" class="cfg-input" placeholder="可留空" />
      </CfgField>
      <CfgField label="图纸负责人">
        <input v-model="form.ownerName" class="cfg-input" placeholder="默认当前用户" />
      </CfgField>
      <label class="cfg-check"><input v-model="form.allowDownload" type="checkbox" /><span>允许下载</span></label>
      <label class="cfg-check"><input v-model="form.allowPrint" type="checkbox" /><span>允许打印</span></label>
      <CfgField label="备注">
        <textarea v-model="form.note" class="cfg-input" rows="2" />
      </CfgField>
    </div>
  </AppModal>

  <!-- 上传版本 -->
  <AppModal
    :open="uploadOpen"
    :title="`上传新版本 · ${uploadTarget?.drawingNo ?? ''}`"
    :width="720"
    :loading="uploadBusy"
    confirm-text="新增版本"
    @close="uploadOpen = false"
    @confirm="addVersion"
  >
    <div class="cfg-stack">
      <div v-if="uploadError" class="cfg-alert cfg-alert--danger"><span class="cfg-alert__text">{{ uploadError }}</span></div>
      <CfgField label="选择文件" :hint="`支持 ${(meta?.extensions ?? []).join(' / ')}，单个不超过 ${meta?.maxMb ?? 100} MB`">
        <input class="cfg-input" type="file" @change="onPick" />
      </CfgField>
      <div v-if="uploaded" class="cfg-alert">
        <span class="cfg-alert__text">
          已上传：{{ uploaded.originName }}（{{ formatSize(uploaded.fileSize) }} · {{ uploaded.previewLabel }}）
        </span>
      </div>
      <CfgButton v-else variant="soft" icon="arrow-up" :loading="uploadBusy" @click="doUpload">
        先上传到文件通道
      </CfgButton>
      <CfgField label="版本号" required>
        <input v-model="versionForm.version" class="cfg-input" placeholder="如 V2" />
      </CfgField>
      <CfgField label="变更说明">
        <textarea v-model="versionForm.changeNote" class="cfg-input" rows="2" placeholder="本次改了什么" />
      </CfgField>
      <CfgField label="允许下载" hint="留空则继承图纸默认策略">
        <select v-model="versionForm.allowDownload" class="cfg-select">
          <option :value="null">继承图纸默认</option>
          <option :value="true">允许下载</option>
          <option :value="false">禁止下载</option>
        </select>
      </CfgField>
    </div>
  </AppModal>

  <!-- 预览 -->
  <AppModal
    :open="previewOpen"
    :title="`图纸预览 · ${previewTitle}`"
    :width="960"
    :loading="previewBusy"
    confirm-text="关闭"
    @close="closePreview"
    @confirm="closePreview"
  >
    <div class="cfg-stack">
      <div v-if="previewError" class="cfg-alert cfg-alert--danger"><span class="cfg-alert__text">{{ previewError }}</span></div>
      <div v-if="previewMeta" class="cfg-row">
        <span>{{ previewMeta.originName }} · {{ previewMeta.version }}</span>
        <span class="cfg-muted">{{ previewMeta.allowDownload ? '可下载' : '仅在线查看' }}</span>
      </div>
      <div v-if="previewBusy" class="cfg-muted">正在校验权限并留痕…</div>
      <div v-else-if="previewUrl" class="rd-preview">
        <img v-if="previewKind === 'IMAGE'" :src="previewUrl" alt="图纸预览" class="rd-preview__media" />
        <iframe v-else :src="previewUrl" title="图纸预览" class="rd-preview__frame" />
        <div v-if="previewWatermark" class="rd-preview__watermark">
          <span>{{ previewWatermark }}</span>
        </div>
      </div>
      <div v-else-if="!previewError" class="rd-hint">
        CAD 图纸不支持内嵌预览，请使用「下载」在本地查看；下载动作同样会留痕。
      </div>
    </div>
    <template #footer>
      <CfgButton variant="secondary" @click="closePreview">关闭</CfgButton>
      <CfgButton
        v-if="previewMeta?.allowDownload && previewRow"
        variant="primary"
        :loading="previewBusy"
        @click="download(previewRow, previewVersion ?? undefined)"
      >
        下载当前版本
      </CfgButton>
    </template>
  </AppModal>
</template>
