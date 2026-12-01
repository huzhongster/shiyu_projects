<script setup lang="ts">
/**
 * RD-21 图纸访问与派工快照（RD-004 / RD-008 / BR-47）
 *
 * 两个视角：
 * 1. **访问审计**：谁在什么时候看了/下了/打印了哪一版，被拒绝的原因是什么，
 *    当时的水印文本一并留档，用于追责与合规检查；
 * 2. **派工快照**：输入工单号即可看到派工时钉住的图纸版本。已派工的工单
 *    换版不影响它，只推送变更提醒——这里也能手工补固化快照。
 */
import { onMounted, reactive, ref } from 'vue'

import AppTable from '@/components/ui/AppTable.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import { useAppStore } from '@/app/store'
import { formatDateTime } from '@/services/qualityApi'
import { drawingApi, emptyPage } from '@/services/drawingApi'
import type { Drawing, DrawingAccessLog, DrawingMeta, DrawingStats } from '@/services/drawingApi'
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

const filters = reactive({ drawingId: '', userName: '', action: '', denied: '' })
const page = ref(1)
const pageSize = ref(20)

const logs = useAsyncData(
  () =>
    drawingApi.accessLogs({
      page: page.value,
      pageSize: pageSize.value,
      drawingId: filters.drawingId || undefined,
      userName: filters.userName || undefined,
      action: filters.action || undefined,
      denied: filters.denied === '' ? undefined : filters.denied,
    }),
  emptyPage<DrawingAccessLog>(20),
)

const stats = useAsyncData<DrawingStats>(() => drawingApi.stats(), {
  total: 0, controlled: 0, pending: 0, draft: 0, obsolete: 0,
  changed7d: 0, deniedAccess: 0, allowDownload: 0, buckets: [],
})

const meta = ref<DrawingMeta | null>(null)

const columns: TableColumn[] = [
  { key: 'createdAt', title: '访问时间', width: 150 },
  { key: 'drawingId', title: '图纸 ID', width: 90, align: 'right', type: 'number' },
  { key: 'versionId', title: '版本 ID', width: 90, align: 'right', type: 'number' },
  { key: 'action', title: '动作', width: 100 },
  { key: 'userName', title: '操作人', width: 120 },
  { key: 'watermark', title: '水印文本', minWidth: 220 },
  { key: 'reason', title: '说明', minWidth: 160 },
]

function applyFilters(): void {
  page.value = 1
  logs.reload()
}

function resetFilters(): void {
  filters.drawingId = ''
  filters.userName = ''
  filters.action = ''
  filters.denied = ''
  applyFilters()
}

/* ------------------------------------------------------------------ 派工快照 */
const woInput = ref('')
const woBusy = ref(false)
const woDrawings = ref<Drawing[]>([])
const woSnapshots = ref<Record<string, unknown>[]>([])
const woSearched = ref(false)

async function loadWorkOrder(): Promise<void> {
  const id = Number.parseInt(woInput.value.trim(), 10)
  if (!Number.isFinite(id) || id <= 0) {
    store.notify('请输入有效的工单 ID', 'error')
    return
  }
  woBusy.value = true
  try {
    const [list, snapshots] = await Promise.all([
      drawingApi.ofWorkOrder(id),
      drawingApi.snapshots(id),
    ])
    woDrawings.value = list
    woSnapshots.value = snapshots
    woSearched.value = true
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    woBusy.value = false
  }
}

async function capture(): Promise<void> {
  const id = Number.parseInt(woInput.value.trim(), 10)
  if (!Number.isFinite(id) || id <= 0) return
  woBusy.value = true
  try {
    const result = await drawingApi.captureSnapshot(id)
    store.notify(`已固化 ${result.created} 条派工图纸快照`, 'success')
    woSnapshots.value = await drawingApi.snapshots(id)
  } catch (error) {
    store.notify(errorMessage(error), 'error')
  } finally {
    woBusy.value = false
  }
}

function actionDict(): Record<string, string> {
  return meta.value?.access ?? { VIEW: '查看', DOWNLOAD: '下载', PRINT: '打印', DENIED: '被拒绝' }
}

onMounted(async () => {
  logs.reload()
  stats.reload()
  try {
    meta.value = await drawingApi.meta()
  } catch {
    meta.value = null
  }
})
</script>

<template>
  <CfgLayout
    page-id="RD-21"
    :loading="logs.loading.value && !logs.data.value.list.length"
    :error="logs.error.value"
    @retry="logs.reload()"
  >
    <template #head>
      <div class="rd-kpis">
        <QcKpi label="访问记录" :value="logs.data.value.total" tone="brand" />
        <QcKpi label="被拒绝访问" :value="stats.data.value.deniedAccess" tone="danger" />
        <QcKpi label="开放下载图纸" :value="stats.data.value.allowDownload" />
        <QcKpi label="7 日变更" :value="stats.data.value.changed7d" tone="warn" />
      </div>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="logs.reload(); stats.reload()">刷新</CfgButton>
      <CfgButton variant="ghost" icon="clipboard" @click="woInput = ''">清空工单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="图纸 ID">
              <input v-model="filters.drawingId" class="cfg-input" inputmode="numeric" placeholder="回车查询" @keyup.enter="applyFilters" />
            </CfgField>
            <CfgField label="操作人">
              <input v-model="filters.userName" class="cfg-input" placeholder="回车查询" @keyup.enter="applyFilters" />
            </CfgField>
            <CfgField label="动作">
              <select v-model="filters.action" class="cfg-select" @change="applyFilters">
                <option value="">全部动作</option>
                <option v-for="(label, code) in actionDict()" :key="code" :value="code">{{ label }}</option>
              </select>
            </CfgField>
            <CfgField label="是否被拒">
              <select v-model="filters.denied" class="cfg-select" @change="applyFilters">
                <option value="">不限</option>
                <option value="1">仅被拒绝</option>
                <option value="0">仅成功</option>
              </select>
            </CfgField>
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
        访问审计
        <span class="cfg-muted">水印文本即当时的留痕内容</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="logs.data.value.list"
          :columns="columns"
          row-key="id"
          :loading="logs.loading.value"
          empty="还没有访问记录"
          testid="rd-drawing-audit"
        >
          <template #cell-createdAt="{ row }"><span class="cfg-muted">{{ formatDateTime(row.createdAt) }}</span></template>
          <template #cell-drawingId="{ row }"><span class="cfg-mono">#{{ row.drawingId }}</span></template>
          <template #cell-versionId="{ row }"><span class="cfg-mono">#{{ row.versionId ?? '—' }}</span></template>
          <template #cell-action="{ row }">
            <QcStatusTag
              :code="row.denied ? 'DENIED' : String(row.action)"
              :dict="actionDict()"
              :tones="{ VIEW: 'done', DOWNLOAD: 'running', PRINT: 'idle', DENIED: 'delay' }"
              dot
            />
          </template>
          <template #cell-userName="{ row }">{{ row.userName ?? '—' }}</template>
          <template #cell-watermark="{ row }"><span class="cfg-muted">{{ row.watermark ?? '—' }}</span></template>
          <template #cell-reason="{ row }">
            <span :class="row.denied ? 'cfg-danger' : 'cfg-muted'">{{ row.reason ?? '—' }}</span>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="logs.data.value.total"
          @change="logs.reload()"
        />
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">派工快照查询</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="工单 ID" hint="按工单号定位派工时的图纸版本">
              <input v-model="woInput" class="cfg-input" inputmode="numeric" placeholder="如 12" @keyup.enter="loadWorkOrder" />
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" :loading="woBusy" @click="loadWorkOrder">查询</CfgButton>
              <CfgButton variant="soft" icon="save" :loading="woBusy" @click="capture">固化快照</CfgButton>
            </div>
            <template v-if="woSearched">
              <div class="qc-section-title">可用图纸（{{ woDrawings.length }}）</div>
              <div v-for="item in woDrawings" :key="item.id" class="rd-hint">
                <strong class="cfg-mono">{{ item.drawingNo }}</strong> {{ item.name }}
                <span class="cfg-muted">· {{ item.currentVersion ?? '无受控版本' }}</span>
              </div>
              <div class="qc-section-title">已固化快照（{{ woSnapshots.length }}）</div>
              <div v-for="(item, index) in woSnapshots" :key="index" class="cfg-row">
                <span class="cfg-mono">{{ item.drawingNo ?? item.drawingId }}</span>
                <span class="cfg-muted">{{ item.version ?? '—' }} · {{ formatDateTime(item.capturedAt as string) }}</span>
              </div>
              <div v-if="!woSnapshots.length" class="rd-hint">该工单还没有固化快照，派工时会自动钉住当时的受控版本。</div>
            </template>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">审计口径</div>
        <div class="cfg-panel__body">
          <div class="rd-hint">
            查看会被记录，下载/打印被拒绝时也会落一条 DENIED，
            方便发现「越权取图」行为。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
