<script setup lang="ts">
/**
 * 通用导入中心（CFG-11 与 BAS-13 共用）。
 *
 * 三步走：
 * 1. **选模板**（`/imports/templates` 返回列定义、必填、枚举、引用字段）；
 * 2. **校对数据**：拖拽文件 / 粘贴 CSV / JSON，解析后逐格预览；
 * 3. **预检 → 执行**：预检不落库、逐行给错，通过后再执行（受 `IMPORT_TEMPLATE` 能力开关门禁，40307）。
 *
 * 页面自身不含路由语义，由宿主页把 `pageId` 传进来，因此 CFG-11 与 BAS-13
 * 复用同一套逻辑，只有标题与提示文案不同。
 */
import { computed, onMounted, ref, watch } from 'vue'

import { useAppStore } from '@/app/store'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { ApiError } from '@/services/http'
import { IMPORT_MODES, importsApi } from '@/services/importApi'
import type {
  ImportColumn,
  ImportExecuteResult,
  ImportJobRow,
  ImportMode,
  ImportPrecheck,
  ImportRowError,
  ImportTemplate,
} from '@/services/importApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const props = withDefaults(
  defineProps<{
    /** 页面标识，透传给 `CfgLayout`。 */
    pageId: string
    /** 顶部说明文案，不同宿主可以给出各自的口径解释。 */
    hint?: string
  }>(),
  { hint: '' },
)

const store = useAppStore()

const templates = useAsyncData(() => importsApi.templates(), { list: [] as ImportTemplate[], total: 0 })
const jobs = useAsyncData(() => importsApi.jobs(20), { list: [] as ImportJobRow[], total: 0 })

const templateType = ref('')
const keyword = ref('')
const mode = ref<ImportMode>('ADD_ONLY')
const source = ref('')
const firstRowIsHeader = ref(true)
const parsed = ref<Array<Record<string, unknown>>>([])
const parseError = ref('')
const precheck = ref<ImportPrecheck | null>(null)
const executeResult = ref<ImportExecuteResult | null>(null)
const checking = ref(false)
const executing = ref(false)
const dragging = ref(false)

const loading = computed(() => templates.loading.value || jobs.loading.value)
// 页面级错误只由模板（主数据）决定；任务列表失败在右侧面板内提示，避免抹掉导入结果
const errorText = computed(() => templates.error.value)

const template = computed<ImportTemplate | null>(
  () => templates.data.value.list.find((row) => row.templateType === templateType.value) ?? null,
)

const visibleTemplates = computed(() => {
  const key = keyword.value.trim().toLowerCase()
  const list = templates.data.value.list
  if (!key) return list
  return list.filter(
    (row) =>
      row.name.toLowerCase().includes(key) ||
      row.templateType.toLowerCase().includes(key) ||
      (row.entity ?? '').toLowerCase().includes(key),
  )
})

const modeHint = computed(() => IMPORT_MODES.find((item) => item.value === mode.value)?.hint ?? '')

const columns = computed(() => template.value?.columns ?? [])

/** 已选文件（xlsx 走 base64，csv 直接读文本）优先，否则用粘贴出来的行。 */
const uploadedBase64 = ref('')
const uploadedName = ref('')
const downloaded = ref(false)
const downloading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const uploading = computed(() => uploadedBase64.value !== '')

/** 当前处于第几步：1 选模板 / 2 校对数据 / 3 预检执行。 */
const step = computed(() => {
  if (executeResult.value) return 3
  if (precheck.value) return 3
  if (!template.value) return 1
  if (!parsed.value.length && !uploading.value) return 2
  return 3
})

const STEPS = [
  { no: 1, label: '选模板', hint: '按模板列定义导入' },
  { no: 2, label: '校对数据', hint: '拖文件或粘贴内容' },
  { no: 3, label: '预检执行', hint: '预检不落库' },
] as const

const JOB_STATUS: Record<string, string> = {
  DONE: '已完成',
  SUCCESS: '已完成',
  FAILED: '失败',
  PARTIAL: '部分成功',
  RUNNING: '执行中',
  PENDING: '待执行',
}

function jobLabel(status: string | undefined): string {
  const key = String(status ?? '').toUpperCase()
  return JOB_STATUS[key] ?? (status || '—')
}

function jobTone(status: string | undefined): 'done' | 'delay' | 'warning' | 'neutral' {
  const key = String(status ?? '').toUpperCase()
  if (key === 'DONE' || key === 'SUCCESS') return 'done'
  if (key === 'FAILED') return 'delay'
  if (key === 'PARTIAL') return 'warning'
  return 'neutral'
}

/** 生成可直接粘贴的示例（首行列名 + 一行示例值）。 */
const sampleCsv = computed(() => {
  if (!columns.value.length) return ''
  const head = columns.value.map((col) => col.label).join(',')
  const row = columns.value.map((col, index) => sampleValue(col, index)).join(',')
  return `${head}\n${row}`
})

/** 示例值：优先用模板默认值/枚举，其次按字段语义猜一个，避免整行都是空值。 */
function sampleValue(col: ImportColumn, index: number): string {
  if (col.default !== null && col.default !== undefined && col.default !== '') return String(col.default)
  if (col.enum?.length) return col.enum[0] ?? ''
  const key = col.key.toLowerCase()
  if (key === 'code' || key.endsWith('no') || key.endsWith('_no')) return 'DEMO001'
  if (key.includes('name')) return '示例数据'
  if (key.includes('phone') || key.includes('mobile')) return '13800000000'
  if (key.includes('contact')) return '张三'
  if (key.includes('address')) return '示例地址'
  if (key.includes('spec')) return '标准规格'
  if (col.type === 'date' || col.type === 'datetime') return '2026-01-01'
  if (col.type === 'number' || col.type === 'int' || col.type === 'decimal') return '1'
  if (col.type === 'bool' || col.type === 'boolean') return 'true'
  return col.required ? `DEMO${String(index + 1).padStart(2, '0')}` : ''
}

function resetResult(): void {
  precheck.value = null
  executeResult.value = null
}

watch(templateType, () => {
  parsed.value = []
  source.value = ''
  parseError.value = ''
  clearUpload()
  downloaded.value = false
  resetResult()
})

/** 极简 CSV 解析：支持逗号/制表符分隔、双引号包裹、`#` 注释行。 */
function parseSource(): void {
  parseError.value = ''
  resetResult()
  const text = source.value.trim()
  if (!text) {
    parseError.value = '请先粘贴导入数据'
    parsed.value = []
    return
  }
  if (text.startsWith('[') || text.startsWith('{')) {
    try {
      const data = JSON.parse(text) as unknown
      const rows = Array.isArray(data) ? data : [data]
      parsed.value = rows as Array<Record<string, unknown>>
      if (!parsed.value.length) parseError.value = 'JSON 中没有数据行'
      return
    } catch (err) {
      parsed.value = []
      parseError.value = `JSON 解析失败：${err instanceof Error ? err.message : String(err)}`
      return
    }
  }
  const keys = columns.value.map((col) => col.key)
  if (!keys.length) {
    parseError.value = '请先选择导入模板'
    return
  }
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith('#'))
  if (!lines.length) {
    parseError.value = '没有有效数据行'
    return
  }
  const body = firstRowIsHeader.value ? lines.slice(1) : lines
  const rows: Array<Record<string, unknown>> = []
  body.forEach((line) => {
    const cells = line
      .split(/\t|,/)
      .map((cell) => cell.trim().replace(/^"|"$/g, ''))
    const row: Record<string, unknown> = {}
    keys.forEach((key, i) => {
      if (cells[i] !== undefined && cells[i] !== '') row[key] = cells[i]
    })
    if (!Object.keys(row).length) return
    rows.push(row)
  })
  parsed.value = rows
  if (!rows.length) parseError.value = '除表头外没有数据行'
}

/** 提交给后端的行数据（预览行号只用于前端展示，不进 payload）。 */
function payloadRows(): Array<Record<string, unknown>> {
  return parsed.value.map((row) => ({ ...row }))
}

function sourcePayload(): {
  rows?: Array<Record<string, unknown>>
  fileBase64?: string
  fileName?: string
} {
  if (uploadedBase64.value) {
    return { fileBase64: uploadedBase64.value, fileName: uploadedName.value }
  }
  return { rows: payloadRows() }
}

function clearUpload(): void {
  uploadedBase64.value = ''
  uploadedName.value = ''
}

/** 下载后端生成的空模板（列名 + 一行示例）。 */
async function downloadTemplate(): Promise<void> {
  if (!templateType.value) {
    store.notify('请先选择导入模板', 'error')
    return
  }
  downloading.value = true
  try {
    await importsApi.templateDownload(templateType.value)
    downloaded.value = true
    store.notify('模板已下载', 'success')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    downloading.value = false
  }
}

/** 选中文件：xlsx 走 base64 交后端解析，csv/txt 直接读文本本地预览。 */
async function handleFile(file: File): Promise<void> {
  parseError.value = ''
  resetResult()
  const lower = file.name.toLowerCase()
  if (lower.endsWith('.xlsx') || lower.endsWith('.xlsm') || lower.endsWith('.xls')) {
    try {
      uploadedBase64.value = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result ?? ''))
        reader.onerror = () => reject(new Error('文件读取失败'))
        reader.readAsDataURL(file)
      })
      uploadedName.value = file.name
      source.value = ''
      parsed.value = []
      store.notify(`已选择 ${file.name}，可直接预检`, 'success')
    } catch (err) {
      clearUpload()
      parseError.value = errorMessage(err)
    }
    return
  }
  clearUpload()
  try {
    source.value = await file.text()
  } catch (err) {
    parseError.value = errorMessage(err)
    return
  }
  uploadedName.value = file.name
  parseSource()
}

async function onFilePicked(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) await handleFile(file)
}

function onDrop(event: DragEvent): void {
  dragging.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) void handleFile(file)
}

/** 当前已解析数据的行数（上传 xlsx 时为未知，按 0 展示）。 */
const rowCount = computed(() => parsed.value.length)

/** 预检里出错的业务行号集合，用于在预览表里高亮。 */
const errorRows = computed(() => {
  const rows = precheck.value?.errors ?? []
  return new Set(rows.map((item: ImportRowError) => item.row))
})

/** 预检错误按字段分组，方便一眼看出是「编码重复」还是「必填缺失」。 */
const errorGroups = computed(() => {
  const groups = new Map<string, ImportRowError[]>()
  for (const item of precheck.value?.errors ?? []) {
    const key = item.field ?? '整行'
    const list = groups.get(key)
    if (list) list.push(item)
    else groups.set(key, [item])
  }
  return Array.from(groups, ([field, items]) => ({ field, items }))
})

const precheckStats = computed(() => [
  { key: 'row', label: '数据行', value: precheck.value?.rowCnt ?? rowCount.value },
  { key: 'ok', label: '可新增', value: precheck.value?.okCnt ?? 0 },
  { key: 'update', label: '将更新', value: precheck.value?.updateCnt ?? 0 },
  { key: 'skip', label: '将跳过', value: precheck.value?.skipCnt ?? 0 },
  { key: 'err', label: '错误行', value: precheck.value?.errCnt ?? 0 },
])

function stepDone(no: number): boolean {
  if (no === 1) return Boolean(template.value)
  if (no === 2) return parsed.value.length > 0 || uploading.value
  return Boolean(precheck.value || executeResult.value)
}

/** 下载某次导入的全量错误清单（CSV）。 */
async function downloadErrors(jobId: number | string | undefined): Promise<void> {
  if (jobId === undefined || jobId === null) return
  try {
    await importsApi.errorsCsv(jobId)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function runPrecheck(): Promise<void> {
  if (!templateType.value) {
    store.notify('请先选择导入模板', 'error')
    return
  }
  if (!parsed.value.length && !uploadedBase64.value) parseSource()
  if (!parsed.value.length && !uploadedBase64.value) {
    store.notify(parseError.value || '没有可预检的数据', 'error')
    return
  }
  checking.value = true
  executeResult.value = null
  try {
    precheck.value = await importsApi.precheck({
      templateType: templateType.value,
      mode: mode.value,
      ...sourcePayload(),
    })
    store.notify(
      precheck.value.pass
        ? `预检通过：${precheck.value.rowCnt} 行，可执行导入`
        : `预检发现 ${precheck.value.errCnt} 行错误`,
      precheck.value.pass ? 'success' : 'error',
    )
  } catch (err) {
    precheck.value = null
    store.notify(errorMessage(err), 'error')
  } finally {
    checking.value = false
  }
}

async function runExecute(): Promise<void> {
  if (!templateType.value || (!parsed.value.length && !uploadedBase64.value)) {
    store.notify('请先选择模板并解析数据', 'error')
    return
  }
  if (precheck.value && !precheck.value.pass) {
    store.notify('预检未通过，请先修正错误行', 'error')
    return
  }
  executing.value = true
  try {
    executeResult.value = await importsApi.execute({
      templateType: templateType.value,
      mode: mode.value,
      ...sourcePayload(),
    })
    store.notify(
      `导入完成：成功 ${executeResult.value.okCnt} 行，跳过 ${executeResult.value.skipCnt} 行，失败 ${executeResult.value.errCnt} 行`,
      executeResult.value.errCnt ? 'error' : 'success',
    )
    await jobs.reload()
  } catch (err) {
    const disabled = err instanceof ApiError && err.code === 40307
    store.notify(
      disabled
        ? '导入能力已关闭，请在「系统 → 能力开关」中开启「模板导入」'
        : errorMessage(err),
      'error',
    )
  } finally {
    executing.value = false
  }
}

function fillSample(): void {
  source.value = sampleCsv.value
  parseSource()
}

/* ------------------------------------------------------------------ 任务详情 */
const jobDetail = ref<(ImportJobRow & { errors?: ImportRowError[] }) | null>(null)
const jobLoading = ref(false)

async function openJob(job: ImportJobRow): Promise<void> {
  jobLoading.value = true
  jobDetail.value = { ...job }
  try {
    jobDetail.value = await importsApi.job(job.id)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    jobLoading.value = false
  }
}

function closeJob(): void {
  jobDetail.value = null
}

const jobDetailErrors = computed(() => jobDetail.value?.errors ?? [])

const jobDetailGroups = computed(() => {
  const groups = new Map<string, ImportRowError[]>()
  for (const item of jobDetailErrors.value) {
    const key = item.field ?? '整行'
    const list = groups.get(key)
    if (list) list.push(item)
    else groups.set(key, [item])
  }
  return Array.from(groups, ([field, items]) => ({ field, items }))
})

function jobPct(job: ImportJobRow): number {
  if (!job.rowCnt) return 0
  return Math.round(((job.okCnt || 0) / job.rowCnt) * 100)
}

async function reloadAll(): Promise<void> {
  await Promise.all([templates.reload(), jobs.reload()])
}

onMounted(() => {
  void reloadAll()
})
</script>

<template>
  <CfgLayout :page-id="props.pageId" :loading="loading" :error="errorText" @retry="reloadAll">
    <template #head>
      <span class="cfg-muted">
        {{ props.hint || '先预检再执行，预检不落库；执行受「模板导入」能力开关管控，关闭时接口直接返回 40307。' }}
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="filter" :loading="checking" @click="runPrecheck">预检</CfgButton>
      <CfgButton variant="primary" icon="check" :loading="executing" @click="runExecute">执行导入</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          导入模板<span class="cfg-muted">{{ templates.data.value.total }} 个</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <CfgField label="筛选">
            <input v-model="keyword" class="cfg-input" placeholder="模板名 / 编码" />
          </CfgField>
          <div class="import-cards">
            <button
              v-for="row in visibleTemplates"
              :key="row.templateType"
              type="button"
              class="import-card"
              :class="{ 'is-active': row.templateType === templateType }"
              @click="templateType = row.templateType"
            >
              <span class="import-card__icon"><CfgIcon name="file" :size="16" /></span>
              <span class="import-card__main">
                <span class="import-card__name">{{ row.name }}</span>
                <span class="import-card__meta">
                  <span class="cfg-mono">{{ row.templateType }}</span>
                  <span>{{ row.columns.length }} 列</span>
                </span>
              </span>
              <CfgIcon v-if="row.templateType === templateType" name="check" :size="14" />
            </button>
            <div v-if="!visibleTemplates.length" class="cfg-empty">
              {{ keyword ? '没有匹配的模板' : '没有可用的导入模板' }}
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="import-steps">
        <div
          v-for="item in STEPS"
          :key="item.no"
          class="import-step"
          :class="{ 'is-done': stepDone(item.no), 'is-active': step === item.no }"
        >
          <span class="import-step__no">
            <CfgIcon v-if="stepDone(item.no) && step !== item.no" name="check" :size="12" />
            <template v-else>{{ item.no }}</template>
          </span>
          <span class="import-step__text">
            <span class="import-step__label">{{ item.label }}</span>
            <span class="import-step__hint">{{ item.hint }}</span>
          </span>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>{{ template?.name ?? '导入数据' }}</span>
          <span class="cfg-muted">{{ template?.hint ?? '支持粘贴 CSV（逗号/制表符分隔）或 JSON 数组' }}</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!template" class="cfg-empty">请先在左侧选择导入模板</div>
          <template v-else>
            <div class="cfg-inline" style="gap: var(--sp-4)">
              <CfgField label="导入模式" :hint="modeHint">
                <select v-model="mode" class="cfg-select" style="width: 200px">
                  <option v-for="item in IMPORT_MODES" :key="item.value" :value="item.value">
                    {{ item.label }}
                  </option>
                </select>
              </CfgField>
              <CfgField label="首行是表头">
                <label class="cfg-check">
                  <input v-model="firstRowIsHeader" type="checkbox" />
                  跳过第一行
                </label>
              </CfgField>
              <CfgButton variant="soft" size="sm" icon="copy" @click="fillSample">填入示例</CfgButton>
              <CfgButton
                variant="soft"
                size="sm"
                icon="arrow-down"
                :loading="downloading"
                :disabled="!templateType"
                @click="downloadTemplate"
              >{{ downloaded ? '再次下载模板' : '下载模板' }}</CfgButton>
              <CfgButton variant="ghost" size="sm" icon="refresh" @click="parseSource">重新解析</CfgButton>
            </div>

            <div
              class="import-drop"
              :class="{ 'is-dragging': dragging, 'is-filled': uploading || rowCount > 0 }"
              role="button"
              tabindex="0"
              @click="fileInput?.click()"
              @keydown.enter.prevent="fileInput?.click()"
              @dragover.prevent="dragging = true"
              @dragleave.prevent="dragging = false"
              @drop.prevent="onDrop"
            >
              <span class="import-drop__icon"><CfgIcon name="clipboard" :size="20" /></span>
              <span class="import-drop__text">
                <span class="import-drop__title">
                  {{ uploadedName || (rowCount ? `已解析 ${rowCount} 行` : '把 CSV / Excel 拖到这里，或点击选择文件') }}
                </span>
                <span class="import-drop__hint">
                  {{
                    uploading
                      ? 'Excel 交后端解析，可直接预检'
                      : rowCount
                        ? '也可以直接在下方修改内容后重新解析'
                        : 'CSV 本地解析预览；xlsx/xls 走 base64 上传'
                  }}
                </span>
              </span>
              <CfgButton
                v-if="uploadedName"
                variant="ghost"
                size="sm"
                icon="close"
                @click.stop="clearUpload(); parseError = ''"
              >清除</CfgButton>
            </div>
            <input
              ref="fileInput"
              type="file"
              accept=".csv,.xlsx,.xlsm,.xls,text/csv"
              hidden
              data-testid="import-file"
              @change="onFilePicked"
            />

            <CfgField label="数据" hint="列顺序需与模板一致；也可直接粘贴 JSON 数组">
              <textarea
                v-model="source"
                class="cfg-textarea cfg-textarea--mono"
                rows="6"
                :placeholder="sampleCsv || '粘贴数据…'"
              ></textarea>
            </CfgField>

            <div v-if="parseError" class="cfg-alert">
              <span class="cfg-alert__icon">!</span>
              <span class="cfg-alert__text">{{ parseError }}</span>
            </div>

            <div class="cfg-inline" style="gap: var(--sp-2); flex-wrap: wrap">
              <span class="cfg-muted">模板列：</span>
              <span v-for="col in columns" :key="col.key" class="cfg-chip cfg-chip--static">
                {{ col.label }}<template v-if="col.required"> *</template>
                <span class="cfg-mono">{{ col.key }}</span>
              </span>
            </div>

            <div v-if="rowCount" class="cfg-stack">
              <div class="cfg-stats import-stats">
                <div v-for="item in precheckStats" :key="item.key" class="cfg-stat">
                  <div class="cfg-stat__head">
                    <span class="cfg-stat__label">{{ item.label }}</span>
                  </div>
                  <span
                    class="cfg-stat__value"
                    :class="{ 'cfg-danger': item.key === 'err' && item.value > 0 }"
                  >{{ item.value }}</span>
                </div>
              </div>

              <div class="cfg-inline">
                <AppTag tone="neutral" size="sm">已解析 {{ rowCount }} 行</AppTag>
                <AppTag v-if="precheck" :tone="precheck.pass ? 'done' : 'delay'" size="sm">
                  预检{{ precheck.pass ? '通过' : '未通过' }}
                </AppTag>
                <AppTag v-if="precheck && precheck.errCnt" tone="delay" size="sm">
                  {{ precheck.errCnt }} 行待修正
                </AppTag>
                <span v-if="precheck && precheck.pass" class="cfg-muted">
                  可以直接点右上角「执行导入」
                </span>
              </div>

              <div style="max-height: 280px; overflow: auto">
                <table class="cfg-table">
                  <thead>
                    <tr>
                      <th style="width: 60px">行</th>
                      <th v-for="col in columns" :key="col.key">{{ col.label }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="(row, index) in parsed.slice(0, 100)"
                      :key="index"
                      :class="{ 'import-row--bad': errorRows.has(index + 1) }"
                    >
                      <td class="cfg-mono">{{ index + 1 }}</td>
                      <td v-for="col in columns" :key="col.key" class="cfg-mono">
                        {{ row[col.key] ?? '' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-if="rowCount > 100" class="cfg-field__hint">
                仅预览前 100 行；行号从数据行算起（不含表头），与预检报错一致。
              </div>
            </div>
            <div v-else-if="uploading" class="cfg-field__hint">
              已选择 Excel 文件，行数与错误明细由后端在预检后返回。
            </div>
          </template>
        </div>
      </div>

      <div v-if="precheck" class="cfg-panel">
        <div class="cfg-panel__head">
          预检结果
          <AppTag :tone="precheck.pass ? 'done' : 'delay'" size="sm">
            {{ precheck.pass ? '通过' : '未通过' }}
          </AppTag>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-alert" :class="{ 'import-alert--ok': precheck.pass }">
            <span class="cfg-alert__icon">{{ precheck.pass ? '✓' : '!' }}</span>
            <span class="cfg-alert__text">
              {{ precheck.templateName }} ｜ {{ precheck.rowCnt }} 行：新增 {{ precheck.okCnt }}、更新
              {{ precheck.updateCnt }}、跳过 {{ precheck.skipCnt }}、错误 {{ precheck.errCnt }}
            </span>
          </div>

          <div v-if="errorGroups.length" class="cfg-stack">
            <div v-for="group in errorGroups" :key="group.field" class="import-group">
              <div class="import-group__head">
                <span class="cfg-strong">{{ group.field }}</span>
                <AppTag tone="delay" size="sm">{{ group.items.length }} 条</AppTag>
              </div>
              <div
                v-for="(err, index) in group.items.slice(0, 20)"
                :key="index"
                class="import-group__row"
              >
                <span class="cfg-mono">第 {{ err.row }} 行</span>
                <span>{{ err.message }}</span>
              </div>
              <div v-if="group.items.length > 20" class="cfg-field__hint">
                仅显示前 20 条，共 {{ group.items.length }} 条
              </div>
            </div>
          </div>
          <div v-else-if="precheck.conflicts.length" class="cfg-field__hint">
            检测到 {{ precheck.conflicts.length }} 条冲突（按唯一键匹配到已有数据，更新模式下会覆盖）。
          </div>
        </div>
      </div>

      <div v-if="executeResult" class="cfg-panel">
        <div class="cfg-panel__head">
          执行结果
          <AppTag :tone="executeResult.errCnt ? 'warning' : 'done'" size="sm">
            {{ jobLabel(executeResult.status) }}
          </AppTag>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-kv">
            <span class="cfg-kv__label">任务号</span>
            <span class="cfg-kv__value cfg-mono">{{ executeResult.jobNo }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">成功 / 跳过 / 失败</span>
            <span class="cfg-kv__value cfg-mono">
              {{ executeResult.okCnt }} / {{ executeResult.skipCnt }} / {{ executeResult.errCnt }}
            </span>
          </div>
          <div v-if="executeResult.message" class="cfg-field__hint">{{ executeResult.message }}</div>
          <div class="cfg-inline" style="margin-top: var(--sp-2)">
            <CfgButton
              v-if="executeResult.errCnt"
              variant="ghost"
              size="sm"
              icon="arrow-down"
              data-testid="import-errors-download"
              @click="downloadErrors(executeResult.jobId)"
            >下载错误清单</CfgButton>
            <CfgButton variant="ghost" size="sm" icon="inbox" @click="jobs.reload()">刷新任务列表</CfgButton>
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          导入任务<span class="cfg-muted">{{ jobs.data.value.total }} 条</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div v-if="jobs.error.value" class="cfg-field__hint">任务列表加载失败：{{ jobs.error.value }}</div>
          <div class="cfg-list">
            <button
              v-for="job in jobs.data.value.list"
              :key="job.id"
              type="button"
              class="cfg-list__item"
              @click="openJob(job)"
            >
              <span class="cfg-list__icon"><CfgIcon name="inbox" :size="14" /></span>
              <span class="cfg-list__item-main">
                {{ job.jobNo }}
                <span class="cfg-list__item-sub">
                  {{ job.templateType }} · {{ job.mode }} · 成功 {{ job.okCnt }}/{{ job.rowCnt }}
                </span>
              </span>
              <AppTag :tone="jobTone(job.status)" size="sm">{{ jobLabel(job.status) }}</AppTag>
            </button>
            <div v-if="!jobs.data.value.list.length" class="cfg-empty">暂无导入任务</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppDrawer :open="jobDetail !== null" :title="`导入任务 · ${jobDetail?.jobNo ?? ''}`" :width="640" @close="closeJob">
    <div v-if="jobDetail" class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">任务概况</div>
        <div class="cfg-panel__body">
          <div class="cfg-kv">
            <span class="cfg-kv__label">模板</span>
            <span class="cfg-kv__value">{{ jobDetail.templateType }}</span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">模式</span>
            <span class="cfg-kv__value">
              {{ IMPORT_MODES.find((item) => item.value === jobDetail?.mode)?.label ?? jobDetail.mode }}
            </span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">状态</span>
            <span class="cfg-kv__value">
              <AppTag :tone="jobTone(jobDetail.status)" size="sm">{{ jobLabel(jobDetail.status) }}</AppTag>
            </span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">成功 / 跳过 / 失败</span>
            <span class="cfg-kv__value cfg-mono">
              {{ jobDetail.okCnt }} / {{ jobDetail.skipCnt }} / {{ jobDetail.errCnt }}
            </span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">创建时间</span>
            <span class="cfg-kv__value cfg-mono">{{ jobDetail.createdAt ?? '—' }}</span>
          </div>
          <div class="cfg-meter">
            <div class="cfg-meter__bar" :style="{ width: `${jobPct(jobDetail)}%` }" />
          </div>
          <div class="cfg-field__hint">成功率 {{ jobPct(jobDetail) }}%（成功 {{ jobDetail.okCnt }} / 共 {{ jobDetail.rowCnt }} 行）</div>
          <div v-if="jobDetail.message" class="cfg-field__hint">{{ jobDetail.message }}</div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          错误明细
          <AppTag v-if="jobDetailErrors.length" tone="delay" size="sm">{{ jobDetailErrors.length }} 条</AppTag>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div v-if="jobLoading" class="cfg-field__hint">加载中…</div>
          <div v-else-if="!jobDetailErrors.length" class="cfg-empty">这次导入没有错误行</div>
          <template v-else>
            <div v-for="group in jobDetailGroups" :key="group.field" class="import-group">
              <div class="import-group__head">
                <span class="cfg-strong">{{ group.field }}</span>
                <AppTag tone="delay" size="sm">{{ group.items.length }} 条</AppTag>
              </div>
              <div v-for="(err, index) in group.items.slice(0, 30)" :key="index" class="import-group__row">
                <span class="cfg-mono">第 {{ err.row }} 行</span>
                <span>{{ err.message }}</span>
              </div>
              <div v-if="group.items.length > 30" class="cfg-field__hint">
                仅显示前 30 条，下载 CSV 可看全部
              </div>
            </div>
          </template>
          <CfgButton
            variant="ghost"
            size="sm"
            icon="arrow-down"
            :disabled="!jobDetailErrors.length"
            @click="downloadErrors(jobDetail?.id)"
          >下载错误清单</CfgButton>
        </div>
      </div>
    </div>
  </AppDrawer>
</template>

<style scoped>
.import-cards {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: var(--sp-2);
}

.import-card {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: 7px var(--sp-2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  color: var(--text-1);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-standard), background-color var(--dur-fast) var(--ease-standard);
}

.import-card:hover {
  border-color: var(--line-strong);
  background: var(--fill-2);
}

.import-card.is-active {
  border-color: var(--brand-500);
  background: var(--brand-50);
  color: var(--brand-ink);
}

.import-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 24px;
  width: 24px;
  height: 24px;
  border-radius: var(--r-sm);
  color: var(--brand-ink);
  background: var(--brand-50);
}

.import-card__main {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
}

.import-card__name {
  overflow: hidden;
  font-size: var(--fs-13);
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.import-card__meta {
  display: flex;
  gap: var(--sp-2);
  color: var(--text-3);
  font-size: var(--fs-12);
}

.import-steps {
  display: flex;
  gap: var(--sp-2);
}

.import-step {
  display: flex;
  align-items: center;
  flex: 1;
  gap: var(--sp-2);
  padding: 7px var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.import-step.is-active {
  border-color: var(--brand-500);
  background: var(--brand-50);
}

.import-step__no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 20px;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  color: var(--text-3);
  background: var(--fill-2);
  font-size: var(--fs-12);
  font-weight: 600;
}

.import-step.is-active .import-step__no {
  color: #fff;
  background: var(--brand-500);
}

.import-step.is-done:not(.is-active) .import-step__no {
  color: var(--brand-ink);
  background: var(--brand-50);
}

.import-step__text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.import-step__label {
  font-size: var(--fs-13);
  font-weight: 600;
}

.import-step__hint {
  overflow: hidden;
  color: var(--text-3);
  font-size: var(--fs-12);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.import-drop {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-3);
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
  background: var(--fill-2);
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-standard), background-color var(--dur-fast) var(--ease-standard);
}

.import-drop:hover,
.import-drop.is-dragging {
  border-color: var(--brand-500);
  background: var(--brand-50);
}

.import-drop.is-filled {
  border-style: solid;
  border-color: var(--brand-500);
  background: var(--brand-50);
}

.import-drop__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 34px;
  width: 34px;
  height: 34px;
  border-radius: var(--r-sm);
  color: var(--brand-ink);
  background: var(--surface);
}

.import-drop__text {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
}

.import-drop__title {
  overflow: hidden;
  font-size: var(--fs-13);
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.import-drop__hint {
  color: var(--text-3);
  font-size: var(--fs-12);
}

.import-stats {
  grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
}

.import-stats .cfg-stat {
  padding: var(--sp-2) var(--sp-3);
}

.import-alert--ok {
  border-color: var(--brand-500);
  background: var(--brand-50);
}

.import-group {
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.import-group__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  margin-bottom: 4px;
}

.import-group__row {
  display: flex;
  gap: var(--sp-3);
  padding: 2px 0;
  color: var(--text-2);
  font-size: var(--fs-12);
}

.import-row--bad {
  background: var(--danger-soft);
}

:deep(.import-row--bad td) {
  color: var(--danger);
}
</style>
