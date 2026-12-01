<script setup lang="ts">
/**
 * WO-02 新建工单 / WO-03 编辑工单（真实接口版）。
 *
 * 为什么手写而不是走 schemaFactory / RecordFormDrawer：
 * 1. 建单是教程第 07 章的主线动作，必须真的落库；
 * 2. 引擎表单走的是同步 `ResourceAdapter`（内存 mock），改成异步会波及 82 个页面；
 * 3. 建单页有业务联动（选产品带出单位、保存后按工艺路线生成工序），通用表单表达不了。
 *
 * 提交契约见 `backend/app/services/work_order_service.py::create`：
 * `productId` / `planQty` / `priority` / `planStartAt` / `planEndAt` /
 * `customerId` / `remark` / `customFields`，工序任务由后端按产品默认工艺路线生成。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useAppStore } from '@/app/store'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import { customerApi } from '@/services/masterDataApi'
import type { MasterOption } from '@/services/masterDataTypes'
import { masterApi } from '@/services/masterApi'
import type { ProductRow } from '@/services/masterTypes'
import { customFieldsOf, getEntityMeta, resolveEntity } from '@/services/metaApi'
import type { MetaField } from '@/services/metaApi'
import { formatQty, workOrderApi } from '@/services/workOrderApi'
import '@/modules/cfg/cfg.css'
import '../wo.css'

const route = useRoute()
const router = useRouter()
const store = useAppStore()

/** 路由里带 WO-03 就是编辑态（同一套表单，按钮文案与提交方法不同）。 */
const isEdit = computed(() => route.path.includes('WO-03'))
const editingId = computed(() => Number(route.query.id ?? 0))

const saving = ref(false)
const loading = ref(false)
const products = ref<ProductRow[]>([])
const customers = ref<MasterOption[]>([])
const customFields = ref<MetaField[]>([])
/** 编辑态回填的只读信息 */
const snapshot = reactive({ woNo: '', statusLabel: '', taskTotal: 0, goodQty: 0 })

const form = reactive({
  productId: 0,
  planQty: '' as string,
  planStartAt: '',
  planEndAt: '',
  priority: 'NORMAL',
  customerId: 0,
  remark: '',
})

/** 自定义字段值（键 = `field_key`），提交时整体塞进 `customFields`。 */
const customValues = reactive<Record<string, unknown>>({})

const errors = reactive<Record<string, string>>({})

const priorityOptions = [
  { value: 'LOW', label: '低' },
  { value: 'NORMAL', label: '普通' },
  { value: 'HIGH', label: '高' },
  { value: 'URGENT', label: '加急' },
]

const selectedProduct = computed(
  () => products.value.find((item) => item.id === Number(form.productId)) ?? null,
)
const unitName = computed(() => selectedProduct.value?.unitName ?? '—')
const planQtyNumber = computed(() => Number(form.planQty) || 0)

/** 只显示启用的产品，但保留当前已选中的那一行（停用产品仍能编辑老工单）。 */
const productOptions = computed(() =>
  products.value.filter(
    (item) => item.status !== 'INACTIVE' || item.id === Number(form.productId),
  ),
)

/* ------------------------------------------------------------------ 加载 */
async function loadOptions(): Promise<void> {
  const [productPage, customerOptions, meta] = await Promise.allSettled([
    // 后端 pageSize 上限 200，超出直接 40xxx
    masterApi.products({ pageSize: 200 }),
    customerApi.options('', 200),
    resolveEntity('work-orders').then((entity) =>
      entity ? getEntityMeta(entity) : null,
    ),
  ])
  if (productPage.status === 'fulfilled') {
    // 绑了工艺路线的产品排前面（只有它们能一键拆工序），同组按编码排，截图顺序稳定
    products.value = [...productPage.value.list].sort((a, b) => {
      const ra = a.defaultRouteId ? 0 : 1
      const rb = b.defaultRouteId ? 0 : 1
      return ra === rb ? a.code.localeCompare(b.code) : ra - rb
    })
  }
  if (customerOptions.status === 'fulfilled') customers.value = customerOptions.value
  if (meta.status === 'fulfilled' && meta.value) customFields.value = customFieldsOf(meta.value)
}

/** 后端返回 `2026-11-02T10:00:00`，`datetime-local` 只认到分钟。 */
function toLocalInput(value: unknown): string {
  const text = String(value ?? '').trim()
  return text ? text.slice(0, 16).replace(' ', 'T') : ''
}

async function loadDetail(): Promise<void> {
  if (!isEdit.value || !editingId.value) return
  loading.value = true
  try {
    const detail = await workOrderApi.detail(editingId.value)
    form.productId = Number(detail.productId ?? 0)
    form.planQty = detail.planQty ? String(detail.planQty) : ''
    form.planStartAt = toLocalInput(detail.planStartAt)
    form.planEndAt = toLocalInput(detail.planEndAt)
    form.priority = String(detail.priority ?? 'NORMAL')
    form.customerId = Number(detail.customerId ?? 0)
    form.remark = String(detail.remark ?? '')
    Object.assign(customValues, detail.customFields ?? {})
    snapshot.woNo = String(detail.woNo ?? '')
    snapshot.statusLabel = String(detail.statusLabel ?? detail.status ?? '')
    snapshot.taskTotal = Number(detail.taskTotal ?? detail.tasks?.length ?? 0)
    snapshot.goodQty = Number(detail.goodQtyTotal ?? 0)
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await loadOptions()
  await loadDetail()
})

/* ------------------------------------------------------------------ 校验 */
function validate(): boolean {
  for (const key of Object.keys(errors)) delete errors[key]
  if (!form.productId) {
    errors.productId = '请先选择要生产的产品'
  } else if (selectedProduct.value && !selectedProduct.value.defaultRouteId) {
    // 没有默认工艺路线的产品建单会 400，提前拦下来并告诉用户去哪配
    errors.productId = '该产品还没绑定工艺路线，请先到「基础数据 › 工艺路线」绑定后再建单'
  }
  if (planQtyNumber.value <= 0) errors.planQty = '计划数量必须大于 0'
  if (form.planStartAt && form.planEndAt && form.planEndAt < form.planStartAt) {
    errors.planEndAt = '计划结束时间不能早于开始时间'
  }
  for (const field of customFields.value) {
    if (!field.required) continue
    const value = customValues[field.key]
    if (value === undefined || value === null || value === '') {
      errors[field.key] = `「${field.label}」必填`
    }
  }
  return Object.keys(errors).length === 0
}

/* ------------------------------------------------------------------ 提交 */
function buildPayload(): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    productId: Number(form.productId),
    planQty: planQtyNumber.value,
    priority: form.priority,
    customerId: Number(form.customerId) || undefined,
    planStartAt: form.planStartAt || undefined,
    planEndAt: form.planEndAt || undefined,
    remark: form.remark.trim() || undefined,
  }
  if (customFields.value.length > 0) {
    const custom: Record<string, unknown> = {}
    for (const field of customFields.value) {
      const value = customValues[field.key]
      if (value === undefined || value === null || value === '') continue
      custom[field.key] = value
    }
    // 编辑态总是提交（清空也要生效）；新建态没有值就不传
    if (Object.keys(custom).length > 0 || isEdit.value) payload.customFields = custom
  }
  return payload
}

function resetForm(): void {
  form.planQty = ''
  form.planStartAt = ''
  form.planEndAt = ''
  form.remark = ''
  for (const key of Object.keys(errors)) delete errors[key]
  for (const field of customFields.value) {
    customValues[field.key] = field.defaultValue ?? ''
  }
}

async function submit(keepOpen = false): Promise<void> {
  if (saving.value || !validate()) return
  saving.value = true
  try {
    if (isEdit.value) {
      const updated = await workOrderApi.update(editingId.value, buildPayload())
      store.notify(`工单 ${updated.woNo} 已保存`, 'success')
      router.push('/wo/WO-01')
      return
    }
    const created = await workOrderApi.create(buildPayload())
    const taskCount = Number(created.taskTotal ?? created.tasks?.length ?? 0)
    store.notify(
      `工单 ${created.woNo} 已创建${taskCount ? `，自动生成 ${taskCount} 道工序任务` : ''}`,
      'success',
    )
    if (keepOpen) {
      resetForm()
      form.productId = 0
    } else {
      router.push('/wo/WO-01')
    }
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

function back(): void {
  router.push('/wo/WO-01')
}

/** 表单里的自定义字段控件按类型渲染，日期/布尔走原生控件。 */
function customInputType(field: MetaField): string {
  if (field.type === 'DATE') return 'date'
  if (field.type === 'NUMBER' || field.type === 'MONEY') return 'number'
  return 'text'
}
</script>

<template>
  <div class="cfg-page wo-create">
    <div class="cfg-head">
      <div class="cfg-head__left">
        <strong>{{ isEdit ? '编辑工单' : '新建生产工单' }}</strong>
        <span class="cfg-muted">
          {{ isEdit
            ? `工单 ${snapshot.woNo} · ${snapshot.statusLabel} · 已完成 ${formatQty(snapshot.goodQty)}`
            : '只需填「产品 + 计划数量」，其余可以留空；保存后系统自动拆工序' }}
        </span>
      </div>
      <div class="cfg-head__right">
        <CfgButton variant="ghost" @click="back">取消</CfgButton>
        <CfgButton v-if="!isEdit" :loading="saving" @click="submit(true)">保存并继续新建</CfgButton>
        <CfgButton variant="primary" icon="save" :loading="saving" data-testid="wo-save"
          @click="submit(false)">
          {{ isEdit ? '保存修改' : '保存工单' }}
        </CfgButton>
      </div>
    </div>

    <div class="cfg-body cfg-body--right">
      <div class="cfg-col">
        <section class="cfg-panel">
          <div class="cfg-panel__head">
            <span>基础信息</span>
            <span class="cfg-muted">带 * 的必填</span>
          </div>
          <div class="cfg-panel__body">
            <div class="wo-create__grid">
              <CfgField
                label="产品"
                required
                :error="errors.productId"
                :hint="selectedProduct && !selectedProduct.defaultRouteId
                  ? '该产品未绑定工艺路线，保存后无法自动拆工序'
                  : '选完自动带出单位；已绑定工艺路线的产品排在前面'"
              >
                <select v-model.number="form.productId" class="cfg-select" :disabled="loading"
                  data-testid="wo-product">
                  <option :value="0">请选择产品</option>
                  <option v-for="item in productOptions" :key="item.id" :value="item.id">
                    {{ item.code }} {{ item.name }}<template v-if="item.spec">（{{ item.spec }}）</template>
                  </option>
                </select>
              </CfgField>

              <CfgField label="单位">
                <input class="cfg-input" :value="unitName" readonly />
              </CfgField>

              <CfgField label="计划数量" required :error="errors.planQty" hint="本次要生产多少（含预计不良）">
                <input
                  v-model="form.planQty"
                  class="cfg-input"
                  type="number"
                  min="0"
                  step="1"
                  placeholder="例如 500"
                  data-testid="wo-plan-qty"
                />
              </CfgField>

              <CfgField label="优先级">
                <select v-model="form.priority" class="cfg-select">
                  <option v-for="item in priorityOptions" :key="item.value" :value="item.value">
                    {{ item.label }}
                  </option>
                </select>
              </CfgField>

              <CfgField label="计划开始" hint="留空则由排产/开工时间决定">
                <input v-model="form.planStartAt" class="cfg-input" type="datetime-local" />
              </CfgField>

              <CfgField label="计划结束" :error="errors.planEndAt">
                <input v-model="form.planEndAt" class="cfg-input" type="datetime-local" />
              </CfgField>

              <CfgField label="客户" hint="内销/备库可以留空">
                <select v-model.number="form.customerId" class="cfg-select">
                  <option :value="0">不指定客户</option>
                  <option v-for="item in customers" :key="item.id" :value="item.id">
                    {{ item.label }}
                  </option>
                </select>
              </CfgField>

              <CfgField label="工单编号">
                <input class="cfg-input" :value="snapshot.woNo || '保存后自动生成'" readonly />
              </CfgField>
            </div>

            <CfgField label="备注" hint="换型要求、特殊工艺提示等，可写多行">
              <textarea
                v-model="form.remark"
                class="cfg-textarea wo-create__remark"
                rows="3"
                placeholder="例如：客户急单，优先排产；外观件不允许划伤"
              />
            </CfgField>
          </div>
        </section>

        <section v-if="customFields.length > 0" class="cfg-panel">
          <div class="cfg-panel__head">
            <span>扩展信息</span>
            <span class="cfg-muted">本厂自定义字段</span>
          </div>
          <div class="cfg-panel__body">
            <div class="wo-create__grid">
              <CfgField
                v-for="field in customFields"
                :key="field.key"
                :label="field.label"
                :required="field.required"
                :error="errors[field.key]"
              >
                <select
                  v-if="field.type === 'SELECT'"
                  v-model="customValues[field.key]"
                  class="cfg-select"
                >
                  <option value="">请选择</option>
                  <option
                    v-for="option in field.options ?? []"
                    :key="String(option.value)"
                    :value="option.value"
                  >
                    {{ option.label ?? option.value }}
                  </option>
                </select>
                <input
                  v-else-if="field.type === 'BOOL'"
                  v-model="customValues[field.key]"
                  type="checkbox"
                  class="wo-create__check"
                />
                <input
                  v-else
                  v-model="customValues[field.key]"
                  class="cfg-input"
                  :type="customInputType(field)"
                />
              </CfgField>
            </div>
          </div>
        </section>
      </div>

      <div class="cfg-col">
        <section class="cfg-panel">
          <div class="cfg-panel__head"><span>保存后会自动做什么</span></div>
          <div class="cfg-panel__body wo-create__tips">
            <ol>
              <li>按产品绑定的<span class="wo-create__hl">工艺路线</span>拆出工序任务（本例 3 道：下料 → 冲压 → 检验）</li>
              <li>生成可打印的工单号与流转卡二维码</li>
              <li>在「生产管理 › 任务」里就能看到这些工序，可直接派工</li>
              <li>工单状态为<span class="wo-create__hl">待生产</span>，开工后才开始计在制</li>
            </ol>
          </div>
        </section>

        <section class="cfg-panel">
          <div class="cfg-panel__head"><span>新手最容易漏的两件事</span></div>
          <div class="cfg-panel__body wo-create__tips">
            <p><strong>1. 单位是自动带出的</strong><br />选完产品就不用再管单位，系统取产品档案里的主单位。</p>
            <p><strong>2. 计划数量写「要交多少」</strong><br />不良品会单独记录，不要把预计不良预先加上去。</p>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.wo-create__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-3);
}

.wo-create__remark {
  font-family: inherit;
  font-size: var(--fs-13);
  min-height: 64px;
}

.wo-create__check {
  width: 18px;
  height: 18px;
  margin-top: 8px;
}

.wo-create__tips {
  color: var(--text-2);
  font-size: var(--fs-13);
  line-height: 1.8;
}

.wo-create__tips ol {
  margin: 0;
  padding-left: 18px;
}

.wo-create__tips p {
  margin: 0;
}

.wo-create__hl {
  color: var(--brand-600);
  font-weight: 600;
}

@media (max-width: 1200px) {
  .wo-create__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
