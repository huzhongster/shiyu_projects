<script setup lang="ts">
/**
 * AS-01 客诉受理：多渠道登记 + 自动分类/分级 + 查重提示。
 *
 * 后端 `POST /after-sales/complaints` 会在未指定类别/严重度时按症状关键词自动
 * 推断，并把同客户同批次的历史客诉放进 `duplicates`；页面只负责把结果如实呈现，
 * 不再本地重复一套分类规则。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppTable from '@/components/ui/AppTable.vue'
import { useAppStore } from '@/app/store'
import { customerApi } from '@/services/masterDataApi'
import { masterApi } from '@/services/masterApi'
import {
  afterSalesApi,
  optionDict,
  toNumber,
  type AsMeta,
  type ComplaintRow,
  type Option,
} from '@/services/afterSalesApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import QcStatusTag from '@/modules/qc/components/QcStatusTag.vue'
import type { Tone } from '@/services/qualityTypes'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'
import '@/modules/qc/qc.css'
import '../as.css'

const store = useAppStore()
const router = useRouter()

const meta = ref<AsMeta | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const created = ref<(ComplaintRow & { duplicates?: ComplaintRow[] }) | null>(null)
const recent = ref<ComplaintRow[]>([])
const customerOptions = ref<Array<{ id: number; label: string }>>([])
const productOptions = ref<Array<{ id: number; label: string }>>([])

const statusDict = computed(() => meta.value?.statusLabels ?? {})
const statusTones = computed(() => (meta.value?.statusTones ?? {}) as Record<string, Tone>)

const form = reactive({
  source: 'PHONE',
  customerId: '',
  customerName: '',
  contact: '',
  contactPhone: '',
  productId: '',
  batchNo: '',
  qty: '',
  unitName: '',
  category: '',
  severity: '',
  priority: 'NORMAL',
  description: '',
  expectation: '',
  reportedAt: '',
})

const sourceOptions = computed<Option[]>(() => meta.value?.sources ?? [])
const categoryOptions = computed<Option[]>(() => meta.value?.categories ?? [])
const severityOptions = computed<Option[]>(() => meta.value?.severities ?? [])
const priorityOptions = computed<Option[]>(() => meta.value?.priorities ?? [])
const severityHours = computed(() => meta.value?.responseHours ?? {})

/** 关键词提示：与后端 `_classify` 的覆盖范围保持一致，只做输入引导。 */
const QUICK_TAGS = [
  { text: '外观划伤', category: 'APPEARANCE' },
  { text: '尺寸超差', category: 'FUNCTION' },
  { text: '装配不上', category: 'FUNCTION' },
  { text: '包装破损', category: 'PACKAGING' },
  { text: '发错货', category: 'DELIVERY' },
  { text: '异响', category: 'FUNCTION' },
]

function applyTag(text: string, category: string): void {
  const prefix = form.description ? `${form.description} ` : ''
  form.description = `${prefix}${text}`
  if (!form.category) form.category = category
}

async function loadBase(): Promise<void> {
  try {
    meta.value = await afterSalesApi.meta()
  } catch (err) {
    error.value = errorMessage(err)
  }
  try {
    const [customers, products] = await Promise.all([
      customerApi.options('', 200),
      masterApi.products({ page: 1, pageSize: 100 }),
    ])
    customerOptions.value = customers.map((item) => ({ id: item.id, label: item.label }))
    productOptions.value = (products.list ?? []).map((item) => ({
      id: item.id,
      label: `${item.code ?? ''} ${item.name ?? ''}`.trim() || `#${item.id}`,
    }))
  } catch {
    /* 基础资料不可用时仍允许手工填写客户名称 */
  }
}

async function loadRecent(): Promise<void> {
  try {
    const data = await afterSalesApi.complaints({ page: 1, pageSize: 8 })
    recent.value = data.list ?? []
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

onMounted(async () => {
  await loadBase()
  await loadRecent()
})

function reset(): void {
  Object.assign(form, {
    source: 'PHONE',
    customerId: '',
    customerName: '',
    contact: '',
    contactPhone: '',
    productId: '',
    batchNo: '',
    qty: '',
    unitName: '',
    category: '',
    severity: '',
    priority: 'NORMAL',
    description: '',
    expectation: '',
    reportedAt: '',
  })
  created.value = null
}

async function submit(): Promise<void> {
  if (!form.description.trim()) {
    store.notify('请填写问题描述', 'error')
    return
  }
  if (!form.customerId && !form.customerName.trim()) {
    store.notify('请选择客户或填写客户名称', 'error')
    return
  }
  if (!form.contact.trim() && !form.contactPhone.trim()) {
    store.notify('请至少填写联系人或联系电话', 'error')
    return
  }
  busy.value = true
  try {
    const payload: Record<string, unknown> = {
      source: form.source,
      customerId: form.customerId ? Number(form.customerId) : undefined,
      customerName: form.customerName || undefined,
      contact: form.contact || null,
      contactPhone: form.contactPhone || null,
      productId: form.productId ? Number(form.productId) : undefined,
      batchNo: form.batchNo || null,
      qty: form.qty ? toNumber(form.qty) : 0,
      unitName: form.unitName || null,
      category: form.category || undefined,
      severity: form.severity || undefined,
      priority: form.priority || undefined,
      description: form.description.trim(),
      expectation: form.expectation || null,
      reportedAt: form.reportedAt || undefined,
    }
    const row = await afterSalesApi.createComplaint(payload)
    created.value = row
    const duplicates = (row as { duplicates?: ComplaintRow[] }).duplicates ?? []
    store.notify(
      duplicates.length
        ? `客诉 ${row.complaintNo} 已登记，系统发现 ${duplicates.length} 条疑似重复`
        : `客诉 ${row.complaintNo} 已登记`,
      'success',
    )
    await loadRecent()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

const recentColumns: TableColumn[] = [
  { key: 'complaintNo', title: '客诉号', width: 150 },
  { key: 'customerName', title: '客户', minWidth: 120, emptyValue: '—' },
  { key: 'severity', title: '级别', width: 90, format: (v) => optionDict(severityOptions.value)[String(v ?? '')] ?? '—' },
  { key: 'status', title: '状态', width: 100, format: (v) => statusDict.value[String(v ?? '')] ?? String(v ?? '') },
  { key: 'reportedAt', title: '登记时间', width: 168, format: (v) => String(v ?? '').replace('T', ' ').slice(0, 16) },
]

function openLedger(): void {
  void router.push('/as/AS-02')
}
</script>

<template>
  <CfgLayout page-id="AS-01" :loading="loading" :error="error" @retry="loadBase">
    <template #head>
      <div class="as-toolbar">
        <span class="cfg-strong">客诉受理</span>
        <span class="cfg-muted">渠道：{{ sourceOptions.find((item) => item.value === form.source)?.label ?? '—' }}</span>
      </div>
    </template>
    <template #head-actions>
      <div class="cfg-ops">
        <CfgButton variant="soft" @click="openLedger">客诉台账</CfgButton>
        <CfgButton variant="secondary" @click="reset">清空</CfgButton>
        <CfgButton variant="primary" :loading="busy" data-testid="as-intake-submit" @click="submit">
          登记客诉
        </CfgButton>
      </div>
    </template>

    <div class="cfg-body cfg-body--right">
      <div class="cfg-col">
        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">登记信息</span>
            <span class="cfg-muted">带 * 为必填</span>
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <CfgField label="来源渠道" required>
                <div class="as-chips">
                  <button
                    v-for="item in sourceOptions"
                    :key="item.value"
                    type="button"
                    class="as-chip"
                    :class="{ 'is-active': form.source === item.value }"
                    @click="form.source = item.value"
                  >
                    {{ item.label }}
                  </button>
                </div>
              </CfgField>

              <div class="as-form">
                <CfgField label="客户" hint="选择档案后会自动带出名称">
                  <select v-model="form.customerId" class="cfg-select" data-testid="as-intake-customer">
                    <option value="">手工填写</option>
                    <option v-for="item in customerOptions" :key="item.id" :value="String(item.id)">
                      {{ item.label }}
                    </option>
                  </select>
                </CfgField>
                <CfgField label="客户名称">
                  <input v-model="form.customerName" class="cfg-input" placeholder="无档案时手工填写" />
                </CfgField>
                <CfgField label="联系人" required>
                  <input v-model="form.contact" class="cfg-input" data-testid="as-intake-contact" />
                </CfgField>
                <CfgField label="联系电话" required>
                  <input v-model="form.contactPhone" class="cfg-input" />
                </CfgField>
                <CfgField label="产品">
                  <select v-model="form.productId" class="cfg-select">
                    <option value="">未指定</option>
                    <option v-for="item in productOptions" :key="item.id" :value="String(item.id)">
                      {{ item.label }}
                    </option>
                  </select>
                </CfgField>
                <CfgField label="批次号" hint="登记后可用一键追溯 / 同批次影响面">
                  <input v-model="form.batchNo" class="cfg-input" data-testid="as-intake-batch" />
                </CfgField>
                <CfgField label="涉及数量">
                  <input v-model="form.qty" class="cfg-input" type="number" min="0" />
                </CfgField>
                <CfgField label="单位">
                  <input v-model="form.unitName" class="cfg-input" placeholder="件 / 箱" />
                </CfgField>
                <CfgField label="类别" hint="留空按描述自动分类">
                  <select v-model="form.category" class="cfg-select">
                    <option value="">自动识别</option>
                    <option v-for="item in categoryOptions" :key="item.value" :value="item.value">
                      {{ item.label }}
                    </option>
                  </select>
                </CfgField>
                <CfgField label="严重程度" hint="决定首次响应 SLA">
                  <select v-model="form.severity" class="cfg-select" data-testid="as-intake-severity">
                    <option value="">自动识别</option>
                    <option v-for="item in severityOptions" :key="item.value" :value="item.value">
                      {{ item.label }}（{{ severityHours[item.value] ?? 8 }}h）
                    </option>
                  </select>
                </CfgField>
                <CfgField label="优先级">
                  <select v-model="form.priority" class="cfg-select">
                    <option v-for="item in priorityOptions" :key="item.value" :value="item.value">
                      {{ item.label }}
                    </option>
                  </select>
                </CfgField>
                <CfgField label="登记时间" hint="留空取当前时间">
                  <input v-model="form.reportedAt" class="cfg-input" type="datetime-local" />
                </CfgField>
              </div>

              <CfgField label="问题描述" required hint="支持快捷短语，后端按关键词自动分类分级">
                <textarea
                  v-model="form.description"
                  class="cfg-textarea"
                  rows="4"
                  data-testid="as-intake-description"
                  placeholder="例：客户反馈 3 箱外包装破损，内部产品外观划伤"
                />
              </CfgField>
              <div class="as-chips">
                <button
                  v-for="tag in QUICK_TAGS"
                  :key="tag.text"
                  type="button"
                  class="as-chip"
                  @click="applyTag(tag.text, tag.category)"
                >
                  + {{ tag.text }}
                </button>
              </div>

              <CfgField label="客户诉求">
                <input v-model="form.expectation" class="cfg-input" placeholder="退货 / 换货 / 上门处理" />
              </CfgField>
            </div>
          </div>
        </section>

        <section v-if="created" class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">受理结果</span>
            <QcStatusTag :code="created.status" :dict="statusDict" :tones="statusTones" />
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div class="as-detail-grid">
                <div class="as-detail-grid__item">
                  <div class="as-detail-grid__label">客诉号</div>
                  <div class="as-detail-grid__value">{{ created.complaintNo }}</div>
                </div>
                <div class="as-detail-grid__item">
                  <div class="as-detail-grid__label">响应截止</div>
                  <div class="as-detail-grid__value">
                    {{ String(created.slaState?.responseDueAt ?? created.responseDueAt ?? '').replace('T', ' ').slice(0, 16) || '—' }}
                  </div>
                </div>
                <div class="as-detail-grid__item">
                  <div class="as-detail-grid__label">SLA</div>
                  <div class="as-detail-grid__value">{{ created.slaState?.hours ?? severityHours[String(created.severity ?? '')] ?? 8 }} 小时</div>
                </div>
                <div class="as-detail-grid__item">
                  <div class="as-detail-grid__label">责任判定</div>
                  <div class="as-detail-grid__value">{{ created.responsibilityLabel ?? '待分析' }}</div>
                </div>
              </div>
              <div v-if="created.aiTags?.length" class="as-chips">
                <span v-for="tag in created.aiTags" :key="tag" class="as-chip is-active">{{ tag }}</span>
              </div>
              <div v-if="created.duplicates?.length" class="as-hint">
                <div class="cfg-strong">疑似重复客诉</div>
                <div v-for="item in created.duplicates" :key="item.id" class="cfg-row">
                  <span>{{ item.complaintNo }}</span>
                  <span class="cfg-muted">{{ String(item.reportedAt ?? '').replace('T', ' ').slice(0, 16) }}</span>
                </div>
                <div class="cfg-muted">可在台账中把本单合并到历史客诉，避免重复统计。</div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <div class="cfg-col">
        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">最近登记</span>
            <span class="cfg-muted">共 {{ recent.length }} 条</span>
          </header>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <AppTable
              :rows="recent"
              :columns="recentColumns"
              row-key="id"
              :show-index="false"
              empty="暂无客诉"
              testid="as-intake-recent"
            />
          </div>
        </section>
        <section class="cfg-panel">
          <header class="cfg-panel__head">
            <span class="qc-section-title">受理口径</span>
          </header>
          <div class="cfg-panel__body">
            <div class="cfg-stack">
              <div class="cfg-kv">
                <span class="cfg-kv__label">自动查重窗口</span>
                <span class="cfg-kv__value">{{ meta?.dedupeDays ?? 7 }} 天</span>
              </div>
              <div class="cfg-kv">
                <span class="cfg-kv__label">回访周期</span>
                <span class="cfg-kv__value">{{ meta?.callbackDays ?? 3 }} 天</span>
              </div>
              <div class="cfg-kv">
                <span class="cfg-kv__label">重复问题识别</span>
                <span class="cfg-kv__value">{{ meta?.repeatDays ?? 30 }} 天</span>
              </div>
              <div class="cfg-kv">
                <span class="cfg-kv__label">关闭需改进措施</span>
                <span class="cfg-kv__value">{{ meta?.closeRequiresImprovement ? '是' : '否' }}</span>
              </div>
              <div class="as-hint">
                首次响应 SLA：{{ severityOptions.map((item) => `${item.label} ${severityHours[item.value] ?? 8}h`).join(' / ') || '—' }}。
                超时未响应会在台账里标红，可一键升级或运行 SLA 扫描。
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </CfgLayout>
</template>
