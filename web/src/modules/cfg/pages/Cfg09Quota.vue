<script setup lang="ts">
/**
 * CFG-09 配额与扩展
 *
 * 后端目前没有 `/config/quota` 接口，因此：
 * - 统计条（字段/规则/模板/事件）取自真实列表接口的 `total`；
 * - 套餐额度表为**演示数据**，页面顶部有明确标注，不可作为计费依据。
 */
import { computed, onMounted } from 'vue'

import AppTag from '@/components/ui/AppTag.vue'
import {
  customEventsApi,
  customFieldsApi,
  printTemplatesApi,
  validateRulesApi,
} from '@/services/configApi'
import CfgIcon from '../components/CfgIcon.vue'
import CfgLayout from '../components/CfgLayout.vue'
import type { CfgIconName } from '../components/icons'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import '@/modules/cfg/cfg.css'

interface QuotaRow {
  name: string
  price: string
  fields: number
  rules: number
  templates: number
  events: number
  seats: string
  highlighted: boolean
}

/** ⚠️ 演示数据：仅用于界面演示，不代表真实商务报价。 */
const PLANS: QuotaRow[] = [
  { name: '基础版', price: '按年订阅', fields: 20, rules: 10, templates: 5, events: 3, seats: '≤ 10 人', highlighted: false },
  { name: '标准版', price: '按年订阅', fields: 100, rules: 50, templates: 30, events: 20, seats: '≤ 50 人', highlighted: true },
  { name: '专业版', price: '按年订阅', fields: 500, rules: 200, templates: 100, events: 100, seats: '不限', highlighted: false },
]

const fields = useAsyncData(() => customFieldsApi.list({ page: 1, pageSize: 1 }), {
  list: [],
  total: 0,
  page: 1,
  pageSize: 1,
  totalPages: 0,
})
const rules = useAsyncData(() => validateRulesApi.list({ page: 1, pageSize: 1 }), {
  list: [],
  total: 0,
  page: 1,
  pageSize: 1,
  totalPages: 0,
})
const templates = useAsyncData(() => printTemplatesApi.list({ page: 1, pageSize: 1 }), {
  list: [],
  total: 0,
  page: 1,
  pageSize: 1,
  totalPages: 0,
})
const events = useAsyncData(() => customEventsApi.list({ page: 1, pageSize: 1 }), {
  list: [],
  total: 0,
  page: 1,
  pageSize: 1,
  totalPages: 0,
})

const loading = computed(
  () => fields.loading.value || rules.loading.value || templates.loading.value || events.loading.value,
)
const failure = computed(
  () => fields.error.value || rules.error.value || templates.error.value || events.error.value,
)

/** 以「标准版」额度作为当前配额基准（演示）。 */
const currentPlan = PLANS[1] as QuotaRow

const stats = computed(() => [
  { key: 'fields', label: '自定义字段', used: fields.data.value.total, limit: currentPlan.fields },
  { key: 'rules', label: '校验规则', used: rules.data.value.total, limit: currentPlan.rules },
  { key: 'templates', label: '打印模板', used: templates.data.value.total, limit: currentPlan.templates },
  { key: 'events', label: '自定义事件', used: events.data.value.total, limit: currentPlan.events },
])

/** 额度卡片图标映射。 */
const STAT_ICONS: Record<string, CfgIconName> = {
  fields: 'sliders',
  rules: 'check',
  templates: 'file',
  events: 'tag',
}

function percent(used: number, limit: number): number {
  if (limit <= 0) return 0
  return Math.min(100, Math.round((used / limit) * 100))
}

function tone(used: number, limit: number): 'done' | 'warning' | 'neutral' {
  const ratio = limit <= 0 ? 0 : used / limit
  if (ratio >= 0.9) return 'warning'
  if (ratio >= 0.5) return 'neutral'
  return 'done'
}

function reloadAll(): void {
  void fields.reload()
  void rules.reload()
  void templates.reload()
  void events.reload()
}

onMounted(reloadAll)

const errorText = computed(() => (failure.value ? errorMessage(failure.value) : ''))
</script>

<template>
  <CfgLayout page-id="CFG-09" :loading="loading" :error="errorText" @retry="reloadAll">
    <template #head>
      <AppTag tone="warning">演示数据</AppTag>
      <span class="cfg-muted">后端暂未提供配额接口，套餐价格为界面演示，实际情况以商务合同为准。</span>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">当前用量<span class="cfg-muted">按标准版额度计算</span></div>
      <div class="cfg-panel__body">
        <div class="cfg-stats">
          <div v-for="item in stats" :key="item.key" class="cfg-stat">
            <div class="cfg-stat__head">
              <span class="cfg-stat__icon">
                <CfgIcon :name="STAT_ICONS[item.key] ?? 'grid'" :size="15" />
              </span>
              <span class="cfg-stat__label">{{ item.label }}</span>
            </div>
            <span class="cfg-stat__value">
              {{ item.used }}<span class="cfg-muted"> / {{ item.limit }}</span>
            </span>
            <div class="cfg-meter"><div class="cfg-meter__bar" :style="{ width: `${percent(item.used, item.limit)}%` }" /></div>
            <AppTag :tone="tone(item.used, item.limit)">
              {{ percent(item.used, item.limit) }}%
            </AppTag>
          </div>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">套餐额度对比<span class="cfg-muted">演示数据</span></div>
      <div class="cfg-panel__body">
        <table class="cfg-table">
          <thead>
            <tr>
              <th>套餐</th>
              <th>自定义字段</th>
              <th>校验规则</th>
              <th>打印模板</th>
              <th>自定义事件</th>
              <th>账号数</th>
              <th>计费</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="plan in PLANS" :key="plan.name" :class="{ 'is-active': plan.highlighted }">
              <td>
                <strong>{{ plan.name }}</strong>
                <AppTag v-if="plan.highlighted" tone="done" style="margin-left: var(--sp-2)">当前</AppTag>
              </td>
              <td>{{ plan.fields }}</td>
              <td>{{ plan.rules }}</td>
              <td>{{ plan.templates }}</td>
              <td>{{ plan.events }}</td>
              <td>{{ plan.seats }}</td>
              <td>{{ plan.price }}</td>
            </tr>
          </tbody>
        </table>
        <span class="cfg-field__hint">超出额度时，新增配置会被后端拒绝（错误码 409xx / 403xx），请先清理不再使用的配置。</span>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">扩展能力说明</div>
      <div class="cfg-panel__body">
        <div class="cfg-stack">
          <div class="cfg-row">
            <span>自定义字段类型</span>
            <span class="cfg-muted">文本 / 数值 / 日期 / 日期时间 / 下拉 / 多选 / 开关 / 长文本</span>
          </div>
          <div class="cfg-row">
            <span>校验规则表达式</span>
            <span class="cfg-muted">支持字段比较、算术与 and/or/not，保存时后端做语法校验（40011 EXPRESSION_INVALID）</span>
          </div>
          <div class="cfg-row">
            <span>打印模板</span>
            <span class="cfg-muted">HTML + 变量占位 ${...}，支持 A4 / A5 / 热敏 80mm</span>
          </div>
          <div class="cfg-row">
            <span>自定义事件</span>
            <span class="cfg-muted">触发点：工单状态变更 / 任务完成 / 报工提交；动作：站内通知 / Webhook</span>
          </div>
        </div>
      </div>
    </div>
  </CfgLayout>
</template>
