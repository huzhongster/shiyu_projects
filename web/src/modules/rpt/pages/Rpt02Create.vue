<script setup lang="ts">
/**
 * RPT-02 创建报工
 *
 * 流程：选任务 → 填产量 → 预览金额（与正式提交同一计价引擎）→ 提交。
 * - 只有 `RUNNING` 工单下 `READY/DISPATCHED/RUNNING` 的任务可报工（后端过滤）；
 * - 合格数不能超过剩余可报工数量，超报由后端策略裁决（BLOCK/WARN）；
 * - 工序要求先阅读 SOP 时必须勾选「已阅读 SOP」（BR-QC-030）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { useAppStore } from '@/app/store'
import AppTag from '@/components/ui/AppTag.vue'
import { http } from '@/services/http'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import { workReportsApi } from '@/services/workReportApi'
import type { ReportPreview, ReportableTask, WorkReportPayload } from '@/services/workReportApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import '@/modules/cfg/cfg.css'

const store = useAppStore()
const router = useRouter()

interface EmployeeRow {
  id: number
  name: string
  employeeNo?: string
  status?: string
}

const tasks = useAsyncData(() => workReportsApi.reportableTasks(), [] as ReportableTask[])
const employees = useAsyncData(
  () => http.get<{ list: EmployeeRow[]; total: number }>('/employees', {
    query: { page: 1, pageSize: 200, status: 'ACTIVE' },
  }),
  { list: [] as EmployeeRow[], total: 0 },
)

const selectedId = ref<number | null>(null)
const form = reactive({
  reporterId: null as number | null,
  goodQty: 0,
  defectQty: 0,
  durationMin: 0 as number | null,
  metricQty: null as number | null,
  startAt: '',
  endAt: '',
  remark: '',
  sopAcknowledged: false,
})

const preview = ref<ReportPreview | null>(null)
const previewLoading = ref(false)
const previewError = ref('')
const submitting = ref(false)

const loading = computed(() => tasks.loading.value || employees.loading.value)
const errorText = computed(() => tasks.error.value || employees.error.value)

const selectedTask = computed(
  () => tasks.data.value.find((row) => row.taskId === selectedId.value) ?? null,
)

const remainingQty = computed(() => Number(selectedTask.value?.remainingQty ?? 0))
const reportQty = computed(() => Number(form.goodQty || 0) + Number(form.defectQty || 0))
const overReport = computed(() => reportQty.value > 0 && Number(form.goodQty || 0) > remainingQty.value)

function selectTask(task: ReportableTask): void {
  selectedId.value = task.taskId
  preview.value = null
  previewError.value = ''
}

function buildPayload(): WorkReportPayload {
  return {
    taskId: selectedId.value as number,
    reporterId: form.reporterId,
    goodQty: Number(form.goodQty || 0),
    defectQty: Number(form.defectQty || 0),
    durationMin: form.durationMin === null ? null : Number(form.durationMin),
    metricQty: form.metricQty === null ? null : Number(form.metricQty),
    startAt: form.startAt || null,
    endAt: form.endAt || null,
    sopAcknowledged: form.sopAcknowledged || undefined,
    remark: form.remark || null,
  }
}

async function runPreview(): Promise<void> {
  if (!selectedId.value) {
    previewError.value = '请先选择报工的工序任务'
    return
  }
  if (reportQty.value <= 0) {
    previewError.value = '报工数量必须大于 0'
    return
  }
  previewLoading.value = true
  previewError.value = ''
  try {
    preview.value = await workReportsApi.preview(buildPayload())
  } catch (err) {
    preview.value = null
    previewError.value = errorMessage(err)
  } finally {
    previewLoading.value = false
  }
}

let timer: ReturnType<typeof setTimeout> | null = null
watch(
  () => [selectedId.value, form.goodQty, form.defectQty, form.durationMin, form.reporterId] as const,
  () => {
    if (!selectedId.value || reportQty.value <= 0) return
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      void runPreview()
    }, 300)
  },
)

async function submit(): Promise<void> {
  if (!selectedId.value) {
    store.notify('请先选择报工的工序任务', 'error')
    return
  }
  if (reportQty.value <= 0) {
    store.notify('报工数量必须大于 0', 'error')
    return
  }
  submitting.value = true
  try {
    const created = await workReportsApi.create({
      ...buildPayload(),
      clientUuid: `web-${Date.now()}-${Math.floor(Math.random() * 10000)}`,
    })
    store.notify(
      created.duplicated ? `重复提交已合并（${created.reportNo}）` : `报工已提交（${created.reportNo}）`,
      'success',
    )
    await router.push('/rpt/RPT-01')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    submitting.value = false
  }
}

async function reloadAll(): Promise<void> {
  await Promise.all([tasks.reload(), employees.reload()])
}

onMounted(() => {
  void reloadAll()
})
</script>

<template>
  <CfgLayout page-id="RPT-02" :loading="loading" :error="errorText" @retry="reloadAll">
    <template #head>
      <span class="cfg-muted">
        报工金额由计价方案实时计算，提交后按工序的审批要求进入待审批或直接计入产量。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reloadAll">刷新任务</CfgButton>
      <CfgButton variant="primary" icon="check" :loading="submitting" @click="submit">
        提交报工
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          可报工任务<span class="cfg-muted">{{ tasks.data.value.length }} 个</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-list">
            <button
              v-for="task in tasks.data.value"
              :key="task.taskId"
              type="button"
              class="cfg-list__item"
              :class="{ 'is-active': task.taskId === selectedId }"
              @click="selectTask(task)"
            >
              <span class="cfg-list__icon"><CfgIcon name="clipboard" :size="15" /></span>
              <span class="cfg-list__item-main">
                {{ task.productName || task.woNo || `任务 ${task.taskId}` }}
                <span class="cfg-list__item-sub cfg-mono">
                  {{ task.woNo }} · {{ task.processName || '工序' }}
                </span>
              </span>
              <span class="cfg-list__badge">剩 {{ task.remainingQty }}</span>
            </button>
            <div v-if="!tasks.data.value.length" class="cfg-empty">
              当前没有可报工的任务：需要工单已开工，且工序任务处于待开始/已派工/进行中。
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>{{ selectedTask ? `${selectedTask.woNo} · ${selectedTask.processName || '工序'}` : '报工明细' }}</span>
          <span v-if="selectedTask" class="cfg-muted">
            计划 {{ selectedTask.planQty }} / 已报 {{ selectedTask.reportedQty }} / 剩余 {{ selectedTask.remainingQty }}
          </span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!selectedTask" class="cfg-empty">请从左侧选择要报工的工序任务</div>
          <template v-else>
            <div class="cfg-inline" style="gap: var(--sp-4)">
              <CfgField label="报工员工" required hint="管理员代报工需指定员工">
                <select v-model.number="form.reporterId" class="cfg-select" style="width: 180px">
                  <option :value="null">请选择员工</option>
                  <option v-for="emp in employees.data.value.list" :key="emp.id" :value="emp.id">
                    {{ emp.name }}（{{ emp.employeeNo }}）
                  </option>
                </select>
              </CfgField>
              <CfgField label="合格数" required>
                <input v-model.number="form.goodQty" class="cfg-input" type="number" min="0" style="width: 140px" />
              </CfgField>
              <CfgField label="不良数">
                <input v-model.number="form.defectQty" class="cfg-input" type="number" min="0" style="width: 140px" />
              </CfgField>
              <CfgField label="工时（分钟）" hint="计时/组合模板需要">
                <input v-model.number="form.durationMin" class="cfg-input" type="number" min="0" style="width: 140px" />
              </CfgField>
            </div>

            <div class="cfg-inline" style="gap: var(--sp-4)">
              <CfgField label="开始时间" hint="留空则按提交时间计">
                <input v-model="form.startAt" class="cfg-input" type="datetime-local" style="width: 210px" />
              </CfgField>
              <CfgField label="结束时间" hint="归属日期取结束时间">
                <input v-model="form.endAt" class="cfg-input" type="datetime-local" style="width: 210px" />
              </CfgField>
              <CfgField label="计量值" hint="按重量/长度/面积计价时填写">
                <input v-model.number="form.metricQty" class="cfg-input" type="number" min="0" style="width: 140px" />
              </CfgField>
            </div>

            <div class="cfg-stack">
              <label class="cfg-check">
                <input v-model="form.sopAcknowledged" type="checkbox" />
                已阅读该工序的作业指导书（SOP）
              </label>
              <CfgField label="备注">
                <textarea v-model="form.remark" class="cfg-textarea" rows="2" placeholder="选填"></textarea>
              </CfgField>
            </div>

            <div v-if="overReport" class="cfg-alert">
              <span class="cfg-alert__icon">!</span>
              <span class="cfg-alert__text">
                合格数超过剩余可报工数量（{{ remainingQty }}），若工序未开「允许超报」将被后端拒绝。
              </span>
            </div>
          </template>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>金额预览</span>
          <CfgButton
            variant="soft"
            size="sm"
            icon="refresh"
            :loading="previewLoading"
            :disabled="!selectedTask"
            @click="runPreview"
          >
            重算
          </CfgButton>
        </div>
        <div class="cfg-panel__body">
          <div v-if="previewError" class="cfg-alert">
            <span class="cfg-alert__icon">!</span>
            <span class="cfg-alert__text">{{ previewError }}</span>
          </div>
          <div v-if="!preview" class="cfg-empty">
            选择任务并填写合格数后自动预览；预览不落库，可反复调整。
          </div>
          <div v-else class="cfg-stack">
            <div class="cfg-kv">
              <span class="cfg-kv__label">报工数量</span>
              <span class="cfg-kv__value cfg-mono">{{ preview.reportQty }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">预计工资</span>
              <span class="cfg-kv__value cfg-strong">{{ preview.wageAmount }} 元</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">剩余可报</span>
              <span class="cfg-kv__value">{{ preview.remainingQty }}</span>
            </div>
            <div v-if="preview.priceMissing" class="cfg-alert">
              <span class="cfg-alert__icon">!</span>
              <span class="cfg-alert__text">
                未匹配到计价方案，工资为 0。请在 BAS-09 配置产品/工序/员工的计件单价。
              </span>
            </div>
            <div v-else class="cfg-inline" style="gap: var(--sp-2); flex-wrap: wrap">
              <AppTag tone="done" size="sm">已匹配计价方案</AppTag>
              <AppTag v-if="preview.overReport" tone="warning" size="sm">超出剩余量</AppTag>
            </div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
