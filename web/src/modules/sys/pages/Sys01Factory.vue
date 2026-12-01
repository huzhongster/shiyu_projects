<script setup lang="ts">
/**
 * SYS-01 工厂信息
 *
 * 左：工厂基本资料表单（Tenant）；
 * 中：订阅信息 + 账号/短信用量（Subscription + TenantFeature）；
 * 右：功能模块开关 + 增值服务状态。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import {
  featureLabel,
  formatDate,
  tenantApi,
} from '@/services/sysApi'
import type { TenantFeature, TenantOverview } from '@/services/sysApi'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const store = useAppStore()

const blank: TenantOverview = {
  id: 0,
  code: '',
  name: '',
  industry: '',
  contactName: '',
  contactPhone: '',
  timezone: '',
  status: 'ACTIVE',
  remark: null,
  subscription: null,
  remainingDays: 0,
  features: [],
}

const { data, loading, error, reload } = useAsyncData(() => tenantApi.overview(), blank)

const form = reactive({
  name: '',
  industry: '',
  contactName: '',
  contactPhone: '',
  timezone: '',
  remark: '',
})
const saving = ref(false)
const dirty = ref(false)
const toggling = ref('')

watch(
  data,
  (value) => {
    form.name = value.name ?? ''
    form.industry = value.industry ?? ''
    form.contactName = value.contactName ?? ''
    form.contactPhone = value.contactPhone ?? ''
    form.timezone = value.timezone ?? ''
    form.remark = value.remark ?? ''
    dirty.value = false
  },
  { immediate: true },
)

const TIMEZONES = [
  { value: 'Asia/Shanghai', label: '中国标准时间（UTC+8）' },
  { value: 'Asia/Urumqi', label: '乌鲁木齐时间（UTC+6）' },
  { value: 'Asia/Hong_Kong', label: '香港时间（UTC+8）' },
  { value: 'UTC', label: '协调世界时（UTC）' },
]

const subscription = computed(() => data.value.subscription)
const remainingDays = computed(() => data.value.remainingDays)
const expiringSoon = computed(() => remainingDays.value >= 0 && remainingDays.value <= 30)
const expired = computed(() => remainingDays.value < 0)

/** 用量类功能（有 quota 的）单独拿出来做进度条。 */
const usageFeatures = computed(() =>
  data.value.features.filter((item) => item.quota !== null && item.quota !== undefined),
)

function percent(item: TenantFeature): number {
  const quota = Number(item.quota ?? 0)
  if (quota <= 0) return 0
  return Math.min(100, Math.round((Number(item.used ?? 0) / quota) * 100))
}

function usageTone(item: TenantFeature): 'done' | 'warning' | 'neutral' {
  const ratio = percent(item) / 100
  if (ratio >= 0.9) return 'warning'
  if (ratio >= 0.6) return 'neutral'
  return 'done'
}

const modules = computed(() =>
  data.value.features.filter((item) => item.quota === null || item.quota === undefined),
)

const enabledModuleCount = computed(() => modules.value.filter((item) => item.enabled).length)
const enabledUsageCount = computed(
  () => data.value.features.filter((item) => item.quota !== null && item.quota !== undefined && item.enabled).length,
)

const contactFilled = computed(
  () => Boolean(form.name.trim() && form.industry.trim() && form.contactName.trim()),
)

function markDirty(): void {
  dirty.value = true
}

async function save(): Promise<void> {
  if (!form.name.trim()) {
    store.notify('工厂名称不能为空', 'error')
    return
  }
  saving.value = true
  try {
    await tenantApi.update({ ...form })
    store.notify('工厂信息已保存', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

async function toggleFeature(item: TenantFeature): Promise<void> {
  toggling.value = item.featureCode
  try {
    await tenantApi.setFeature(item.featureCode, { enabled: !item.enabled })
    store.notify(`「${featureLabel(item.featureCode, item.name)}」已${item.enabled ? '停用' : '启用'}`, 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    toggling.value = ''
  }
}

onMounted(reload)
</script>

<template>
  <CfgLayout page-id="SYS-01" :loading="loading" :error="error" @retry="reload">
    <template #head>
      <AppTag v-if="expired" tone="delay" dot>订阅已到期</AppTag>
      <AppTag v-else-if="expiringSoon" tone="warning" dot>即将到期</AppTag>
      <span class="cfg-muted">
        工厂基础资料与服务订阅信息，字段来自 <span class="cfg-mono">tenant / subscription / tenant_feature</span> 三张表。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" @click="save">
        {{ dirty ? '保存修改' : '保存' }}
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          基本资料
          <AppTag v-if="contactFilled" tone="done" size="sm">资料完整</AppTag>
          <AppTag v-else tone="warning" size="sm">待完善</AppTag>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="工厂编码" hint="由服务商分配，不可修改">
              <input class="cfg-input" :value="data.code" readonly />
            </CfgField>
            <CfgField label="工厂名称" required>
              <input v-model="form.name" class="cfg-input" placeholder="如：苏州精密制造有限公司" @input="markDirty" />
            </CfgField>
            <CfgField label="所属行业">
              <input v-model="form.industry" class="cfg-input" placeholder="如：金属加工" @input="markDirty" />
            </CfgField>
            <CfgField label="联系人">
              <input v-model="form.contactName" class="cfg-input" placeholder="请输入联系人姓名" @input="markDirty" />
            </CfgField>
            <CfgField label="联系电话" hint="用于到期提醒与故障回访">
              <input v-model="form.contactPhone" class="cfg-input" placeholder="请输入手机号" @input="markDirty" />
            </CfgField>
            <CfgField label="时区">
              <select v-model="form.timezone" class="cfg-select" @change="markDirty">
                <option value="">未设置</option>
                <option v-for="zone in TIMEZONES" :key="zone.value" :value="zone.value">{{ zone.label }}</option>
              </select>
            </CfgField>
            <CfgField label="备注">
              <textarea v-model="form.remark" class="cfg-textarea" rows="3" placeholder="内部备注，不会展示给工人" @input="markDirty" />
            </CfgField>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        订阅与服务期
        <span class="cfg-muted">合同信息由服务商维护，此处只读</span>
      </div>
      <div class="cfg-panel__body">
        <div v-if="subscription" class="cfg-stats">
          <div class="cfg-stat">
            <div class="cfg-stat__head">
              <span class="cfg-stat__icon"><CfgIcon name="star" :size="15" /></span>
              <span class="cfg-stat__label">当前套餐</span>
            </div>
            <span class="cfg-stat__value">{{ subscription.planCode }}</span>
            <AppTag :tone="subscription.status === 'ACTIVE' ? 'done' : 'idle'">{{ subscription.status }}</AppTag>
          </div>
          <div class="cfg-stat">
            <div class="cfg-stat__head">
              <span class="cfg-stat__icon"><CfgIcon name="clipboard" :size="15" /></span>
              <span class="cfg-stat__label">服务期</span>
            </div>
            <span class="cfg-stat__value" style="font-size: var(--fs-13)">
              {{ formatDate(subscription.startDate) }} → {{ formatDate(subscription.endDate) }}
            </span>
            <span class="cfg-field__hint">共 12 个月</span>
          </div>
          <div class="cfg-stat">
            <div class="cfg-stat__head">
              <span class="cfg-stat__icon"><CfgIcon name="hash" :size="15" /></span>
              <span class="cfg-stat__label">剩余天数</span>
            </div>
            <span class="cfg-stat__value">{{ remainingDays }}</span>
            <AppTag :tone="expired ? 'delay' : expiringSoon ? 'warning' : 'done'">
              {{ expired ? '已到期' : expiringSoon ? '需续费' : '正常' }}
            </AppTag>
          </div>
        </div>
        <div v-else class="cfg-empty">订阅信息尚未同步，请联系服务商确认合同状态。</div>

        <div v-if="expiringSoon || expired" class="cfg-alert" style="margin-top: var(--sp-3)">
          <span class="cfg-alert__text">
            {{ expired ? '服务已到期，部分功能可能被限制。' : `服务将在 ${remainingDays} 天后到期。` }}请联系服务商续订，以免影响生产。
          </span>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        用量额度
        <span class="cfg-muted">{{ enabledUsageCount }} / {{ usageFeatures.length }} 项在用</span>
      </div>
      <div class="cfg-panel__body">
        <div v-if="usageFeatures.length === 0" class="cfg-empty">该租户没有配额型功能</div>
        <div v-for="item in usageFeatures" :key="item.featureCode" class="sys-progress-row" style="margin-bottom: var(--sp-2)">
          <span class="sys-progress-row__label">{{ featureLabel(item.featureCode, item.name) }}</span>
          <div class="cfg-meter">
            <div class="cfg-meter__bar" :style="{ width: `${percent(item)}%` }" />
          </div>
          <span class="sys-progress-row__value">
            {{ item.used }} / {{ item.quota }}
            <AppTag :tone="usageTone(item)" size="sm" style="margin-left: 4px">{{ percent(item) }}%</AppTag>
          </span>
        </div>
        <span class="cfg-field__hint" style="display: block; margin-top: var(--sp-3)">
          账号数用量来自 <span class="cfg-mono">tenant_feature.used</span>，超限后新增账号会被后端拒绝。
        </span>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          功能模块
          <span class="cfg-muted">{{ enabledModuleCount }} / {{ modules.length }} 已开通</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="modules.length === 0" class="cfg-empty">暂未下发功能清单</div>
          <div v-else class="sys-modules">
            <div
              v-for="item in modules"
              :key="item.featureCode"
              class="sys-module"
              :class="{ 'is-off': !item.enabled }"
            >
              <span class="sys-module__name" :title="featureLabel(item.featureCode, item.name)">
                {{ featureLabel(item.featureCode, item.name) }}
              </span>
              <button
                type="button"
                class="sys-switch"
                :class="{ 'is-on': item.enabled }"
                :disabled="toggling === item.featureCode"
                :aria-label="`${item.enabled ? '停用' : '启用'}${featureLabel(item.featureCode, item.name)}`"
                :data-feature="item.featureCode"
                @click="toggleFeature(item)"
              />
            </div>
          </div>
          <span class="cfg-field__hint" style="display: block; margin-top: var(--sp-2)">
            关闭模块只会隐藏入口，历史数据不会被删除。
          </span>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">增值服务</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>IP 访问限制</span>
            <RouterLink class="cfg-link" to="/sys/SYS-07">前往配置</RouterLink>
          </div>
          <div class="cfg-row">
            <span>消息通道</span>
            <RouterLink class="cfg-link" to="/sys/SYS-06">前往配置</RouterLink>
          </div>
          <div class="cfg-row">
            <span>短信充值</span>
            <span class="cfg-muted">请联系服务商</span>
          </div>
          <div class="cfg-row">
            <span>企业微信凭证</span>
            <span class="cfg-muted">请联系服务商</span>
          </div>
          <div class="cfg-row">
            <span>清空工厂数据</span>
            <span class="cfg-muted">需服务商工单</span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
