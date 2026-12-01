<script setup lang="ts">
/**
 * AS-04 客诉分析与知识库：趋势、分布、万分之率与经验沉淀。
 *
 * 统计口径全部由后端 `/after-sales/stats` 与 `/after-sales/rate` 计算（含发货量
 * 分母），页面不重算比率，避免与报表口径漂移。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import {
  afterSalesApi,
  optionDict,
  statRows,
  toNumber,
  type AsMeta,
  type ComplaintRate,
  type ComplaintStats,
  type KnowledgeRow,
} from '@/services/afterSalesApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcKpi from '@/modules/qc/components/QcKpi.vue'
import type { ActionSchema } from '@/types/schema'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../as.css'

const store = useAppStore()

type Row = Record<string, unknown>

function isoDate(offsetDays: number): string {
  const date = new Date()
  date.setDate(date.getDate() + offsetDays)
  return date.toISOString().slice(0, 10)
}

const meta = ref<AsMeta | null>(null)
const stats = ref<ComplaintStats | null>(null)
const rate = ref<ComplaintRate | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const range = reactive({ from: isoDate(-89), to: isoDate(0) })

const categoryDict = computed(() => optionDict(meta.value?.categories))
const severityDict = computed(() => optionDict(meta.value?.severities))
const sourceDict = computed(() => optionDict(meta.value?.sources))
const responsibilityDict = computed(() => optionDict(meta.value?.responsibilities))
const statusDict = computed(() => meta.value?.statusLabels ?? {})

const kpis = computed(() => {
  const data = stats.value
  return [
    { label: '客诉总数', value: data?.total ?? 0, tone: 'brand' as const },
    { label: '未关闭', value: data?.open ?? 0, tone: 'warn' as const },
    { label: '响应及时率', value: `${Math.round((data?.responseRate ?? 0) * 100)}%`, tone: 'default' as const },
    { label: '平均响应(分)', value: data?.avgResponseMinutes ?? '—', tone: 'default' as const },
    { label: '平均解决(分)', value: data?.avgResolveMinutes ?? '—', tone: 'default' as const },
    { label: '质量成本', value: toNumber(data?.costTotal).toFixed(2), tone: 'danger' as const },
  ]
})

const severityRows = computed(() => statRows(stats.value?.bySeverity, severityDict.value))
const categoryRows = computed(() => statRows(stats.value?.byCategory, categoryDict.value))
const sourceRows = computed(() => statRows(stats.value?.bySource, sourceDict.value))
const responsibilityRows = computed(() => statRows(stats.value?.byResponsibility, responsibilityDict.value))
const statusRows = computed(() => statRows(stats.value?.byStatus, statusDict.value))

const dayRows = computed(() => stats.value?.byDay ?? [])
const dayMax = computed(() => Math.max(1, ...dayRows.value.map((item) => item.count)))

async function loadStats(): Promise<void> {
  loading.value = true
  try {
    const [statData, rateData] = await Promise.all([
      afterSalesApi.stats({ from: range.from, to: range.to }),
      afterSalesApi.rate({ from: range.from, to: range.to }),
    ])
    stats.value = statData
    rate.value = rateData
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

/* ---------------------------------------------------------------- 知识库 */
const knowledge = ref<KnowledgeRow[]>([])
const kbLoading = ref(false)
const kbKeyword = ref('')
const kbTotal = ref(0)
const suggestKeywords = ref<string[]>([])
const suggestRows = ref<KnowledgeRow[]>([])
const suggestOpen = ref(false)

async function loadKnowledge(): Promise<void> {
  kbLoading.value = true
  try {
    const data = await afterSalesApi.knowledgeList({
      page: 1,
      pageSize: 20,
      keyword: kbKeyword.value || undefined,
    })
    knowledge.value = data.list ?? []
    kbTotal.value = data.total ?? 0
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    kbLoading.value = false
  }
}

async function suggest(): Promise<void> {
  if (!kbKeyword.value.trim()) {
    store.notify('请输入症状描述', 'error')
    return
  }
  busy.value = true
  try {
    const data = await afterSalesApi.suggestKnowledge({ text: kbKeyword.value.trim() })
    suggestKeywords.value = data.keywords ?? []
    suggestRows.value = data.list ?? []
    suggestOpen.value = true
    await loadKnowledge()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  try {
    meta.value = await afterSalesApi.meta()
  } catch {
    /* 元数据失败不阻塞统计 */
  }
  await Promise.all([loadStats(), loadKnowledge()])
})

/* ------------------------------------------------------------ 知识库编辑 */
const kbOpen = ref(false)
const kbEditing = ref<KnowledgeRow | null>(null)
const kbForm = reactive({ title: '', category: 'OTHER', symptom: '', cause: '', solution: '', keywords: '', status: 'ACTIVE' })

function openKbCreate(): void {
  kbEditing.value = null
  Object.assign(kbForm, { title: '', category: 'OTHER', symptom: '', cause: '', solution: '', keywords: '', status: 'ACTIVE' })
  kbOpen.value = true
}

function openKbEdit(row: KnowledgeRow): void {
  kbEditing.value = row
  Object.assign(kbForm, {
    title: row.title ?? '',
    category: row.category ?? 'OTHER',
    symptom: row.symptom ?? '',
    cause: row.cause ?? '',
    solution: row.solution ?? '',
    keywords: row.keywords ?? '',
    status: row.status ?? 'ACTIVE',
  })
  kbOpen.value = true
}

async function submitKb(): Promise<void> {
  if (!kbForm.title.trim()) {
    store.notify('请填写知识标题', 'error')
    return
  }
  busy.value = true
  try {
    const body = {
      title: kbForm.title.trim(),
      category: kbForm.category,
      symptom: kbForm.symptom || null,
      cause: kbForm.cause || null,
      solution: kbForm.solution || null,
      keywords: kbForm.keywords || '',
      status: kbForm.status,
    }
    if (kbEditing.value) await afterSalesApi.updateKnowledge(kbEditing.value.id, body)
    else await afterSalesApi.createKnowledge(body)
    store.notify(kbEditing.value ? '知识条目已更新' : '知识条目已创建', 'success')
    kbOpen.value = false
    await loadKnowledge()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

async function removeKb(row: KnowledgeRow): Promise<void> {
  busy.value = true
  try {
    await afterSalesApi.deleteKnowledge(row.id)
    store.notify('知识条目已删除', 'success')
    await loadKnowledge()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const kbColumns: TableColumn[] = [
  { key: 'title', title: '标题', minWidth: 200 },
  { key: 'category', title: '类别', width: 110, format: (v) => categoryDict.value[String(v ?? '')] ?? '—' },
  { key: 'keywords', title: '关键词', minWidth: 160, emptyValue: '—' },
  { key: 'hitCount', title: '命中', width: 80, align: 'right', format: (v) => String(toNumber(v)) },
  { key: 'status', title: '状态', width: 96, format: (v) => (v === 'ACTIVE' ? '启用' : '停用') },
]

const kbActions: ActionSchema[] = [
  { id: 'edit', label: '编辑', scope: 'row', variant: 'secondary', size: 'sm' },
  { id: 'delete', label: '删除', scope: 'row', variant: 'text', size: 'sm' },
]

function onKbRowAction(action: ActionSchema, raw: Row): void {
  const row = raw as unknown as KnowledgeRow
  if (action.id === 'delete') {
    void removeKb(row)
    return
  }
  openKbEdit(row)
}

function onKbEditRow(raw: Row): void {
  openKbEdit(raw as unknown as KnowledgeRow)
}
</script>

<template>
  <CfgLayout page-id="AS-04" :loading="loading" :error="error" @retry="loadStats">
    <template #head>
      <div class="as-toolbar">
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">开始日期</span>
          <input v-model="range.from" class="cfg-input" type="date" @change="loadStats" />
        </label>
        <label class="as-toolbar__field">
          <span class="as-toolbar__label">结束日期</span>
          <input v-model="range.to" class="cfg-input" type="date" @change="loadStats" />
        </label>
        <label class="as-toolbar__field" style="min-width: 260px">
          <span class="as-toolbar__label">知识库检索（症状描述）</span>
          <input
            v-model="kbKeyword"
            class="cfg-input"
            placeholder="如：外观划伤 / 异响 / 发错货"
            data-testid="as-kb-keyword"
            @keyup.enter="suggest"
          />
        </label>
      </div>
    </template>
    <template #head-actions>
      <div class="cfg-ops">
        <CfgButton variant="secondary" :loading="loading" @click="loadStats">刷新统计</CfgButton>
        <CfgButton variant="soft" :loading="busy" @click="suggest">知识召回</CfgButton>
        <CfgButton variant="primary" @click="openKbCreate">新增知识</CfgButton>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="as-kpis">
        <QcKpi v-for="item in kpis" :key="item.label" :label="item.label" :value="item.value" :tone="item.tone" />
      </div>

      <div class="cfg-body cfg-body--two">
        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">客诉趋势（按日）</span>
            <span class="cfg-muted">{{ range.from }} ~ {{ range.to }}</span>
          </header>
          <div class="cfg-panel__body">
            <div v-if="!dayRows.length" class="cfg-muted">所选区间无客诉</div>
            <div v-else class="as-spark">
              <span
                v-for="item in dayRows"
                :key="item.date"
                class="as-spark__bar"
                :style="{ height: `${Math.max(6, Math.round((item.count / dayMax) * 100))}%` }"
                :title="`${item.date}：${item.count} 条`"
              />
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">万分之率</span>
            <span class="cfg-muted">按发货数量折算</span>
          </header>
          <div class="cfg-panel__body">
            <div class="as-detail-grid">
              <div class="as-detail-grid__item">
                <div class="as-detail-grid__label">客诉单数</div>
                <div class="as-detail-grid__value">{{ rate?.complaintCount ?? 0 }}</div>
              </div>
              <div class="as-detail-grid__item">
                <div class="as-detail-grid__label">客诉数量</div>
                <div class="as-detail-grid__value">{{ rate?.complaintQty ?? 0 }}</div>
              </div>
              <div class="as-detail-grid__item">
                <div class="as-detail-grid__label">发货数量</div>
                <div class="as-detail-grid__value">{{ rate?.shippedQty ?? 0 }}</div>
              </div>
              <div class="as-detail-grid__item">
                <div class="as-detail-grid__label">单数万分之率</div>
                <div class="as-detail-grid__value">{{ toNumber(rate?.ratePer10k).toFixed(2) }}</div>
              </div>
              <div class="as-detail-grid__item">
                <div class="as-detail-grid__label">数量万分之率</div>
                <div class="as-detail-grid__value">{{ toNumber(rate?.qtyRatePer10k).toFixed(2) }}</div>
              </div>
            </div>
            <div class="as-form" style="margin-top: 12px">
              <div>
                <div class="as-toolbar__label">客诉 TOP 客户</div>
                <div v-for="item in rate?.topCustomers ?? []" :key="item.name" class="cfg-row">
                  <span>{{ item.name }}</span>
                  <span class="cfg-muted">{{ item.count }}</span>
                </div>
                <div v-if="!(rate?.topCustomers ?? []).length" class="cfg-muted">暂无</div>
              </div>
              <div>
                <div class="as-toolbar__label">客诉 TOP 产品</div>
                <div v-for="item in rate?.topProducts ?? []" :key="item.name" class="cfg-row">
                  <span>{{ item.name }}</span>
                  <span class="cfg-muted">{{ item.count }}</span>
                </div>
                <div v-if="!(rate?.topProducts ?? []).length" class="cfg-muted">暂无</div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <div class="cfg-body cfg-body--three">
        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">按严重度</span></header>
          <div class="cfg-panel__body">
            <div class="as-chart">
              <div v-for="item in severityRows" :key="item.key" class="as-chart__row">
                <span class="as-chart__label">{{ item.label }}</span>
                <span class="as-chart__track"><span class="as-chart__fill" :style="{ width: `${item.percent}%` }" /></span>
                <span class="as-chart__value">{{ item.value }}</span>
              </div>
              <div v-if="!severityRows.length" class="cfg-muted">暂无数据</div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">按类别</span></header>
          <div class="cfg-panel__body">
            <div class="as-chart">
              <div v-for="item in categoryRows" :key="item.key" class="as-chart__row">
                <span class="as-chart__label">{{ item.label }}</span>
                <span class="as-chart__track"><span class="as-chart__fill" :style="{ width: `${item.percent}%` }" /></span>
                <span class="as-chart__value">{{ item.value }}</span>
              </div>
              <div v-if="!categoryRows.length" class="cfg-muted">暂无数据</div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">按来源</span></header>
          <div class="cfg-panel__body">
            <div class="as-chart">
              <div v-for="item in sourceRows" :key="item.key" class="as-chart__row">
                <span class="as-chart__label">{{ item.label }}</span>
                <span class="as-chart__track"><span class="as-chart__fill" :style="{ width: `${item.percent}%` }" /></span>
                <span class="as-chart__value">{{ item.value }}</span>
              </div>
              <div v-if="!sourceRows.length" class="cfg-muted">暂无数据</div>
            </div>
          </div>
        </section>
      </div>

      <div class="cfg-body cfg-body--two">
        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">按责任归属</span></header>
          <div class="cfg-panel__body">
            <div class="as-chart">
              <div v-for="item in responsibilityRows" :key="item.key" class="as-chart__row">
                <span class="as-chart__label">{{ item.label }}</span>
                <span class="as-chart__track"><span class="as-chart__fill" :style="{ width: `${item.percent}%` }" /></span>
                <span class="as-chart__value">{{ item.value }}</span>
              </div>
              <div v-if="!responsibilityRows.length" class="cfg-muted">暂无数据</div>
            </div>
          </div>
        </section>

        <section class="cfg-panel">
          <header class="cfg-panel__head"><span class="qc-section-title">按状态</span></header>
          <div class="cfg-panel__body">
            <div class="as-chart">
              <div v-for="item in statusRows" :key="item.key" class="as-chart__row">
                <span class="as-chart__label">{{ item.label }}</span>
                <span class="as-chart__track"><span class="as-chart__fill" :style="{ width: `${item.percent}%` }" /></span>
                <span class="as-chart__value">{{ item.value }}</span>
              </div>
              <div v-if="!statusRows.length" class="cfg-muted">暂无数据</div>
            </div>
          </div>
        </section>
      </div>

      <section class="cfg-panel">
        <header class="cfg-panel__head">
          <span class="qc-section-title">客诉知识库</span>
          <span class="cfg-muted">共 {{ kbTotal }} 条</span>
        </header>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="knowledge"
            :columns="kbColumns"
            row-key="id"
            :loading="kbLoading"
            empty="暂无知识条目"
            testid="as-kb-table"
            :row-actions="kbActions"
            @row-click="onKbEditRow"
            @row-action="onKbRowAction"
          />
          <div class="cfg-ops" style="padding: 8px 10px">
            <CfgButton size="sm" variant="secondary" :loading="kbLoading" @click="loadKnowledge">刷新</CfgButton>
            <span class="cfg-muted">点击行或「编辑」维护知识条目</span>
          </div>
        </div>
      </section>
    </div>

    <AppModal
      :open="suggestOpen"
      title="知识召回结果"
      :width="960"
      :show-footer="true"
      @close="suggestOpen = false"
      @confirm="suggestOpen = false"
    >
      <div class="cfg-stack">
        <div v-if="suggestKeywords.length" class="as-chips">
          <span v-for="word in suggestKeywords" :key="word" class="as-chip is-active">{{ word }}</span>
        </div>
        <div v-if="!suggestRows.length" class="cfg-muted">未命中知识条目，建议新增沉淀。</div>
        <div v-for="item in suggestRows" :key="item.id" class="as-hint">
          <div class="cfg-strong">{{ item.title }}</div>
          <div>症状：{{ item.symptom ?? '—' }}</div>
          <div>原因：{{ item.cause ?? '—' }}</div>
          <div>措施：{{ item.solution ?? '—' }}</div>
        </div>
      </div>
    </AppModal>

    <AppModal
      :open="kbOpen"
      :title="kbEditing ? `编辑知识 · ${kbEditing.title}` : '新增知识条目'"
      :width="960"
      :loading="busy"
      :show-footer="true"
      @close="kbOpen = false"
      @confirm="submitKb"
    >
      <div class="cfg-stack">
        <div class="as-form">
          <CfgField label="标题" required>
            <input v-model="kbForm.title" class="cfg-input" />
          </CfgField>
          <CfgField label="类别">
            <select v-model="kbForm.category" class="cfg-select">
              <option value="OTHER">其他</option>
              <option v-for="item in meta?.categories ?? []" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
          <CfgField label="关键词" hint="空格或逗号分隔，用于召回">
            <input v-model="kbForm.keywords" class="cfg-input" />
          </CfgField>
          <CfgField label="状态">
            <select v-model="kbForm.status" class="cfg-select">
              <option value="ACTIVE">启用</option>
              <option value="INACTIVE">停用</option>
            </select>
          </CfgField>
        </div>
        <CfgField label="症状描述">
          <textarea v-model="kbForm.symptom" class="cfg-textarea" rows="2" />
        </CfgField>
        <CfgField label="原因分析">
          <textarea v-model="kbForm.cause" class="cfg-textarea" rows="2" />
        </CfgField>
        <CfgField label="处理措施">
          <textarea v-model="kbForm.solution" class="cfg-textarea" rows="3" />
        </CfgField>
      </div>
    </AppModal>
  </CfgLayout>
</template>
