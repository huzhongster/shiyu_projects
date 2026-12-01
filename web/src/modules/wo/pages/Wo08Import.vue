<script setup lang="ts">
/**
 * WO-08 工单导入与导出。
 *
 * 导入走「预检 → 执行」两段式：预检只做本地解析与主数据解析（产品编码/客户编码
 * 换成 id），一行不过不拦整批；执行对通过的行逐条调用 `POST /work-orders`，
 * 每建一张单后端按工艺路线自动生成工序任务，因此这里不做任何任务相关写入。
 *
 * 导出按当前筛选分页拉取（单次最多 200 行，累计上限 5000 行），字段可勾选，
 * 复用 `downloadCsv` 保证带 BOM、Excel 直接打开不乱码。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { customerApi } from '@/services/masterDataApi'
import { masterApi } from '@/services/masterApi'
import { downloadCsv } from '@/services/reportApi'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import { formatDate, formatQty, toNumber, workOrderApi } from '@/services/workOrderApi'
import type { WorkOrderRow } from '@/services/workOrderApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import WoKpi from '../components/WoKpi.vue'
import { WO_STATUS_LABELS, WO_STATUS_OPTIONS } from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const router = useRouter()
const store = useAppStore()

const tab = ref<'import' | 'export'>('import')

/* ================================================================== 导入 */
/** 模板列（顺序即 CSV 列顺序） */
const IMPORT_COLUMNS = [
  { key: 'productCode', label: '产品编码', required: true, hint: '必须是已存在的产品编码' },
  { key: 'planQty', label: '计划数量', required: true, hint: '大于 0 的数字' },
  { key: 'priority', label: '优先级', required: false, hint: '加急/高/普通/低 或 URGENT/HIGH/NORMAL/LOW，默认普通' },
  { key: 'customerCode', label: '客户编码', required: false, hint: '可留空；填写则必须是已有客户' },
  { key: 'planStartAt', label: '计划开始', required: false, hint: 'YYYY-MM-DD' },
  { key: 'planEndAt', label: '计划完成', required: false, hint: 'YYYY-MM-DD' },
  { key: 'remark', label: '备注', required: false, hint: '最长 255 字' },
]

const PRIORITY_ALIASES: Record<string, string> = {
  加急: 'URGENT',
  高: 'HIGH',
  普通: 'NORMAL',
  低: 'LOW',
  URGENT: 'URGENT',
  HIGH: 'HIGH',
  NORMAL: 'NORMAL',
  LOW: 'LOW',
}

interface ImportLine {
  line: number
  productCode: string
  planQty: string
  priority: string
  customerCode: string
  planStartAt: string
  planEndAt: string
  remark: string
  ok: boolean
  messages: string[]
  productId?: number
  customerId?: number
  createdWoNo?: string
}

const csvText = ref('')
const lines = ref<ImportLine[]>([])
const checking = ref(false)
const importing = ref(false)
const progress = ref({ done: 0, total: 0 })
const fileName = ref('')

/** 极简 CSV 解析：支持双引号包裹与 `""` 转义，行分隔兼容 \n 与 \r\n */
function parseCsv(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]
    if (quoted) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"'
          i += 1
        } else {
          quoted = false
        }
      } else {
        cell += ch
      }
      continue
    }
    if (ch === '"') {
      quoted = true
    } else if (ch === ',') {
      row.push(cell)
      cell = ''
    } else if (ch === '\n') {
      row.push(cell)
      rows.push(row)
      row = []
      cell = ''
    } else if (ch !== '\r') {
      cell += ch
    }
  }
  if (cell.length || row.length) {
    row.push(cell)
    rows.push(row)
  }
  return rows.filter((item) => item.some((value) => value.trim() !== ''))
}

const HEADER_ALIASES: Record<string, string> = {
  产品编码: 'productCode',
  产品编号: 'productCode',
  计划数量: 'planQty',
  数量: 'planQty',
  优先级: 'priority',
  客户编码: 'customerCode',
  客户编号: 'customerCode',
  计划开始: 'planStartAt',
  计划完成: 'planEndAt',
  计划结束: 'planEndAt',
  备注: 'remark',
}

function normalizeDate(text: string): string {
  const value = text.trim().replace(/\//g, '-')
  if (!value) return ''
  const matched = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(value)
  if (!matched) return ''
  const y = matched[1] ?? ''
  const m = (matched[2] ?? '').padStart(2, '0')
  const d = (matched[3] ?? '').padStart(2, '0')
  return `${y}-${m}-${d}`
}

function downloadTemplate(): void {
  downloadCsv(
    '工单导入模板',
    IMPORT_COLUMNS.map((col) => col.label),
    IMPORT_COLUMNS.map((col) => col.key),
    [
      {
        productCode: 'P-DEMO-001',
        planQty: '100',
        priority: '普通',
        customerCode: '',
        planStartAt: new Date().toISOString().slice(0, 10),
        planEndAt: '',
        remark: '示例行，导入前请删除',
      },
    ],
  )
}

function onPickFile(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  fileName.value = file.name
  const reader = new FileReader()
  reader.onload = () => {
    csvText.value = String(reader.result ?? '').replace(/^\ufeff/, '')
    lines.value = []
  }
  reader.readAsText(file, 'utf-8')
  input.value = ''
}

/** 预检：解析 → 逐行结构校验 → 批量解析产品/客户编码（一次只看唯一编码，避免 N 次请求） */
async function precheck(): Promise<void> {
  const grid = parseCsv(csvText.value)
  if (grid.length < 2) {
    store.notify('至少需要一行表头与一行数据', 'warning')
    return
  }
  checking.value = true
  try {
    const header = (grid[0] ?? []).map((cell) => HEADER_ALIASES[cell.trim()] ?? cell.trim())
    const missing = IMPORT_COLUMNS
      .filter((col) => col.required && !header.includes(col.key))
      .map((col) => col.label)
    if (missing.length) {
      store.notify(`表头缺少必填列：${missing.join('、')}`, 'error')
      return
    }

    const parsed: ImportLine[] = grid.slice(1).map((cells, index) => {
      const pick = (key: string): string => {
        const pos = header.indexOf(key)
        return pos >= 0 ? (cells[pos] ?? '').trim() : ''
      }
      const line: ImportLine = {
        line: index + 2,
        productCode: pick('productCode'),
        planQty: pick('planQty'),
        priority: pick('priority'),
        customerCode: pick('customerCode'),
        planStartAt: pick('planStartAt'),
        planEndAt: pick('planEndAt'),
        remark: pick('remark'),
        ok: true,
        messages: [],
      }
      if (!line.productCode) {
        line.ok = false
        line.messages.push('产品编码必填')
      }
      const qty = toNumber(line.planQty)
      if (!qty || qty <= 0) {
        line.ok = false
        line.messages.push('计划数量必须是大于 0 的数字')
      }
      if (line.priority) {
        const priority = PRIORITY_ALIASES[line.priority] ?? PRIORITY_ALIASES[line.priority.toUpperCase()]
        if (!priority) {
          line.ok = false
          line.messages.push(`优先级「${line.priority}」无法识别`)
        } else {
          line.priority = priority
        }
      } else {
        line.priority = 'NORMAL'
      }
      for (const key of ['planStartAt', 'planEndAt'] as const) {
        if (line[key]) {
          const normalized = normalizeDate(line[key])
          if (!normalized) {
            line.ok = false
            line.messages.push(`${key === 'planStartAt' ? '计划开始' : '计划完成'}日期格式应为 YYYY-MM-DD`)
          } else {
            line[key] = normalized
          }
        }
      }
      if (line.planStartAt && line.planEndAt && line.planEndAt < line.planStartAt) {
        line.ok = false
        line.messages.push('计划完成不能早于计划开始')
      }
      if (line.remark.length > 255) {
        line.ok = false
        line.messages.push('备注超过 255 字')
      }
      return line
    })

    // 产品编码 → id（唯一编码批量解析，命中即缓存）
    const productCodes = [...new Set(parsed.map((item) => item.productCode).filter(Boolean))]
    const productMap = new Map<string, number>()
    for (const code of productCodes) {
      try {
        const page = await masterApi.products({ keyword: code, pageSize: 20 })
        const hit = page.list.find((row) => String(row.code ?? '').toUpperCase() === code.toUpperCase())
        if (hit) productMap.set(code.toUpperCase(), hit.id)
      } catch (err) {
        store.notify(errorMessage(err), 'error')
      }
    }

    // 客户编码 → id（仓库里客户量大，仍逐个精确检索；留空则跳过）
    const customerCodes = [...new Set(parsed.map((item) => item.customerCode).filter(Boolean))]
    const customerMap = new Map<string, number>()
    for (const code of customerCodes) {
      try {
        const page = await customerApi.list({ keyword: code, pageSize: 20 })
        const hit = page.list.find((row) => String(row.code ?? '').toUpperCase() === code.toUpperCase())
        if (hit) customerMap.set(code.toUpperCase(), hit.id)
      } catch (err) {
        store.notify(errorMessage(err), 'error')
      }
    }

    for (const item of parsed) {
      if (item.productCode) {
        const id = productMap.get(item.productCode.toUpperCase())
        if (id) {
          item.productId = id
        } else {
          item.ok = false
          item.messages.push(`产品编码「${item.productCode}」不存在`)
        }
      }
      if (item.customerCode) {
        const id = customerMap.get(item.customerCode.toUpperCase())
        if (id) {
          item.customerId = id
        } else {
          item.ok = false
          item.messages.push(`客户编码「${item.customerCode}」不存在`)
        }
      }
    }

    lines.value = parsed
    const okCount = parsed.filter((item) => item.ok).length
    store.notify(`预检完成：通过 ${okCount} 行，失败 ${parsed.length - okCount} 行`,
      okCount ? 'success' : 'warning')
  } finally {
    checking.value = false
  }
}

const okLines = computed(() => lines.value.filter((item) => item.ok))
const failLines = computed(() => lines.value.filter((item) => !item.ok))
const createdLines = computed(() => lines.value.filter((item) => item.createdWoNo))

async function execute(): Promise<void> {
  const targets = okLines.value.filter((item) => !item.createdWoNo)
  if (!targets.length) {
    store.notify('没有可执行的通过行', 'warning')
    return
  }
  importing.value = true
  progress.value = { done: 0, total: targets.length }
  try {
    for (const item of targets) {
      try {
        const created = await workOrderApi.create({
          productId: item.productId,
          planQty: toNumber(item.planQty),
          priority: item.priority || 'NORMAL',
          customerId: item.customerId || undefined,
          planStartAt: item.planStartAt || undefined,
          planEndAt: item.planEndAt || undefined,
          remark: item.remark || undefined,
        })
        item.createdWoNo = created.woNo
      } catch (err) {
        item.ok = false
        item.messages.push(errorMessage(err))
      }
      progress.value.done += 1
    }
    const createdCount = createdLines.value.length
    const failed = targets.length - createdCount
    store.notify(
      failed ? `导入完成：成功 ${createdCount} 张，失败 ${failed} 张` : `导入完成：成功建单 ${createdCount} 张`,
      failed ? 'warning' : 'success',
    )
  } finally {
    importing.value = false
  }
}

function resetImport(): void {
  csvText.value = ''
  lines.value = []
  fileName.value = ''
  progress.value = { done: 0, total: 0 }
}

/* ================================================================== 导出 */
const EXPORT_FIELDS = [
  { key: 'woNo', label: '工单号' },
  { key: 'productCode', label: '产品编码' },
  { key: 'productName', label: '产品名称' },
  { key: 'planQty', label: '计划数量' },
  { key: 'unitName', label: '单位' },
  { key: 'status', label: '状态' },
  { key: 'priorityLabel', label: '优先级' },
  { key: 'customerName', label: '客户' },
  { key: 'planStartAt', label: '计划开始' },
  { key: 'planEndAt', label: '计划完成' },
  { key: 'ownerName', label: '负责人' },
  { key: 'progress', label: '工序进度' },
  { key: 'delayLabel', label: '逾期' },
]

const EXPORT_LIMIT = 5000

const exportFilters = reactive({
  keyword: '',
  status: '',
  planEndFrom: '',
  planEndTo: '',
})
const exportFields = ref<string[]>(['woNo', 'productCode', 'productName', 'planQty', 'unitName',
  'status', 'priorityLabel', 'planStartAt', 'planEndAt'])
const exporting = ref(false)
const exportedAt = ref('')

const preview = useAsyncData(
  () => workOrderApi.list({
    page: 1,
    pageSize: 10,
    keyword: exportFilters.keyword || undefined,
    status: exportFilters.status || undefined,
    planEndAtStart: exportFilters.planEndFrom || undefined,
    planEndAtEnd: exportFilters.planEndTo || undefined,
  }),
  { list: [] as WorkOrderRow[], total: 0, page: 1, pageSize: 10, totalPages: 0 },
)

function statusText(row: Record<string, unknown>): string {
  const code = String(row.status ?? '')
  return String(row.statusLabel ?? WO_STATUS_LABELS[code] ?? code)
}

async function runExport(): Promise<void> {
  if (!exportFields.value.length) {
    store.notify('请至少勾选一个导出字段', 'warning')
    return
  }
  exporting.value = true
  try {
    const all: WorkOrderRow[] = []
    let page = 1
    for (;;) {
      const data = await workOrderApi.list({
        page,
        pageSize: 200,
        keyword: exportFilters.keyword || undefined,
        status: exportFilters.status || undefined,
        planEndAtStart: exportFilters.planEndFrom || undefined,
        planEndAtEnd: exportFilters.planEndTo || undefined,
      })
      all.push(...data.list)
      if (!data.list.length || page >= (data.totalPages || 1) || all.length >= EXPORT_LIMIT) break
      page += 1
    }
    const rows = all.slice(0, EXPORT_LIMIT)
    if (!rows.length) {
      store.notify('没有匹配的工单可导出', 'warning')
      return
    }
    const flat = rows.map((row) => {
      const source = row as unknown as Record<string, unknown>
      return {
        ...source,
        status: statusText(source),
        progress: `${toNumber(row.taskDone ?? 0)}/${toNumber(row.taskTotal ?? 0)}`,
        planQty: formatQty(row.planQty),
        planStartAt: row.planStartAt ? formatDate(row.planStartAt) : '',
        planEndAt: row.planEndAt ? formatDate(row.planEndAt) : '',
      } as Record<string, unknown>
    })
    const picked = EXPORT_FIELDS.filter((field) => exportFields.value.includes(field.key))
    downloadCsv(
      `生产工单-${new Date().toISOString().slice(0, 10)}`,
      picked.map((field) => field.label),
      picked.map((field) => field.key),
      flat,
    )
    exportedAt.value = new Date().toLocaleString()
    store.notify(
      `已导出 ${rows.length} 张工单${all.length > EXPORT_LIMIT ? `（单次上限 ${EXPORT_LIMIT} 行）` : ''}`,
      'success',
    )
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    exporting.value = false
  }
}

function searchPreview(): void {
  void preview.reload()
}

// 导出预览需要主动拉一次，否则「可导出工单」会一直显示 0（useAsyncData 不自动加载）
onMounted(() => {
  searchPreview()
})
</script>

<template>
  <CfgLayout page-id="WO-08">
    <template #head>
      <WoKpi label="待导入行" :value="okLines.length" tone="brand" />
      <WoKpi label="预检失败" :value="failLines.length" tone="danger" />
      <WoKpi label="已建单" :value="createdLines.length" tone="done" />
      <WoKpi label="可导出工单" :value="preview.data.value.total" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="file" @click="downloadTemplate">下载导入模板</CfgButton>
      <CfgButton variant="soft" icon="plus" @click="router.push('/wo/WO-01')">工单列表</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">模板列说明</div>
        <div class="cfg-panel__body">
          <div class="wo-col-list">
            <div v-for="col in IMPORT_COLUMNS" :key="col.key" class="wo-col-item">
              <div class="wo-col-item__head">
                <b>{{ col.label }}</b>
                <AppTag :tone="col.required ? 'warning' : 'neutral'">
                  {{ col.required ? '必填' : '可选' }}
                </AppTag>
              </div>
              <div class="wo-col-item__hint">{{ col.hint }}</div>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="wo-switch">
      <button
        type="button"
        class="wo-switch__item"
        :class="{ 'is-active': tab === 'import' }"
        @click="tab = 'import'"
      >
        批量导入
      </button>
      <button
        type="button"
        class="wo-switch__item"
        :class="{ 'is-active': tab === 'export' }"
        @click="tab = 'export'"
      >
        批量导出
      </button>
    </div>

    <!-- ------------------------------------------------------------ 导入 -->
    <div v-if="tab === 'import'" class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          粘贴或上传 CSV
          <span class="wo-muted">（UTF-8，第一行为表头，可先下载模板）</span>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="cfg-inline">
              <label class="wo-file">
                <input type="file" accept=".csv,text/csv" @change="onPickFile" />
                <span>{{ fileName || '选择 CSV 文件' }}</span>
              </label>
              <CfgButton variant="soft" icon="refresh" @click="resetImport">清空</CfgButton>
              <CfgButton
                variant="primary"
                icon="filter"
                :loading="checking"
                :disabled="!csvText.trim()"
                @click="precheck"
              >
                预检
              </CfgButton>
            </div>
            <textarea
              v-model="csvText"
              class="cfg-input wo-paste"
              rows="8"
              placeholder="产品编码,计划数量,优先级,客户编码,计划开始,计划完成,备注"
            />
            <div class="wo-muted">
              预检只读不写；执行时逐行调用建单接口，每建一张单会按工艺路线自动生成工序任务。
            </div>
          </div>
        </div>
      </div>

      <div v-if="lines.length" class="cfg-panel">
        <div class="cfg-panel__head">
          预检结果
          <span class="wo-muted">
            · 共 {{ lines.length }} 行，通过 {{ okLines.length }}，失败 {{ failLines.length }}
          </span>
          <div class="wo-panel-actions">
            <CfgButton
              variant="primary"
              icon="check"
              :loading="importing"
              :disabled="!okLines.length"
              @click="execute"
            >
              开始导入{{ okLines.filter((item) => !item.createdWoNo).length
                ? `（${okLines.filter((item) => !item.createdWoNo).length}）` : '' }}
            </CfgButton>
          </div>
        </div>
        <div class="cfg-panel__body">
          <div v-if="importing || progress.total" class="wo-progress-line">
            <div class="wo-progress-line__bar">
              <div
                class="wo-progress-line__fill"
                :style="{ width: `${progress.total ? Math.round((progress.done / progress.total) * 100) : 0}%` }"
              />
            </div>
            <span>{{ progress.done }} / {{ progress.total }}</span>
          </div>

          <table class="wo-import-table">
            <thead>
              <tr>
                <th style="width: 62px">行号</th>
                <th>产品编码</th>
                <th style="width: 96px">计划数量</th>
                <th style="width: 88px">优先级</th>
                <th>客户编码</th>
                <th style="width: 108px">计划开始</th>
                <th style="width: 108px">计划完成</th>
                <th>结果</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in lines" :key="item.line">
                <td>{{ item.line }}</td>
                <td>{{ item.productCode || '—' }}</td>
                <td>{{ item.planQty || '—' }}</td>
                <td>{{ item.priority || '—' }}</td>
                <td>{{ item.customerCode || '—' }}</td>
                <td>{{ item.planStartAt || '—' }}</td>
                <td>{{ item.planEndAt || '—' }}</td>
                <td>
                  <span v-if="item.createdWoNo" class="wo-ok">已建单 {{ item.createdWoNo }}</span>
                  <span v-else-if="item.ok" class="wo-ok">通过</span>
                  <span v-else class="wo-shortage">{{ item.messages.join('；') }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ------------------------------------------------------------ 导出 -->
    <div v-else class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">导出范围</div>
        <div class="cfg-panel__body">
          <div class="wo-export-filters">
            <CfgField label="关键字" hint="工单号 / 产品 / 客户">
              <input
                v-model="exportFilters.keyword"
                class="cfg-input"
                type="search"
                placeholder="回车查询"
                @keyup.enter="searchPreview"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="exportFilters.status" class="cfg-select" @change="searchPreview">
                <option value="">全部状态</option>
                <option v-for="code in WO_STATUS_OPTIONS" :key="code" :value="code">
                  {{ WO_STATUS_LABELS[code] }}
                </option>
              </select>
            </CfgField>
            <CfgField label="计划完成起">
              <input v-model="exportFilters.planEndFrom" class="cfg-input" type="date" @change="searchPreview" />
            </CfgField>
            <CfgField label="计划完成止">
              <input v-model="exportFilters.planEndTo" class="cfg-input" type="date" @change="searchPreview" />
            </CfgField>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          导出字段
          <span class="wo-muted">（已选 {{ exportFields.length }} / {{ EXPORT_FIELDS.length }}）</span>
          <div class="wo-panel-actions">
            <CfgButton variant="ghost" icon="check" @click="exportFields = EXPORT_FIELDS.map((f) => f.key)">
              全选
            </CfgButton>
            <CfgButton variant="ghost" icon="reset" @click="exportFields = []">清空</CfgButton>
            <CfgButton variant="primary" icon="file" :loading="exporting" @click="runExport">
              导出 CSV
            </CfgButton>
          </div>
        </div>
        <div class="cfg-panel__body">
          <div class="wo-chip-row">
            <label
              v-for="field in EXPORT_FIELDS"
              :key="field.key"
              class="wo-chip"
              :class="{ 'is-active': exportFields.includes(field.key) }"
            >
              <input v-model="exportFields" type="checkbox" :value="field.key" />
              {{ field.label }}
            </label>
          </div>
          <div class="wo-muted">
            共 {{ preview.data.value.total }} 张工单匹配当前条件；单次最多导出 {{ EXPORT_LIMIT }} 行。
            <span v-if="exportedAt">上次导出：{{ exportedAt }}</span>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">前 10 行预览</div>
        <div class="cfg-panel__body">
          <div v-if="preview.loading.value" class="cfg-muted">加载中…</div>
          <div v-else-if="!preview.data.value.list.length" class="cfg-empty">没有匹配的工单</div>
          <table v-else class="wo-import-table">
            <thead>
              <tr>
                <th>工单号</th>
                <th>产品</th>
                <th style="width: 96px">数量</th>
                <th style="width: 96px">状态</th>
                <th style="width: 200px">计划完成</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in preview.data.value.list" :key="row.id">
                <td>{{ row.woNo }}</td>
                <td>{{ row.productName ?? row.productCode ?? '—' }}</td>
                <td>{{ formatQty(row.planQty) }} {{ row.unitName ?? '' }}</td>
                <td>{{ statusText(row as unknown as Record<string, unknown>) }}</td>
                <td>{{ row.planEndAt ? formatDate(row.planEndAt) : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </CfgLayout>
</template>

<style scoped>
.wo-switch {
  display: inline-flex;
  margin-bottom: var(--sp-3);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  overflow: hidden;
}
.wo-switch__item {
  padding: 0 var(--sp-4);
  height: var(--ctl-h);
  background: var(--surface);
  border: none;
  cursor: pointer;
  font-size: var(--fs-13);
  color: var(--text-2);
}
.wo-switch__item + .wo-switch__item { border-left: 1px solid var(--line); }
.wo-switch__item.is-active { background: var(--brand-50); color: var(--brand-ink); font-weight: 600; }

.wo-col-list { display: flex; flex-direction: column; gap: var(--sp-3); }
.wo-col-item__head { display: flex; align-items: center; gap: var(--sp-2); font-size: var(--fs-13); }
.wo-col-item__hint { font-size: var(--fs-12); color: var(--text-3); line-height: 1.5; }

.wo-file {
  position: relative;
  display: inline-flex;
  align-items: center;
  height: var(--ctl-h);
  padding: 0 var(--sp-3);
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-sm);
  background: var(--fill-2);
  color: var(--text-2);
  font-size: var(--fs-13);
  cursor: pointer;
  max-width: 320px;
  overflow: hidden;
  white-space: nowrap;
}
.wo-file input { position: absolute; inset: 0; opacity: 0; cursor: pointer; }
.wo-paste {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: var(--fs-12);
  resize: vertical;
}

.wo-panel-actions { margin-left: auto; display: flex; gap: var(--sp-2); }

.wo-import-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-12);
}
.wo-import-table th,
.wo-import-table td {
  padding: 6px 8px;
  border-bottom: 1px solid var(--line);
  text-align: left;
  vertical-align: top;
}
.wo-import-table th { background: var(--fill-2); color: var(--text-3); font-weight: 600; }

.wo-progress-line {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-bottom: var(--sp-2);
  font-size: var(--fs-12);
  color: var(--text-2);
}
.wo-progress-line__bar {
  flex: 1;
  height: 6px;
  border-radius: 999px;
  background: var(--fill-3);
  overflow: hidden;
}
.wo-progress-line__fill {
  height: 100%;
  background: linear-gradient(90deg, var(--brand-500), var(--success));
  transition: width 0.2s ease;
}

.wo-export-filters {
  display: grid;
  grid-template-columns: repeat(4, minmax(160px, 1fr));
  gap: var(--sp-3);
}
.wo-chip-row { display: flex; flex-wrap: wrap; gap: var(--sp-2); margin-bottom: var(--sp-2); }
.wo-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border: 1px solid var(--line-strong);
  border-radius: 999px;
  font-size: var(--fs-12);
  color: var(--text-2);
  cursor: pointer;
}
.wo-chip.is-active {
  border-color: var(--brand-500);
  background: var(--brand-50);
  color: var(--brand-ink);
}
.wo-chip input { display: none; }
</style>
