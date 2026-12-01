<script setup lang="ts">
/**
 * SYS-11 能力开关（阶段 B：feature gate + 行业矩阵）
 *
 * 规则（BR-PLT-103）：
 * - 未在 `tenant_feature` 落记录的编码视为**开启**（默认开），因此页面展示的是「有效状态」；
 * - 行业必选能力关闭时必须填写审批工单号，否则后端返回 40002（detail.field = ticketNo）；
 * - 关闭/开启都会写 `feature_activation_log`，关闭后相关接口返回 40307；
 * - 需要审批的场景可先提交「开通申请」，进入 PENDING 状态等待平台处理。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import { useAppStore } from '@/app/store'
import AppTag from '@/components/ui/AppTag.vue'
import { ApiError } from '@/services/http'
import { featuresApi } from '@/services/featureApi'
import type { FeatureItem, IndustryMatrixRow } from '@/services/featureApi'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const catalog = useAsyncData(() => featuresApi.catalog(), {
  list: [] as FeatureItem[],
  total: 0,
  disabledCount: 0,
  industry: null as string | null,
  industryCode: null as string | null,
})
const matrix = useAsyncData(() => featuresApi.matrix(), {
  list: [] as IndustryMatrixRow[],
  total: 0,
})

const keyword = ref('')
const onlyEnabled = ref(false)
const acting = ref('')

/** 待补工单号的编码（行业必选能力关闭被拦截时写入）。 */
const pendingTicket = reactive({ code: '', reason: '', ticketNo: '' })

const loading = computed(() => catalog.loading.value || matrix.loading.value)
const errorText = computed(() => catalog.error.value || matrix.error.value)

const groups = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  const rows = catalog.data.value.list.filter((item) => {
    if (onlyEnabled.value && !item.enabled) return false
    if (!text) return true
    return (
      item.name.toLowerCase().includes(text) ||
      item.featureCode.toLowerCase().includes(text) ||
      item.group.toLowerCase().includes(text)
    )
  })
  const map = new Map<string, FeatureItem[]>()
  for (const row of rows) {
    const bucket = map.get(row.group) ?? []
    bucket.push(row)
    map.set(row.group, bucket)
  }
  return Array.from(map.entries()).map(([group, items]) => ({ group, items }))
})

const enabledCount = computed(
  () => catalog.data.value.list.filter((item) => item.enabled).length,
)

async function toggle(item: FeatureItem): Promise<void> {
  acting.value = item.featureCode
  try {
    await featuresApi.toggle(item.featureCode, {
      enabled: !item.enabled,
      reason: item.enabled ? '租户自助关闭' : '租户自助开启',
    })
    store.notify(`「${item.name}」已${item.enabled ? '关闭' : '开启'}`, 'success')
    pendingTicket.code = ''
    await catalog.reload()
  } catch (err) {
    const needsTicket =
      err instanceof ApiError &&
      err.code === 40002 &&
      (err.detail as Record<string, unknown> | null)?.field === 'ticketNo'
    if (needsTicket) {
      pendingTicket.code = item.featureCode
      pendingTicket.reason = ''
      pendingTicket.ticketNo = ''
      store.notify(errorMessage(err), 'error')
    } else {
      store.notify(errorMessage(err), 'error')
    }
  } finally {
    acting.value = ''
  }
}

async function confirmTicket(item: FeatureItem): Promise<void> {
  if (!pendingTicket.ticketNo.trim()) {
    store.notify('请填写审批工单号', 'error')
    return
  }
  acting.value = item.featureCode
  try {
    await featuresApi.toggle(item.featureCode, {
      enabled: !item.enabled,
      reason: pendingTicket.reason.trim() || '行业必选能力调整（带审批工单）',
      ticketNo: pendingTicket.ticketNo.trim(),
    })
    store.notify(`「${item.name}」已${item.enabled ? '关闭' : '开启'}（工单 ${pendingTicket.ticketNo}）`, 'success')
    pendingTicket.code = ''
    await catalog.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = ''
  }
}

/* ------------------------------------------------------------- 开通申请 */
const request = reactive({
  featureCode: '',
  action: 'ENABLE' as 'ENABLE' | 'DISABLE',
  reason: '',
  ticketNo: '',
})
const requesting = ref(false)

async function submitRequest(): Promise<void> {
  if (!request.featureCode) {
    store.notify('请选择需要申请的能力', 'error')
    return
  }
  if (!request.reason.trim()) {
    store.notify('请填写申请理由', 'error')
    return
  }
  requesting.value = true
  try {
    await featuresApi.request({
      featureCode: request.featureCode,
      action: request.action,
      reason: request.reason.trim(),
      ticketNo: request.ticketNo.trim() || null,
    })
    store.notify('能力申请已提交，等待平台审批', 'success')
    request.reason = ''
    request.ticketNo = ''
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    requesting.value = false
  }
}

/* ------------------------------------------------------------- 行业矩阵 */
const matrixIndustry = ref<string>('')

const matrixRows = computed<IndustryMatrixRow[]>(() =>
  matrixIndustry.value
    ? matrix.data.value.list.filter((row) => row.industryCode === matrixIndustry.value)
    : matrix.data.value.list,
)

function groupIcon(group: string): 'box' | 'layers' | 'sliders' | 'grid' | 'factory' | 'tag' {
  if (group.includes('生产')) return 'factory'
  if (group.includes('增强')) return 'layers'
  if (group.includes('终端')) return 'grid'
  if (group.includes('数据')) return 'sliders'
  return 'box'
}

async function reloadAll(): Promise<void> {
  await Promise.all([catalog.reload(), matrix.reload()])
}

onMounted(() => {
  void reloadAll()
})
</script>

<template>
  <CfgLayout page-id="SYS-11" :loading="loading" :error="errorText" @retry="reloadAll">
    <template #head>
      <span class="cfg-muted">
        行业：{{ catalog.data.value.industry || '未设置' }}
        <template v-if="catalog.data.value.industryCode">（{{ catalog.data.value.industryCode }}）</template>
        · 已开启 {{ enabledCount }} / {{ catalog.data.value.total }} 项，关闭 {{ catalog.data.value.disabledCount }} 项
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="soft" icon="refresh" @click="reloadAll">刷新</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选</div>
        <div class="cfg-panel__body">
          <CfgField label="关键字">
            <input v-model="keyword" class="cfg-input" placeholder="名称 / 编码 / 分组" />
          </CfgField>
          <label class="cfg-check">
            <input v-model="onlyEnabled" type="checkbox" />
            只看已开启
          </label>
          <div class="cfg-field__hint">
            行业必选能力（<AppTag tone="warning" size="sm">行业必选</AppTag>）关闭需填写审批工单号。
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div v-for="bucket in groups" :key="bucket.group" class="cfg-panel">
        <div class="cfg-panel__head">
          <span class="cfg-inline">
            <CfgIcon :name="groupIcon(bucket.group)" :size="15" />
            {{ bucket.group }}
          </span>
          <span class="cfg-muted">{{ bucket.items.filter((i) => i.enabled).length }} / {{ bucket.items.length }} 开启</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-list">
            <div v-for="item in bucket.items" :key="item.featureCode" class="cfg-stack">
              <div class="cfg-list__item" :class="{ 'is-active': item.enabled }">
                <span class="cfg-list__item-main">
                  {{ item.name }}
                  <span class="cfg-list__item-sub cfg-mono">{{ item.featureCode }}</span>
                </span>
                <span class="cfg-list__sample" style="max-width: 380px">{{ item.description }}</span>
                <AppTag v-if="item.industryRequired" tone="warning" size="sm">行业必选</AppTag>
                <AppTag v-else-if="item.industryRecommended" tone="neutral" size="sm">行业推荐</AppTag>
                <AppTag v-if="item.dependsOn.length" tone="neutral" size="sm">
                  依赖 {{ item.dependsOn.join('/') }}
                </AppTag>
                <AppTag v-if="item.quota !== null && item.quota !== undefined" tone="neutral" size="sm">
                  用量 {{ item.used ?? 0 }}/{{ item.quota }}
                </AppTag>
                <AppTag :tone="item.enabled ? 'done' : 'delay'" size="sm">
                  {{ item.enabled ? '已开启' : '已关闭' }}
                </AppTag>
                <CfgButton
                  :variant="item.enabled ? 'ghost' : 'soft'"
                  size="sm"
                  icon="power"
                  :loading="acting === item.featureCode"
                  @click="toggle(item)"
                >
                  {{ item.enabled ? '关闭' : '开启' }}
                </CfgButton>
              </div>

              <div v-if="pendingTicket.code === item.featureCode" class="cfg-panel">
                <div class="cfg-panel__head">关闭行业必选能力需审批</div>
                <div class="cfg-panel__body">
                  <div class="cfg-inline" style="gap: var(--sp-4)">
                    <CfgField label="审批工单号" required>
                      <input v-model="pendingTicket.ticketNo" class="cfg-input cfg-mono" placeholder="CHG-20260401-001" style="width: 220px" />
                    </CfgField>
                    <CfgField label="变更原因">
                      <input v-model="pendingTicket.reason" class="cfg-input" placeholder="选填" style="width: 260px" />
                    </CfgField>
                    <CfgButton variant="primary" size="sm" icon="check" :loading="acting === item.featureCode" @click="confirmTicket(item)">
                      提交并关闭
                    </CfgButton>
                    <CfgButton variant="ghost" size="sm" @click="pendingTicket.code = ''">取消</CfgButton>
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div v-if="!bucket.items.length" class="cfg-empty">该分组下没有匹配的能力</div>
        </div>
      </div>
      <div v-if="!groups.length" class="cfg-empty">没有匹配的能力项</div>
    </div>

    <template #right>
      <div class="cfg-stack">
        <div class="cfg-panel">
          <div class="cfg-panel__head">开通 / 关闭申请</div>
          <div class="cfg-panel__body">
            <CfgField label="能力" required>
              <select v-model="request.featureCode" class="cfg-select" style="width: 100%">
                <option value="">请选择能力</option>
                <option v-for="item in catalog.data.value.list" :key="item.featureCode" :value="item.featureCode">
                  {{ item.name }}（{{ item.featureCode }}）
                </option>
              </select>
            </CfgField>
            <CfgField label="申请类型">
              <select v-model="request.action" class="cfg-select" style="width: 100%">
                <option value="ENABLE">开启</option>
                <option value="DISABLE">关闭</option>
              </select>
            </CfgField>
            <CfgField label="申请理由" required>
              <textarea v-model="request.reason" class="cfg-textarea" rows="2" placeholder="说明业务场景"></textarea>
            </CfgField>
            <CfgField label="关联工单号" hint="选填">
              <input v-model="request.ticketNo" class="cfg-input cfg-mono" placeholder="CHG-…" />
            </CfgField>
            <CfgButton variant="primary" icon="check" block :loading="requesting" @click="submitRequest">
              提交申请
            </CfgButton>
          </div>
        </div>

        <div class="cfg-panel">
          <div class="cfg-panel__head">
            <span>行业能力矩阵</span>
            <select v-model="matrixIndustry" class="cfg-select" style="width: 140px">
              <option value="">全部行业</option>
              <option v-for="row in matrix.data.value.list" :key="row.industryCode" :value="row.industryCode">
                {{ row.industryName }}
              </option>
            </select>
          </div>
          <div class="cfg-panel__body cfg-panel__body--tight">
            <div v-for="row in matrixRows" :key="row.industryCode" class="cfg-stack">
              <div class="cfg-inline">
                <span class="cfg-strong">{{ row.industryName }}</span>
                <AppTag tone="neutral" size="sm">{{ row.industryCode }}</AppTag>
                <span class="cfg-muted">{{ row.features.length }} 项</span>
              </div>
              <div class="cfg-inline" style="gap: var(--sp-2); flex-wrap: wrap">
                <AppTag
                  v-for="feature in row.features"
                  :key="feature.featureCode"
                  :tone="feature.required ? 'warning' : 'neutral'"
                  size="sm"
                >
                  {{ feature.name }}{{ feature.required ? '（必选）' : '' }}
                </AppTag>
              </div>
            </div>
            <div v-if="!matrixRows.length" class="cfg-empty">暂无行业矩阵数据</div>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
