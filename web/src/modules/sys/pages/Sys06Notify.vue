<script setup lang="ts">
/**
 * SYS-06 消息通知
 *
 * 上：通道统计卡；中：事件 × 通道 通知规则矩阵（`notification_rule`）+ 接收对象编辑；
 * 下：站内信收件箱（`notification`）。
 * 字段：code/name/event/channel/receivers/template/enabled/remark。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import {
  channelLabel,
  CHANNEL_FIELDS,
  CHANNEL_LABELS,
  formatDateTime,
  notificationChannelsApi,
  notificationChannelTestApi,
  notificationDeliveriesApi,
  notificationRulesApi,
  notificationSettingApi,
  notificationsApi,
} from '@/services/sysApi'
import type { Notification, NotificationChannel, NotificationDelivery, NotificationRule, NotificationSetting } from '@/services/sysApi'
import type { TableColumn, StatusTone } from '@/types/ui'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const store = useAppStore()

const CHANNELS = ['INBOX', 'WECHAT', 'SMS', 'EMAIL'] as const

/** 事件码与后端 `NOTIFY_SPECS` 完全一致（形如 `work_order.dispatched`）。 */
const EVENT_LABELS: Record<string, string> = {
  'work_order.dispatched': '工单下达',
  'work_order.delayed': '工单延期',
  'task.dispatched': '任务派发',
  'work_report.approved': '报工审核通过',
  'work_report.rejected': '报工审核退回',
  'wage.period_locked': '工资周期锁定',
  'stock.below_safety': '库存低于安全线',
  'purchase.arrived': '采购到货',
  'quality.defect_created': '质量问题登记',
}

function eventLabel(code: string): string {
  return EVENT_LABELS[code] ?? code
}

const rules = useAsyncData(() => notificationRulesApi.list({ pageSize: 200 }), {
  list: [] as NotificationRule[],
  total: 0,
  page: 1,
  pageSize: 200,
  totalPages: 1,
})
const inbox = useAsyncData(() => notificationsApi.list({ pageSize: 20 }), {
  list: [] as Notification[],
  total: 0,
  page: 1,
  pageSize: 20,
  totalPages: 1,
})
const unread = useAsyncData(() => notificationsApi.unreadCount(), { count: 0 })

/* ------------------------------------------------------------------ 通道接入配置 */
const channels = useAsyncData(() => notificationChannelsApi.list(), {
  list: [] as NotificationChannel[],
  total: 0,
})

const quiet = useAsyncData(() => notificationSettingApi.get(), {
  enabled: true,
  startTime: '22:00',
  endTime: '07:00',
  channels: [] as string[],
  remark: null,
} as NotificationSetting)

const savingChannel = ref('')

/** 快速启用/停用通道（矩阵里的开关管规则，这里管通道本身）。 */
async function toggleChannel(channel: NotificationChannel): Promise<void> {
  savingChannel.value = channel.code
  try {
    await notificationChannelsApi.update(channel.code, { enabled: !channel.enabled })
    store.notify(`「${channel.name}」通道已${channel.enabled ? '停用' : '启用'}`, 'success')
    await channels.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    savingChannel.value = ''
  }
}

const editingChannel = ref<NotificationChannel | null>(null)
const channelSaving = ref(false)
const channelError = ref('')

/* ---------------------------------------------------------- 通道发送测试 */
const testingChannel = ref('')
/** 通道 → 最近一次测试结果文案（页面内直接展示，不只看 toast）。 */
const channelTestText = ref<Record<string, string>>({})

async function testChannel(code: string): Promise<void> {
  testingChannel.value = code
  try {
    const res = await notificationChannelTestApi.run(code)
    const status = String(res.status ?? '').toUpperCase()
    const detail = res.error ? String(res.error) : ''
    const text = status === 'SUCCESS'
      ? `测试消息已发送${res.httpStatus ? `（HTTP ${res.httpStatus}）` : ''}`
      : status === 'SKIPPED'
        ? `已跳过：${detail || '通道未启用或缺少必填配置'}`
        : status === 'NOT_IMPLEMENTED'
          ? '该通道暂未接入服务商，无法真实外发'
          : `发送失败：${detail || '未知错误'}`
    channelTestText.value = { ...channelTestText.value, [code]: text }
    store.notify(`「${channelLabel(code)}」${text}`, status === 'SUCCESS' ? 'success' : 'warning')
    void deliveries.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    testingChannel.value = ''
  }
}

/* ---------------------------------------------------------- 外部通道投递日志 */
const deliveries = useAsyncData(
  () => notificationDeliveriesApi.list({ pageSize: 20 }),
  { list: [] as NotificationDelivery[], total: 0 },
)

const DELIVERY_STATUS: Record<string, { label: string; tone: StatusTone }> = {
  SUCCESS: { label: '成功', tone: 'done' },
  FAILED: { label: '失败', tone: 'delay' },
  SKIPPED: { label: '已跳过', tone: 'warning' },
  NOT_IMPLEMENTED: { label: '未接入', tone: 'neutral' },
}

function deliveryStatus(status: string): { label: string; tone: StatusTone } {
  return DELIVERY_STATUS[String(status ?? '').toUpperCase()] ?? { label: status, tone: 'neutral' }
}
const channelForm = reactive({
  enabled: false,
  provider: '',
  remark: '',
  config: {} as Record<string, string>,
})

const channelFields = computed(() =>
  editingChannel.value ? CHANNEL_FIELDS[editingChannel.value.code] ?? [] : [],
)

function openChannel(channel: NotificationChannel): void {
  editingChannel.value = channel
  channelError.value = ''
  channelForm.enabled = channel.enabled
  channelForm.provider = channel.provider ?? ''
  channelForm.remark = channel.remark ?? ''
  const config: Record<string, string> = {}
  ;(CHANNEL_FIELDS[channel.code] ?? []).forEach((field) => {
    config[field.key] = String(channel.config?.[field.key] ?? '')
  })
  channelForm.config = config
}

async function saveChannel(): Promise<void> {
  const target = editingChannel.value
  if (!target) return
  channelSaving.value = true
  channelError.value = ''
  try {
    const missing = (target.required ?? []).filter(
      (field) => String(channelForm.config[field] ?? '').trim() === '',
    )
    await notificationChannelsApi.update(target.code, {
      enabled: channelForm.enabled,
      provider: channelForm.provider || null,
      remark: channelForm.remark || null,
      config: channelForm.config,
    })
    store.notify(
      missing.length
        ? `「${target.name}」已保存，但 ${missing.length} 个必填项仍为空`
        : `「${target.name}」通道配置已保存`,
      missing.length ? 'warning' : 'success',
    )
    editingChannel.value = null
    await channels.reload()
  } catch (err) {
    channelError.value = errorMessage(err)
  } finally {
    channelSaving.value = false
  }
}

/* ------------------------------------------------------------------ 免打扰 */
const quietSaving = ref(false)

async function saveQuiet(): Promise<void> {
  quietSaving.value = true
  try {
    const current = quiet.data.value
    await notificationSettingApi.update({
      enabled: current.enabled,
      startTime: current.startTime,
      endTime: current.endTime,
      channels: current.channels,
    })
    store.notify('免打扰设置已保存', 'success')
    await quiet.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    quietSaving.value = false
  }
}

const events = computed(() => {
  const seen: string[] = []
  rules.data.value.list.forEach((rule) => {
    if (!seen.includes(rule.event)) seen.push(rule.event)
  })
  return seen
})

function ruleAt(event: string, channel: string): NotificationRule | undefined {
  return rules.data.value.list.find((rule) => rule.event === event && rule.channel === channel)
}

function channelEnabled(channel: string): number {
  return rules.data.value.list.filter((rule) => rule.channel === channel && rule.enabled).length
}

const enabledTotal = computed(() => rules.data.value.list.filter((rule) => rule.enabled).length)

const toggling = ref<number | null>(null)

async function toggleRule(event: string, channel: string): Promise<void> {
  const rule = ruleAt(event, channel)
  if (!rule) {
    store.notify('该组合暂无通知规则，可在后端补充种子数据', 'warning')
    return
  }
  toggling.value = rule.id
  try {
    await notificationRulesApi.update(rule.id, { enabled: !rule.enabled })
    rule.enabled = !rule.enabled
    store.notify(`「${eventLabel(rule.event)} · ${channelLabel(rule.channel)}」已${rule.enabled ? '开启' : '关闭'}`, 'success')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    toggling.value = null
  }
}

/* ------------------------------------------------------------------ 接收对象 */
const editing = ref<NotificationRule | null>(null)
const saving = ref(false)
const formError = ref('')
const form = reactive({
  code: '',
  name: '',
  roles: '',
  users: '',
  template: '',
  remark: '',
})

function openEdit(rule: NotificationRule): void {
  editing.value = rule
  formError.value = ''
  form.code = rule.code
  form.name = rule.name
  form.roles = (rule.receivers?.roles ?? []).join(', ')
  form.users = (rule.receivers?.users ?? []).join(', ')
  form.template = rule.template ?? ''
  form.remark = rule.remark ?? ''
}

async function save(): Promise<void> {
  const target = editing.value
  if (!target) return
  saving.value = true
  formError.value = ''
  const receivers = {
    roles: form.roles
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean),
    users: form.users
      .split(',')
      .map((item) => Number(item.trim()))
      .filter((item) => !Number.isNaN(item) && item > 0),
  }
  try {
    await notificationRulesApi.update(target.id, {
      code: target.code,
      name: form.name.trim() || target.name,
      receivers,
      template: form.template || null,
      remark: form.remark || null,
    })
    store.notify('通知规则已保存', 'success')
    editing.value = null
    await rules.reload()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 站内信 */
async function markRead(row: Record<string, unknown>): Promise<void> {
  try {
    await notificationsApi.markRead([Number(row.id)])
    store.notify('已标为已读', 'success')
    await Promise.all([inbox.reload(), unread.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function markAllRead(): Promise<void> {
  const unreadRows = inbox.data.value.list.filter((row) => !Number(row.isRead)).map((row) => row.id)
  if (unreadRows.length === 0) {
    store.notify('没有未读消息', 'info')
    return
  }
  try {
    await notificationsApi.markRead(unreadRows)
    store.notify(`已标记 ${unreadRows.length} 条为已读`, 'success')
    await Promise.all([inbox.reload(), unread.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

const inboxOpen = ref(false)

const inboxColumns: TableColumn[] = [
  { key: 'title', title: '标题', primary: true, minWidth: 220 },
  { key: 'category', title: '分类', width: 110 },
  { key: 'level', title: '级别', width: 90 },
  { key: 'isRead', title: '状态', width: 90 },
  { key: 'createdAt', title: '时间', width: 150 },
  { key: 'ops', title: '', width: 100, align: 'right' },
]

const levelTone = (level: string): 'delay' | 'warning' | 'neutral' => {
  if (level === 'ERROR' || level === 'URGENT') return 'delay'
  if (level === 'WARN' || level === 'WARNING') return 'warning'
  return 'neutral'
}

/** 站内信保留天数取自 INBOX 通道配置。 */
const inboxRetention = computed(() => {
  const row = channels.data.value.list.find((item) => item.code === 'INBOX')
  const days = row?.config?.retentionDays
  return days ? `${days} 天` : '未设置'
})

function reloadAll(): void {
  void rules.reload()
  void inbox.reload()
  void unread.reload()
  void channels.reload()
  void quiet.reload()
}

onMounted(reloadAll)
</script>

<template>
  <CfgLayout
    page-id="SYS-06"
    :loading="rules.loading.value || inbox.loading.value"
    :error="rules.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <AppTag tone="done">{{ enabledTotal }} 条规则启用</AppTag>
      <AppTag :tone="unread.data.value.count ? 'warning' : 'neutral'">
        {{ unread.data.value.count }} 条未读
      </AppTag>
      <span class="cfg-muted">事件 × 通道 决定「什么情况下、通过什么方式、通知谁」。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="secondary" icon="inbox" @click="inboxOpen = true">
        站内信（{{ unread.data.value.count }}）
      </CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">通道状态</div>
      <div class="cfg-panel__body">
        <div class="cfg-stats">
          <div v-for="channel in CHANNELS" :key="channel" class="cfg-stat">
            <div class="cfg-stat__head">
              <span class="cfg-stat__icon"><CfgIcon name="inbox" :size="15" /></span>
              <span class="cfg-stat__label">{{ CHANNEL_LABELS[channel] }}</span>
            </div>
            <span class="cfg-stat__value">{{ channelEnabled(channel) }}</span>
            <AppTag :tone="channelEnabled(channel) ? 'done' : 'idle'" size="sm">
              {{ channelEnabled(channel) ? '已启用规则' : '未启用' }}
            </AppTag>
          </div>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        通知矩阵
        <span class="cfg-muted">点击开关即时保存；点击行尾齿轮配置接收对象</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <div v-if="events.length === 0" class="cfg-empty">还没有通知规则</div>
        <div v-else class="sys-matrix__wrap">
          <table class="sys-matrix">
            <thead>
              <tr>
                <th style="text-align: left">业务事件</th>
                <th v-for="channel in CHANNELS" :key="channel">{{ CHANNEL_LABELS[channel] }}</th>
                <th>接收对象</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="event in events" :key="event">
                <th scope="row" style="text-align: left; font-weight: 600">
                  {{ eventLabel(event) }}
                  <div class="cfg-muted cfg-mono" style="font-size: var(--fs-10)">{{ event }}</div>
                </th>
                <td v-for="channel in CHANNELS" :key="`${event}:${channel}`">
                  <button
                    v-if="ruleAt(event, channel)"
                    type="button"
                    class="sys-switch"
                    :class="{ 'is-on': ruleAt(event, channel)?.enabled }"
                    :disabled="toggling === ruleAt(event, channel)?.id"
                    :aria-label="`${eventLabel(event)} ${channelLabel(channel)}`"
                    :data-rule="ruleAt(event, channel)?.code"
                    @click="toggleRule(event, channel)"
                  />
                  <span v-else class="cfg-muted">—</span>
                </td>
                <td>
                  <div class="cfg-inline" style="justify-content: center; gap: 4px">
                    <span
                      v-for="rule in rules.data.value.list.filter((item) => item.event === event)"
                      :key="`edit-${rule.id}`"
                    >
                      <CfgAction tone="neutral" icon="sliders" @click="openEdit(rule)">
                        {{ channelLabel(rule.channel) }}
                      </CfgAction>
                    </span>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        规则明细
        <span class="cfg-muted">{{ rules.data.value.total }} 条</span>
        <div class="cfg-inline" style="margin-left: auto">
          <CfgButton variant="ghost" size="sm" icon="refresh" @click="rules.reload()">刷新</CfgButton>
        </div>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <div class="cfg-stack">
          <div v-for="rule in rules.data.value.list" :key="rule.id" class="cfg-row">
            <span class="cfg-inline" style="gap: 8px">
              <span class="cfg-mono" style="font-size: var(--fs-12)">{{ rule.code }}</span>
              <span>{{ eventLabel(rule.event) }}</span>
              <AppTag tone="neutral" size="sm">{{ channelLabel(rule.channel) }}</AppTag>
            </span>
            <span class="cfg-inline" style="gap: 8px">
              <span class="cfg-muted" style="font-size: var(--fs-12)">
                角色 {{ (rule.receivers?.roles ?? []).join('/') || '默认' }} ·
                用户 {{ (rule.receivers?.users ?? []).join('/') || '默认' }}
              </span>
              <AppTag :tone="rule.enabled ? 'done' : 'idle'" size="sm" dot>
                {{ rule.enabled ? '启用' : '停用' }}
              </AppTag>
              <CfgAction tone="brand" icon="edit" @click="openEdit(rule)">配置</CfgAction>
            </span>
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">站内信</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>未读</span>
            <AppTag :tone="unread.data.value.count ? 'warning' : 'done'">{{ unread.data.value.count }}</AppTag>
          </div>
          <div class="cfg-row">
            <span>保留</span>
            <span class="cfg-muted">{{ inboxRetention }}</span>
          </div>
          <div class="cfg-inline" style="margin-top: var(--sp-2)">
            <CfgButton variant="primary" size="sm" block icon="inbox" @click="inboxOpen = true">打开收件箱</CfgButton>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          通道配置
          <span class="cfg-muted">企业微信需绑定应用 / 短信按条计费 / 邮件需配置 SMTP</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="channels.data.value.list.length === 0" class="cfg-empty">暂无通道</div>
          <div v-for="channel in channels.data.value.list" :key="channel.code" class="sys-channel">
            <div class="sys-channel__head">
              <span class="sys-channel__name">{{ channelLabel(channel.code) }}</span>
              <AppTag :tone="channel.configured ? 'done' : 'warning'" size="sm" dot>
                {{ channel.configured ? '已配置' : '待配置' }}
              </AppTag>
            </div>
            <div class="sys-channel__meta">
              {{ channel.provider || '未选择服务商' }} · {{ channel.enabled ? '通道已启用' : '通道已停用' }}
            </div>
            <div class="cfg-inline" style="justify-content: space-between; margin-top: var(--sp-1)">
              <button
                type="button"
                class="sys-switch"
                :class="{ 'is-on': channel.enabled }"
                :aria-label="`启用 ${channelLabel(channel.code)}`"
                :data-channel="channel.code"
                :disabled="savingChannel === channel.code"
                @click="toggleChannel(channel)"
              />
              <div class="cfg-inline">
                <CfgAction
                  v-if="channel.code !== 'INBOX'"
                  icon="power"
                  :disabled="testingChannel === channel.code"
                  @click="testChannel(channel.code)"
                >{{ testingChannel === channel.code ? '发送中…' : '发送测试' }}</CfgAction>
                <CfgAction tone="brand" icon="sliders" @click="openChannel(channel)">配置</CfgAction>
              </div>
            </div>
            <div
              v-if="channelTestText[channel.code]"
              class="sys-channel__test"
              :data-test-channel="channel.code"
            >
              {{ channelTestText[channel.code] }}
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          投递日志
          <span class="cfg-muted">企业微信 / 短信 / 邮件的每次外发与跳过都会记账</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="!deliveries.data.value.list.length" class="cfg-empty">暂无投递记录</div>
          <div v-else class="sys-deliveries">
            <div
              v-for="row in deliveries.data.value.list"
              :key="row.id"
              class="sys-delivery"
              :data-delivery-id="row.id"
            >
              <span class="sys-delivery__time">{{ formatDateTime(row.createdAt) }}</span>
              <AppTag :tone="deliveryStatus(row.status).tone" size="sm">
                {{ deliveryStatus(row.status).label }}
              </AppTag>
              <span class="sys-delivery__channel">{{ channelLabel(row.channel) }}</span>
              <span class="sys-delivery__event">{{ row.eventName || row.event }}</span>
              <span class="sys-delivery__title" :title="row.title">{{ row.title }}</span>
              <span v-if="row.error" class="sys-delivery__error" :title="row.error">{{ row.error }}</span>
            </div>
          </div>
          <div class="cfg-inline" style="margin-top: var(--sp-2)">
            <CfgButton size="sm" variant="ghost" icon="refresh" @click="deliveries.reload()">刷新日志</CfgButton>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">免打扰</div>
        <div class="cfg-panel__body">
          <label class="cfg-check">
            <input v-model="quiet.data.value.enabled" type="checkbox" />
            <span>启用免打扰时段</span>
          </label>
          <div class="cfg-inline" style="margin-top: var(--sp-2)">
            <CfgField label="开始">
              <input v-model="quiet.data.value.startTime" class="cfg-input" type="time" :disabled="!quiet.data.value.enabled" />
            </CfgField>
            <CfgField label="结束">
              <input v-model="quiet.data.value.endTime" class="cfg-input" type="time" :disabled="!quiet.data.value.enabled" />
            </CfgField>
          </div>
          <div class="cfg-stack" style="gap: 4px; margin-top: var(--sp-2)">
            <span class="cfg-muted" style="font-size: var(--fs-12)">时段内仍放行的通道</span>
            <label v-for="code in CHANNELS" :key="`quiet-${code}`" class="cfg-check">
              <input
                v-model="quiet.data.value.channels"
                type="checkbox"
                :value="code"
                :disabled="!quiet.data.value.enabled"
              />
              <span>{{ channelLabel(code) }}</span>
            </label>
          </div>
          <div class="cfg-muted" style="margin-top: var(--sp-1); font-size: var(--fs-12)">
            {{ quiet.data.value.enabled
              ? `${quiet.data.value.startTime} - ${quiet.data.value.endTime} 期间仅发送勾选的通道`
              : '当前不限制发送时段' }}
          </div>
          <div class="cfg-inline" style="margin-top: var(--sp-2)">
            <CfgButton variant="primary" size="sm" block icon="save" :loading="quietSaving" @click="saveQuiet">
              保存免打扰
            </CfgButton>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="Boolean(editing)"
    :title="editing ? `配置通知 · ${editing.code}` : '配置通知'"
    :width="560"
    confirm-text="保存"
    :loading="saving"
    @close="editing = null"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div class="cfg-row">
        <span>业务事件</span>
        <AppTag tone="neutral">{{ editing ? eventLabel(editing.event) : '-' }}</AppTag>
      </div>
      <div class="cfg-row">
        <span>发送通道</span>
        <AppTag tone="running">{{ editing ? channelLabel(editing.channel) : '-' }}</AppTag>
      </div>
      <CfgField label="规则名称" required>
        <input v-model="form.name" class="cfg-input" />
      </CfgField>
      <CfgField label="接收角色" hint="角色编码，逗号分隔，如 R1, R2">
        <input v-model="form.roles" class="cfg-input" placeholder="R1" />
      </CfgField>
      <CfgField label="接收用户 ID" hint="用户主键，逗号分隔">
        <input v-model="form.users" class="cfg-input" placeholder="1, 2" />
      </CfgField>
      <CfgField label="消息模板" hint="支持 {orderNo} {taskName} 等占位符">
        <textarea v-model="form.template" class="cfg-textarea cfg-textarea--mono" rows="3" />
      </CfgField>
      <CfgField label="备注">
        <input v-model="form.remark" class="cfg-input" placeholder="选填" />
      </CfgField>
      <div v-if="formError" class="cfg-field__error">{{ formError }}</div>
    </div>
  </AppModal>

  <AppModal
    :open="Boolean(editingChannel)"
    :title="editingChannel ? `通道配置 · ${channelLabel(editingChannel.code)}` : '通道配置'"
    :width="560"
    confirm-text="保存"
    :loading="channelSaving"
    @close="editingChannel = null"
    @confirm="saveChannel"
  >
    <div v-if="editingChannel" class="cfg-stack">
      <div class="cfg-row">
        <span>通道编码</span>
        <span class="cfg-mono" style="font-size: var(--fs-12)">{{ editingChannel.code }}</span>
      </div>
      <div class="cfg-row">
        <span>配置状态</span>
        <AppTag :tone="editingChannel.configured ? 'done' : 'warning'" size="sm" dot>
          {{ editingChannel.configured ? '已配置' : '待配置' }}
        </AppTag>
      </div>
      <label class="cfg-check">
        <input v-model="channelForm.enabled" type="checkbox" />
        <span>启用该通道</span>
      </label>
      <CfgField label="服务商">
        <input v-model="channelForm.provider" class="cfg-input" placeholder="如：阿里云短信 / SMTP" />
      </CfgField>
      <CfgField
        v-for="field in channelFields"
        :key="field.key"
        :label="field.label"
        :required="editingChannel.required.includes(field.key)"
        :hint="field.hint"
      >
        <select v-if="field.options" v-model="channelForm.config[field.key]" class="cfg-select">
          <option v-for="option in field.options" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
        <input
          v-else
          v-model="channelForm.config[field.key]"
          class="cfg-input"
          :type="field.secret ? 'password' : 'text'"
          :placeholder="field.placeholder"
          autocomplete="off"
        />
      </CfgField>
      <CfgField label="备注">
        <input v-model="channelForm.remark" class="cfg-input" placeholder="选填" />
      </CfgField>
      <div v-if="channelError" class="cfg-field__error">{{ channelError }}</div>
    </div>
  </AppModal>

  <AppDrawer
    :open="inboxOpen"
    title="站内信收件箱"
    :width="640"
    @close="inboxOpen = false"
  >
    <div class="cfg-inline" style="justify-content: flex-end; margin-bottom: var(--sp-2)">
      <CfgButton variant="secondary" size="sm" icon="check" @click="markAllRead">全部标为已读</CfgButton>
    </div>
    <AppTable
      :rows="inbox.data.value.list as unknown as Record<string, unknown>[]"
      :columns="inboxColumns"
      row-key="id"
      :loading="inbox.loading.value"
      :show-index="false"
      testid="sys-06-inbox-table"
      :empty="{ type: 'default', title: '收件箱为空', description: '系统通知会出现在这里' }"
    >
      <template #cell-title="{ row }">
        <div class="cfg-stack" style="gap: 0">
          <span style="font-weight: 600">{{ row.title }}</span>
          <span class="cfg-muted" style="font-size: var(--fs-12)">{{ row.content ?? '' }}</span>
        </div>
      </template>
      <template #cell-category="{ value }">
        <span class="cfg-mono" style="font-size: var(--fs-12)">{{ value }}</span>
      </template>
      <template #cell-level="{ value }">
        <AppTag :tone="levelTone(String(value))" size="sm">{{ value }}</AppTag>
      </template>
      <template #cell-isRead="{ value }">
        <AppTag :tone="Number(value) ? 'idle' : 'warning'" size="sm" dot>
          {{ Number(value) ? '已读' : '未读' }}
        </AppTag>
      </template>
      <template #cell-createdAt="{ value }">
        <span class="cfg-muted" style="font-size: var(--fs-12)">{{ formatDateTime(value) }}</span>
      </template>
      <template #cell-ops="{ row }">
        <CfgAction v-if="!Number(row.isRead)" tone="brand" icon="check" @click.stop="markRead(row)">已读</CfgAction>
        <span v-else class="cfg-muted">—</span>
      </template>
    </AppTable>
    <template #footer>
      <CfgButton variant="ghost" @click="inboxOpen = false">关闭</CfgButton>
    </template>
  </AppDrawer>
</template>
