<script setup lang="ts">
/**
 * WO-01 生产工单列表。
 *
 * 数据源 `GET /work-orders`（支持 keyword / status / priority / isDelayed / planEndAt 区间 /
 * sort）。列表行已由后端富化：`statusLabel`、`priorityLabel`、`sourceLabel`、`delayLabel`、
 * `taskTotal/taskDone/percent`，前端不再二次请求任务表。
 *
 * 交互：点行开详情抽屉（内含工序泳道与领料摘要），行内提供开工 / 完工 / 加急快捷动作，
 * 动作是否可见按工单状态判断；真正的合法性仍由后端状态机裁决（错误直接 toast）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { downloadCsv } from '@/services/reportApi'
import {
  customColumnKey,
  customFieldsOf,
  formatMetaValue,
  getEntityMeta,
} from '@/services/metaApi'
import type { EntityMeta, MetaField } from '@/services/metaApi'
import {
  formatDate,
  formatQty,
  toNumber,
  workOrderApi,
} from '@/services/workOrderApi'
import type { WorkOrderRow } from '@/services/workOrderApi'
import type { TableColumn } from '@/types/ui'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import WoDrawer from '../components/WoDrawer.vue'
import WoKpi from '../components/WoKpi.vue'
import WoProgress from '../components/WoProgress.vue'
import {
  WO_ACTIVE_STATUSES,
  WO_STATUS_LABELS,
  WO_STATUS_OPTIONS,
  priorityLabel,
  priorityTone,
  woStatusLabel,
  woStatusTone,
} from '../format'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const router = useRouter()
const store = useAppStore()

const page = ref(1)
const pageSize = ref(20)
const acting = ref(0)

const filters = reactive({
  keyword: '',
  status: '',
  priority: '',
  delayed: false,
  planEndFrom: '',
  planEndTo: '',
})

/** 自定义字段筛选值：键名直接是后端约定的参数名（`cf.<key>` / `cf.<key>.Min`）。 */
const cfFilters = reactive<Record<string, string>>({})

function query(): Record<string, unknown> {
  const params: Record<string, unknown> = {
    page: page.value,
    pageSize: pageSize.value,
    keyword: filters.keyword || undefined,
    status: filters.status || undefined,
    priority: filters.priority || undefined,
    isDelayed: filters.delayed ? 1 : undefined,
    planEndAtStart: filters.planEndFrom || undefined,
    planEndAtEnd: filters.planEndTo || undefined,
  }
  // 扩展字段筛选：空值不发送，后端对未声明/未启用的 key 会静默忽略
  Object.entries(cfFilters).forEach(([key, value]) => {
    const text = String(value ?? '').trim()
    if (text) params[key] = text
  })
  return params
}

const list = useAsyncData(
  () => workOrderApi.list(query()),
  { list: [] as WorkOrderRow[], total: 0, page: 1, pageSize: 20, totalPages: 0 },
)

const counts = useAsyncData(async () => {
  const [draft, running, done, open] = await Promise.all([
    workOrderApi.list({ status: 'DRAFT', pageSize: 1 }),
    workOrderApi.list({ status: 'RUNNING', pageSize: 1 }),
    workOrderApi.list({ status: 'FINISHED,RECEIVED', pageSize: 1 }),
    workOrderApi.list({ status: WO_ACTIVE_STATUSES.join(','), pageSize: 200 }),
  ])
  return {
    draft: draft.total,
    running: running.total,
    done: done.total,
    delayed: open.list.filter((row) => Boolean(row.delayLabel)).length,
  }
}, { draft: 0, running: 0, done: 0, delayed: 0 })

const rows = computed(() => list.data.value.list)
const pageQty = computed(() => rows.value.reduce((sum, row) => sum + toNumber(row.planQty), 0))
const urgentCount = computed(() => rows.value.filter((row) => row.priority === 'URGENT').length)

const columns: TableColumn[] = [
  { key: 'woNo', title: '工单号', width: 156 },
  { key: 'productName', title: '产品', minWidth: 180 },
  { key: 'planQty', title: '计划数', width: 92, align: 'right' },
  { key: 'percent', title: '工序进度', width: 168 },
  { key: 'status', title: '状态', width: 118 },
  { key: 'priority', title: '优先级', width: 88 },
  { key: 'planEndAt', title: '计划完成', width: 112 },
  { key: 'ownerName', title: '负责人', width: 96 },
]

const OPS_COLUMN: TableColumn = { key: 'ops', title: '操作', width: 210, fixed: 'right' }

/* ------------------------------------------------ 自定义字段（F-PLT-009） */
const woMeta = ref<EntityMeta | null>(null)
/** 元数据拉取失败的提示：失败不影响列表，但要让用户知道「列与筛选少了」。 */
const metaError = ref('')

/** 强制重取元数据（绕过缓存）：字段定义增删改后必须走这里才看得到变化。 */
async function refreshMeta(): Promise<void> {
  try {
    woMeta.value = await getEntityMeta('work_order', { force: true })
    metaError.value = ''
  } catch (err) {
    woMeta.value = null
    metaError.value = errorMessage(err)
  }
}

/** 可作列的自定义字段（后端 `reportable=true`）。 */
const customColumns = computed<MetaField[]>(() =>
  customFieldsOf(woMeta.value).filter((field) => field.reportable !== false),
)

/** 可作筛选的自定义字段（后端 `searchable=true`）。 */
const searchableFields = computed<MetaField[]>(() =>
  customFieldsOf(woMeta.value).filter((field) => field.searchable),
)

/** 拼后端参数名：`cf.<key>`（精确/元素匹配）或 `cf.<key>.<Op>`。 */
function cfParam(field: MetaField, op = ''): string {
  return op ? `cf.${field.key}.${op}` : `cf.${field.key}`
}

/** 按字段类型决定筛选控件形态（与 `cf_query.cf_conditions` 的算子语义对齐）。 */
function cfControl(field: MetaField): 'text' | 'date' | 'number' | 'select' | 'bool' {
  switch (String(field.type || '').toUpperCase()) {
    case 'NUMBER':
    case 'MONEY':
      return 'number'
    case 'DATE':
      return 'date'
    case 'SELECT':
    case 'MULTI':
      return 'select'
    case 'BOOL':
      return 'bool'
    default:
      return 'text'
  }
}

/** 系统列 + 自定义列（键加 `cf_` 前缀，避免与 `priority` 等系统字段撞名）+ 操作列。 */
const tableColumns = computed<TableColumn[]>(() => {
  const extra: TableColumn[] = customColumns.value.map((field) => ({
    key: customColumnKey(field.key),
    title: field.label,
    width: 128,
  }))
  return [...columns, ...extra, OPS_COLUMN]
})

function customText(row: Record<string, unknown>, field: MetaField): string {
  const bag = (row.customFields ?? {}) as Record<string, unknown>
  return formatMetaValue(field, bag[field.key])
}

function reloadAll(): void {
  void refreshMeta()
  void list.reload()
  void counts.reload()
}

function search(): void {
  page.value = 1
  void list.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.priority = ''
  filters.delayed = false
  filters.planEndFrom = ''
  filters.planEndTo = ''
  Object.keys(cfFilters).forEach((key) => { delete cfFilters[key] })
  search()
}

watch(pageSize, () => search())

async function reloadQuiet(): Promise<void> {
  await list.reload()
}

/* ------------------------------------------------------------------ 动作 */
async function act(row: WorkOrderRow, run: () => Promise<unknown>, message: string): Promise<void> {
  acting.value = row.id
  try {
    await run()
    store.notify(`${row.woNo} ${message}`, 'success')
    await list.reload()
    void counts.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = 0
  }
}

const isDraft = (row: WorkOrderRow): boolean => row.status === 'DRAFT'
const isRunning = (row: WorkOrderRow): boolean => row.status === 'RUNNING'

/* ------------------------------------------------------------------ 详情 */
const drawerOpen = ref(false)
const currentId = ref(0)

function openDetail(row: unknown): void {
  const id = toNumber((row as { id?: unknown }).id)
  if (!id) return
  currentId.value = id
  drawerOpen.value = true
}

/* ------------------------------------------------------------------ 导出 */
function exportCsv(): void {
  const extraHeaders = customColumns.value.map((field) => field.label)
  const extraKeys = customColumns.value.map((field) => customColumnKey(field.key))
  // 自定义字段值挂在 `customFields` 上，先拍平成 `cf_<key>` 再交给 downloadCsv。
  const flat = rows.value.map((row) => {
    const out: Record<string, unknown> = { ...(row as unknown as Record<string, unknown>) }
    customColumns.value.forEach((field) => { out[customColumnKey(field.key)] = customText(row as unknown as Record<string, unknown>, field) })
    return out
  })
  downloadCsv(
    `生产工单-${new Date().toISOString().slice(0, 10)}`,
    ['工单号', '产品编码', '产品名称', '计划数量', '单位', '状态', '优先级', '来源',
      '计划开始', '计划完成', '负责人', '工序完成', '工序总数', '逾期', ...extraHeaders],
    ['woNo', 'productCode', 'productName', 'planQty', 'unitName', 'statusLabel',
      'priorityLabel', 'sourceLabel', 'planStartAt', 'planEndAt', 'ownerName',
      'taskDone', 'taskTotal', 'delayLabel', ...extraKeys],
    flat,
  )
}

onMounted(reloadAll)
</script>

<template>
  <CfgLayout
    page-id="WO-01"
    :loading="list.loading.value && !rows.length"
    :error="list.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <WoKpi label="草稿" :value="counts.data.value.draft" />
      <WoKpi label="执行中" :value="counts.data.value.running" tone="brand" />
      <WoKpi label="已结束" :value="counts.data.value.done" tone="done" />
      <WoKpi label="在制逾期" :value="counts.data.value.delayed" tone="danger" />
      <WoKpi label="本页计划数量" :value="formatQty(pageQty)" tone="default" />
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="ghost" icon="file" @click="exportCsv">导出 CSV</CfgButton>
      <CfgButton variant="soft" icon="grid" @click="router.push('/wo/WO-05')">任务列表</CfgButton>
      <CfgButton variant="soft" icon="box" @click="router.push('/wo/WO-10')">领料退料</CfgButton>
      <CfgButton variant="primary" icon="plus" data-testid="wo-create"
        @click="router.push('/wo/WO-02')">新建工单</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="工单号 / 产品 / 客户">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                data-testid="wo-keyword"
                @keyup.enter="search"
              />
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="search">
                <option value="">全部状态</option>
                <option v-for="code in WO_STATUS_OPTIONS" :key="code" :value="code">
                  {{ WO_STATUS_LABELS[code] }}
                </option>
              </select>
            </CfgField>
            <CfgField label="优先级">
              <select v-model="filters.priority" class="cfg-select" @change="search">
                <option value="">全部优先级</option>
                <option v-for="(label, code) in { URGENT: '加急', HIGH: '高', NORMAL: '普通', LOW: '低' }" :key="code" :value="code">
                  {{ label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="计划完成">
              <div class="cfg-stack">
                <input v-model="filters.planEndFrom" class="cfg-input" type="date" @change="search" />
                <input v-model="filters.planEndTo" class="cfg-input" type="date" @change="search" />
              </div>
            </CfgField>

            <!-- 扩展字段筛选：只有 `searchable=true` 的字段才会出现，控件类型跟随字段类型 -->
            <template v-if="searchableFields.length">
              <div
                class="cfg-muted"
                style="margin-top: var(--sp-1); padding-top: var(--sp-2); border-top: 1px dashed var(--line); font-weight: 700"
              >
                扩展字段
              </div>
              <CfgField v-for="field in searchableFields" :key="field.key" :label="field.label">
                <div v-if="cfControl(field) === 'number'" class="cfg-stack">
                  <input
                    v-model="cfFilters[cfParam(field, 'Min')]"
                    class="cfg-input"
                    type="number"
                    placeholder="最小值"
                    @keyup.enter="search"
                  />
                  <input
                    v-model="cfFilters[cfParam(field, 'Max')]"
                    class="cfg-input"
                    type="number"
                    placeholder="最大值"
                    @keyup.enter="search"
                  />
                </div>
                <select
                  v-else-if="cfControl(field) === 'bool'"
                  v-model="cfFilters[cfParam(field)]"
                  class="cfg-select"
                  @change="search"
                >
                  <option value="">不限</option>
                  <option value="true">是</option>
                  <option value="false">否</option>
                </select>
                <select
                  v-else-if="cfControl(field) === 'select'"
                  v-model="cfFilters[cfParam(field)]"
                  class="cfg-select"
                  @change="search"
                >
                  <option value="">不限</option>
                  <option v-for="option in field.options ?? []" :key="String(option.value)" :value="String(option.value)">
                    {{ option.label ?? option.value }}
                  </option>
                </select>
                <input
                  v-else-if="cfControl(field) === 'date'"
                  v-model="cfFilters[cfParam(field, 'Like')]"
                  class="cfg-input"
                  type="date"
                  @change="search"
                />
                <input
                  v-else
                  v-model="cfFilters[cfParam(field, 'Like')]"
                  class="cfg-input"
                  type="search"
                  placeholder="模糊匹配，回车查询"
                  @keyup.enter="search"
                />
              </CfgField>
            </template>

            <label class="cfg-inline">
              <input v-model="filters.delayed" type="checkbox" @change="search" />
              <span>只看逾期</span>
            </label>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" @click="search">查询</CfgButton>
              <CfgButton variant="ghost" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">本页概况</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="wo-kv">
              <span class="wo-kv__label">工单数</span><span class="wo-kv__value num">{{ rows.length }}</span>
            </div>
            <div class="wo-kv">
              <span class="wo-kv__label">计划数量</span><span class="wo-kv__value num">{{ formatQty(pageQty) }}</span>
            </div>
            <div class="wo-kv">
              <span class="wo-kv__label">加急工单</span><span class="wo-kv__value num">{{ urgentCount }}</span>
            </div>
            <div class="wo-kv">
              <span class="wo-kv__label">全部结果</span><span class="wo-kv__value num">{{ list.data.value.total }}</span>
            </div>
          </div>
          <p class="wo-toolbar-note" style="margin-top: var(--sp-3)">
            逾期按计划完成时间与当前时间实时计算，已完工/已取消不计逾期。
          </p>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        生产工单
        <span class="cfg-muted">共 {{ list.data.value.total }} 张</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <div v-if="metaError" class="cfg-alert" style="margin: 0 0 var(--sp-3)">
          <span class="cfg-alert__text">
            扩展字段加载失败（{{ metaError }}），自定义列与扩展筛选暂不可用，不影响工单列表本身。
          </span>
          <button class="cfg-alert__close" type="button" title="重试" @click="refreshMeta">↻</button>
        </div>
        <AppTable
          :rows="rows as unknown as Record<string, unknown>[]"
          :columns="tableColumns"
          row-key="id"
          :loading="list.loading.value"
          :show-index="false"
          testid="wo-01-table"
          empty="没有符合条件的工单"
          @row-click="openDetail"
        >
          <template #cell-woNo="{ row }">
            <button class="cfg-link cfg-mono" type="button" @click.stop="openDetail(row)">
              {{ row.woNo }}
            </button>
            <div class="cfg-muted">{{ row.sourceLabel ?? row.source ?? '—' }}</div>
          </template>
          <template #cell-productName="{ row }">
            <div>{{ row.productName ?? '—' }}</div>
            <div class="cfg-muted">{{ row.productCode ?? '—' }} · {{ row.unitName ?? '' }}</div>
          </template>
          <template #cell-planQty="{ row }">
            <span class="num">{{ formatQty(row.planQty) }}</span>
            <div class="cfg-muted">产出 {{ formatQty(row.goodQtyTotal) }}</div>
          </template>
          <template #cell-percent="{ row }">
            <WoProgress
              :percent="toNumber(row.percent)"
              :done="row.status === 'FINISHED'"
              :warn="Boolean(row.delayLabel)"
            />
            <div class="cfg-muted">{{ row.taskDone ?? 0 }} / {{ row.taskTotal ?? 0 }} 工序</div>
          </template>
          <template #cell-status="{ row }">
            <AppTag :tone="woStatusTone(row.status)" size="sm">{{ row.statusLabel || woStatusLabel(row.status) }}</AppTag>
            <div v-if="row.delayLabel" class="wo-shortage" style="font-size: var(--fs-12)">{{ row.delayLabel }}</div>
          </template>
          <template #cell-priority="{ row }">
            <AppTag :tone="priorityTone(row.priority)" size="sm" :dot="row.priority === 'URGENT'">
              {{ row.priorityLabel || priorityLabel(row.priority) }}
            </AppTag>
          </template>
          <template #cell-planEndAt="{ value }">
            <span class="cfg-mono">{{ formatDate(value) }}</span>
          </template>
          <template #cell-ownerName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '未指派' }}</span>
          </template>
          <template
            v-for="field in customColumns"
            :key="field.key"
            #[`cell-${customColumnKey(field.key)}`]="{ row }"
          >
            <span :class="customText(row, field) ? '' : 'cfg-muted'">
              {{ customText(row, field) || '—' }}
            </span>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <button class="cfg-link" type="button" @click.stop="openDetail(row)">详情</button>
              <button
                v-if="isDraft(row as unknown as WorkOrderRow)"
                class="cfg-link"
                type="button"
                @click.stop="router.push(`/wo/WO-03?id=${row.id}`)"
              >
                编辑
              </button>
              <button
                v-if="isDraft(row as unknown as WorkOrderRow)"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click.stop="act(row as unknown as WorkOrderRow, () => workOrderApi.start(Number(row.id)), '已开工')"
              >
                开工
              </button>
              <button
                v-if="isRunning(row as unknown as WorkOrderRow)"
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click.stop="act(row as unknown as WorkOrderRow, () => workOrderApi.finish(Number(row.id)), '已完工')"
              >
                完工
              </button>
              <button
                class="cfg-link"
                type="button"
                :disabled="acting === Number(row.id)"
                @click.stop="act(row as unknown as WorkOrderRow, () => workOrderApi.setUrgent(Number(row.id), row.priority !== 'URGENT'), row.priority === 'URGENT' ? '已取消加急' : '已加急')"
              >
                {{ row.priority === 'URGENT' ? '取消加急' : '加急' }}
              </button>
            </div>
          </template>
        </AppTable>
        <AppPagination
          v-model:page="page"
          v-model:page-size="pageSize"
          :total="list.data.value.total"
          @change="reloadQuiet"
        />
      </div>
    </div>
  </CfgLayout>

  <WoDrawer
    :open="drawerOpen"
    :wo-id="currentId"
    :title="`工单详情 · ${currentId}`"
    @close="drawerOpen = false"
    @changed="reloadAll"
  />
</template>
