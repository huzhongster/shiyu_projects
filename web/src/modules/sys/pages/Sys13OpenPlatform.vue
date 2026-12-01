<script setup lang="ts">
/**
 * SYS-13 开放平台（IF-21 开放接口 + IF-22 Webhook 订阅）。
 *
 * 页面分四块：
 * 1. **应用**：appKey / 权限范围 / 限流 / IP 白名单。密钥密文永不回传，明文只在
 *    「新建」与「轮换」时出现一次，弹窗要求用户立即保存，关掉就再也拿不到；
 * 2. **Webhook 订阅**：六类业务事件（订单确认 / 工单完工 / 质检不合格 / 库存预警 /
 *    交期延误 / 投诉受理），支持自定义请求头与测试发送；
 * 3. **投递记录**：至少一次投递 + 指数退避 + 死信；可人工重放、死信重排、手动
 *    触发一次扫描（不用等定时任务）；
 * 4. **协议说明**：签名算法与请求头由后端 `meta` 下发，前端只做展示，避免文档与
 *    实现漂移。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useAppStore } from '@/app/store'
import { formatDateTime } from '@/services/inventoryApi'
import { openPlatformApi } from '@/services/openPlatformApi'
import type {
  DeliveryRow,
  OpenAppRow,
  OpenMeta,
  WebhookRow,
  WebhookStats,
} from '@/services/openPlatformApi'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import type { TableColumn } from '@/types/ui'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

type TabKey = 'apps' | 'webhooks' | 'deliveries' | 'protocol'

const TAB_LABEL: Record<TabKey, string> = {
  apps: '应用管理',
  webhooks: 'Webhook 订阅',
  deliveries: '投递记录',
  protocol: '协议说明',
}

const tab = ref<TabKey>('apps')

/* --------------------------------------------------------------- 能力声明 */
const EMPTY_META: OpenMeta = {
  enabled: false,
  scopes: [],
  events: [],
  tokenTtlSeconds: 0,
  clockSkewSeconds: 0,
  defaultRateLimitPerHour: 0,
  signature: '',
  headers: {},
  webhook: undefined,
}
const meta = useAsyncData<OpenMeta>(() => openPlatformApi.meta(), EMPTY_META)

const EMPTY_STATS: WebhookStats = {
  PENDING: 0,
  SUCCESS: 0,
  FAILED: 0,
  DEAD: 0,
  pending: 0,
  success: 0,
  failed: 0,
  dead: 0,
  total: 0,
  enabled: false,
  events: [],
}
const stats = useAsyncData<WebhookStats>(() => openPlatformApi.stats(), EMPTY_STATS)

const scopeName = computed(() => {
  const map = new Map<string, string>()
  for (const item of meta.data.value.scopes) map.set(item.code, item.name)
  return map
})

const webhookMeta = computed(() => meta.data.value.webhook ?? null)

/* ------------------------------------------------------------------- 应用 */
const appPage = ref(1)
const appPageSize = ref(10)
const appFilter = ref('')
const apps = useAsyncData(
  () =>
    openPlatformApi.apps({
      page: appPage.value,
      pageSize: appPageSize.value,
      keyword: appFilter.value.trim() || undefined,
    }),
  { list: [] as OpenAppRow[], total: 0, page: 1, pageSize: 10, totalPages: 0 },
)

const activeAppCount = computed(
  () => apps.data.value.list.filter((row) => row.status === 'ACTIVE').length,
)

const APP_COLUMNS: TableColumn[] = [
  { key: 'appName', title: '应用名称', minWidth: 150 },
  { key: 'appKey', title: 'appKey', minWidth: 170 },
  { key: 'scopes', title: '权限范围', minWidth: 200 },
  { key: 'status', title: '状态', width: 88 },
  { key: 'rateLimitPerHour', title: '限流', width: 100, align: 'right' },
  { key: 'secretHint', title: '密钥', width: 130 },
  { key: 'lastUsedAt', title: '最近调用', minWidth: 150 },
  { key: 'ops', title: '操作', width: 220, align: 'right' },
]

const appDrawer = reactive({ open: false, id: 0, saving: false })
const appForm = reactive({
  appName: '',
  scopes: [] as string[],
  rateLimitPerHour: 1000,
  ipWhitelist: '',
  contact: '',
  note: '',
})

/** 一次性密钥弹窗：只在新建 / 轮换后出现 */
const secretModal = reactive({
  open: false,
  appKey: '',
  appSecret: '',
  appName: '',
})

function scopesOf(row: OpenAppRow): string[] {
  if (row.scopeList?.length) return row.scopeList
  const raw = String(row.scopes ?? '').trim()
  if (!raw) return []
  return raw
    .replace(/;/g, ',')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

function scopeText(row: OpenAppRow): string {
  const list = scopesOf(row)
  if (!list.length) return '未授权'
  if (list.includes('*')) return '全部权限'
  return list.map((code) => scopeName.value.get(code) ?? code).join('、')
}

function openAppDrawer(row?: OpenAppRow): void {
  appDrawer.open = true
  appDrawer.id = row?.id ?? 0
  appForm.appName = row?.appName ?? ''
  appForm.scopes = row ? scopesOf(row) : ['*']
  appForm.rateLimitPerHour = row?.rateLimitPerHour ?? meta.data.value.defaultRateLimitPerHour
  appForm.ipWhitelist = row?.ipWhitelist ?? ''
  appForm.contact = row?.contact ?? ''
  appForm.note = row?.note ?? ''
}

function toggleScope(code: string): void {
  const index = appForm.scopes.indexOf(code)
  if (index >= 0) {
    appForm.scopes.splice(index, 1)
  } else if (code === '*') {
    appForm.scopes = ['*']
  } else {
    appForm.scopes = appForm.scopes.filter((item) => item !== '*')
    appForm.scopes.push(code)
  }
}

async function saveApp(): Promise<void> {
  if (!appForm.appName.trim()) {
    store.notify('请填写应用名称', 'warning')
    return
  }
  if (!appForm.scopes.length) {
    store.notify('请至少勾选一个权限范围', 'warning')
    return
  }
  appDrawer.saving = true
  try {
    const body = {
      appName: appForm.appName.trim(),
      scopes: appForm.scopes,
      rateLimitPerHour: Number(appForm.rateLimitPerHour) || 0,
      ipWhitelist: appForm.ipWhitelist.trim(),
      contact: appForm.contact.trim(),
      note: appForm.note.trim(),
    }
    const result = appDrawer.id
      ? await openPlatformApi.updateApp(appDrawer.id, body)
      : await openPlatformApi.createApp(body)
    appDrawer.open = false
    await apps.reload()
    if (result.appSecret) {
      secretModal.open = true
      secretModal.appKey = result.appKey
      secretModal.appSecret = result.appSecret
      secretModal.appName = result.appName
    } else {
      store.notify('应用已保存', 'success')
    }
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    appDrawer.saving = false
  }
}

async function rotateSecret(row: OpenAppRow): Promise<void> {
  if (!window.confirm(`轮换后旧密钥立即失效，${row.appName} 的既有集成需要同步更新。继续？`)) {
    return
  }
  try {
    const result = await openPlatformApi.rotateSecret(row.id)
    if (result.appSecret) {
      secretModal.open = true
      secretModal.appKey = result.appKey
      secretModal.appSecret = result.appSecret
      secretModal.appName = result.appName
    }
    await apps.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function toggleApp(row: OpenAppRow): Promise<void> {
  const next = row.status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE'
  try {
    await openPlatformApi.updateApp(row.id, { status: next })
    store.notify(`「${row.appName}」已${next === 'ACTIVE' ? '启用' : '停用'}`, 'success')
    await apps.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function removeApp(row: OpenAppRow): Promise<void> {
  if (!window.confirm(`删除应用「${row.appName}」后，其令牌立即失效。继续？`)) return
  try {
    await openPlatformApi.deleteApp(row.id)
    store.notify('应用已删除', 'success')
    await apps.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function copyText(text: string, label: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    store.notify(`${label}已复制`, 'success')
  } catch {
    store.notify('浏览器拒绝了剪贴板访问，请手动选中复制', 'warning')
  }
}

/* ---------------------------------------------------------------- Webhook */
const hookPage = ref(1)
const hookPageSize = ref(10)
const webhooks = useAsyncData(
  () =>
    openPlatformApi.webhooks({
      page: hookPage.value,
      pageSize: hookPageSize.value,
    }),
  { list: [] as WebhookRow[], total: 0, page: 1, pageSize: 10, totalPages: 0 },
)

const HOOK_COLUMNS: TableColumn[] = [
  { key: 'code', title: '编码', width: 120 },
  { key: 'name', title: '名称', minWidth: 140 },
  { key: 'url', title: '回调地址', minWidth: 240 },
  { key: 'events', title: '订阅事件', minWidth: 200 },
  { key: 'enabled', title: '状态', width: 88 },
  { key: 'failStreak', title: '连续失败', width: 96, align: 'right' },
  { key: 'lastSuccessAt', title: '最近成功', minWidth: 150 },
  { key: 'ops', title: '操作', width: 190, align: 'right' },
]

const hookDrawer = reactive({ open: false, id: 0, saving: false, testing: 0 })
const hookForm = reactive({
  code: '',
  name: '',
  url: '',
  secret: '',
  events: [] as string[],
  headerText: '',
  enabled: true,
})

const eventName = computed(() => {
  const map = new Map<string, string>()
  for (const item of stats.data.value.events) map.set(item.code, item.name)
  for (const item of meta.data.value.events) map.set(item.code, item.name)
  return map
})

const EVENT_OPTIONS = computed(() => {
  const list = stats.data.value.events.length
    ? stats.data.value.events
    : meta.data.value.events
  return list
})

function eventsText(row: WebhookRow): string {
  const list = row.events ?? []
  if (!list.length) return '全部事件'
  return list.map((code) => eventName.value.get(code) ?? code).join('、')
}

function openHookDrawer(row?: WebhookRow): void {
  hookDrawer.open = true
  hookDrawer.id = row?.id ?? 0
  hookForm.code = row?.code ?? ''
  hookForm.name = row?.name ?? ''
  hookForm.url = row?.url ?? ''
  hookForm.secret = ''
  hookForm.events = [...(row?.events ?? [])]
  hookForm.enabled = row ? Boolean(row.enabled) : true
  hookForm.headerText = row?.headers
    ? Object.entries(row.headers)
        .map(([key, value]) => `${key}: ${value}`)
        .join('\n')
    : ''
}

function toggleHookEvent(code: string): void {
  const index = hookForm.events.indexOf(code)
  if (index >= 0) hookForm.events.splice(index, 1)
  else hookForm.events.push(code)
}

/** `X-Token: abc` 每行一条 → 对象；格式不对直接拦下来，别发给后端猜 */
function parseHeaders(text: string): Record<string, string> | null {
  const result: Record<string, string> = {}
  for (const line of text.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed) continue
    const index = trimmed.indexOf(':')
    if (index <= 0) return null
    result[trimmed.slice(0, index).trim()] = trimmed.slice(index + 1).trim()
  }
  return result
}

async function saveHook(): Promise<void> {
  if (!hookForm.name.trim()) {
    store.notify('请填写订阅名称', 'warning')
    return
  }
  if (!/^https?:\/\//.test(hookForm.url.trim())) {
    store.notify('回调地址必须以 http:// 或 https:// 开头', 'warning')
    return
  }
  const headers = parseHeaders(hookForm.headerText)
  if (headers === null) {
    store.notify('自定义请求头格式应为「X-Token: 值」，一行一个', 'warning')
    return
  }
  hookDrawer.saving = true
  try {
    const body = {
      code: hookForm.code.trim() || undefined,
      name: hookForm.name.trim(),
      url: hookForm.url.trim(),
      secret: hookForm.secret.trim() || undefined,
      events: hookForm.events,
      headers,
      enabled: hookForm.enabled,
    }
    if (hookDrawer.id) await openPlatformApi.updateWebhook(hookDrawer.id, body)
    else await openPlatformApi.createWebhook(body)
    hookDrawer.open = false
    store.notify('订阅已保存', 'success')
    await Promise.all([webhooks.reload(), stats.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    hookDrawer.saving = false
  }
}

async function testHook(row: WebhookRow): Promise<void> {
  hookDrawer.testing = row.id
  try {
    const result = await openPlatformApi.testWebhook(row.id)
    if (result.ok) {
      store.notify(`测试发送成功（HTTP ${result.statusCode ?? 200}）`, 'success')
    } else {
      store.notify(`测试发送失败：${result.error ?? '无响应'}`, 'error')
    }
    await Promise.all([webhooks.reload(), deliveries.reload(), stats.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    hookDrawer.testing = 0
  }
}

async function removeHook(row: WebhookRow): Promise<void> {
  if (!window.confirm(`删除订阅「${row.name}」后不再推送相关事件。继续？`)) return
  try {
    await openPlatformApi.deleteWebhook(row.id)
    store.notify('订阅已删除', 'success')
    await webhooks.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/* --------------------------------------------------------------- 投递记录 */
const deliveryPage = ref(1)
const deliveryPageSize = ref(10)
const deliveryStatus = ref('')
const deliveryEvent = ref('')
const acting = ref('')

const deliveries = useAsyncData(
  () =>
    openPlatformApi.deliveries({
      page: deliveryPage.value,
      pageSize: deliveryPageSize.value,
      status: deliveryStatus.value || undefined,
      eventType: deliveryEvent.value || undefined,
    }),
  { list: [] as DeliveryRow[], total: 0, page: 1, pageSize: 10, totalPages: 0 },
)

const DELIVERY_COLUMNS: TableColumn[] = [
  { key: 'eventType', title: '事件', minWidth: 150 },
  { key: 'eventId', title: '事件 ID', minWidth: 180 },
  { key: 'status', title: '状态', width: 92 },
  { key: 'attempts', title: '尝试', width: 72, align: 'right' },
  { key: 'lastStatusCode', title: 'HTTP', width: 80, align: 'right' },
  { key: 'endpointUrl', title: '回调地址', minWidth: 200 },
  { key: 'lastError', title: '错误', minWidth: 180 },
  { key: 'createdAt', title: '创建时间', minWidth: 150 },
  { key: 'ops', title: '操作', width: 88, align: 'right' },
]

const DELIVERY_STATUS_LABEL: Record<string, string> = {
  PENDING: '待投递',
  SUCCESS: '成功',
  FAILED: '失败重试',
  DEAD: '死信',
}

const DELIVERY_STATUS_TONE: Record<string, 'idle' | 'done' | 'warning' | 'delay'> = {
  PENDING: 'idle',
  SUCCESS: 'done',
  FAILED: 'warning',
  DEAD: 'delay',
}

async function replay(row: DeliveryRow): Promise<void> {
  try {
    await openPlatformApi.replayDelivery(row.id)
    store.notify('已重放，稍后自动投递', 'success')
    await Promise.all([deliveries.reload(), stats.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function retryDead(): Promise<void> {
  acting.value = 'retry'
  try {
    const result = await openPlatformApi.retryDead()
    store.notify(`已重新排队 ${result.requeued} 条死信`, 'success')
    await Promise.all([deliveries.reload(), stats.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = ''
  }
}

async function dispatchNow(): Promise<void> {
  acting.value = 'dispatch'
  try {
    const result = await openPlatformApi.dispatch(50)
    store.notify(`本轮投递完成：${JSON.stringify(result)}`, 'success')
    await Promise.all([deliveries.reload(), stats.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    acting.value = ''
  }
}

/* --------------------------------------------------------------- 协议说明 */
const sampleCurl = computed(() => {
  const signature = meta.data.value.signature || 'HMAC-SHA256(secret, ...)'
  return [
    '# 1) 换令牌（Bearer 方式），scope=OPEN，有效期 '
      + `${Math.round(meta.data.value.tokenTtlSeconds / 3600)} 小时`,
    'curl -X POST "$BASE/open/v1/auth/token" \\',
    '  -H "Content-Type: application/json" \\',
    '  -d \'{"appKey":"AK-XXXX","appSecret":"<密钥>"}\'',
    '',
    '# 2) 调用业务接口',
    'curl "$BASE/open/v1/work-orders" -H "Authorization: Bearer <token>"',
    '',
    '# 3) 自签名（HMAC）方式，无需换令牌',
    `# 签名串：${signature}`,
    'curl "$BASE/open/v1/work-orders" \\',
    '  -H "X-Api-Key: AK-XXXX" \\',
    '  -H "X-Timestamp: 1710000000" \\',
    '  -H "X-Nonce: 8f3c1a72" \\',
    '  -H "X-Signature: <hex>"',
  ].join('\n')
})

function applyAppFilter(): void {
  appPage.value = 1
  void apps.reload()
}

function applyDeliveryFilter(): void {
  deliveryPage.value = 1
  void deliveries.reload()
}

async function reloadAll(): Promise<void> {
  await Promise.all([
    meta.reload(),
    stats.reload(),
    apps.reload(),
    webhooks.reload(),
    deliveries.reload(),
  ])
}

onMounted(async () => {
  await reloadAll()
})
</script>

<template>
  <CfgLayout
    page-id="SYS-13"
    :loading="meta.loading.value && !meta.data.value.scopes.length"
    :error="meta.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <div class="sys-open__kpi">
        <div class="sys-open__kpi-item">
          <span class="sys-open__kpi-label">应用</span>
          <span class="sys-open__kpi-value">{{ apps.data.value.total }}</span>
        </div>
        <div class="sys-open__kpi-item">
          <span class="sys-open__kpi-label">本页启用</span>
          <span class="sys-open__kpi-value">{{ activeAppCount }}</span>
        </div>
        <div class="sys-open__kpi-item">
          <span class="sys-open__kpi-label">待投递</span>
          <span class="sys-open__kpi-value">{{ stats.data.value.PENDING }}</span>
        </div>
        <div class="sys-open__kpi-item sys-open__kpi-item--warn">
          <span class="sys-open__kpi-label">死信</span>
          <span class="sys-open__kpi-value">{{ stats.data.value.DEAD }}</span>
        </div>
        <div class="sys-open__kpi-item">
          <span class="sys-open__kpi-label">订阅端点</span>
          <span class="sys-open__kpi-value">{{ webhooks.data.value.total }}</span>
        </div>
      </div>
      <span class="cfg-muted">
        开放接口{{ meta.data.value.enabled ? '已启用' : '未启用（需配置 OPEN_API_ENABLED=true）' }}
        · Webhook{{ stats.data.value.enabled ? '已启用' : '已关闭' }}
      </span>
    </template>

    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton
        v-if="tab === 'apps'"
        variant="primary"
        icon="plus"
        @click="openAppDrawer()"
      >
        新建应用
      </CfgButton>
      <CfgButton
        v-else-if="tab === 'webhooks'"
        variant="primary"
        icon="plus"
        @click="openHookDrawer()"
      >
        新建订阅
      </CfgButton>
      <template v-else-if="tab === 'deliveries'">
        <CfgButton
          variant="soft"
          icon="reset"
          :loading="acting === 'retry'"
          @click="retryDead"
        >
          死信重排
        </CfgButton>
        <CfgButton
          variant="primary"
          icon="truck"
          :loading="acting === 'dispatch'"
          @click="dispatchNow"
        >
          立即投递
        </CfgButton>
      </template>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">投递概况</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="sys-open__stat">
              <span>成功</span>
              <b>{{ stats.data.value.SUCCESS }}</b>
            </div>
            <div class="sys-open__stat">
              <span>失败待重试</span>
              <b>{{ stats.data.value.FAILED }}</b>
            </div>
            <div class="sys-open__stat">
              <span>死信（已达上限）</span>
              <b>{{ stats.data.value.DEAD }}</b>
            </div>
            <div class="sys-open__stat">
              <span>累计投递</span>
              <b>{{ stats.data.value.total }}</b>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">接口能力</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <p class="cfg-muted">
              令牌有效期 {{ Math.round(meta.data.value.tokenTtlSeconds / 3600) }} 小时 ·
              时钟容忍 {{ meta.data.value.clockSkewSeconds }} 秒
            </p>
            <p class="cfg-muted">
              默认限流 {{ meta.data.value.defaultRateLimitPerHour }} 次/小时
            </p>
            <p v-if="webhookMeta" class="cfg-muted">
              重试最多 {{ webhookMeta.retry.max }} 次，退避
              {{ webhookMeta.retry.backoffSeconds.join(' / ') }} 秒，超时
              {{ webhookMeta.retry.timeoutSeconds }} 秒
            </p>
            <div class="cfg-muted">权限范围（{{ meta.data.value.scopes.length }}）</div>
            <div class="sys-open__chips">
              <span v-for="item in meta.data.value.scopes" :key="item.code" class="sys-open__chip">
                {{ item.name }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="sys-open">
      <div class="sys-open__tabs" role="tablist">
        <button
          v-for="(label, key) in TAB_LABEL"
          :key="key"
          type="button"
          role="tab"
          class="sys-open__tab"
          :class="{ 'is-active': tab === key }"
          :aria-selected="tab === key"
          @click="tab = key"
        >
          {{ label }}
        </button>
      </div>

      <!-- ---------------------------------------------------------- 应用 -->
      <section v-if="tab === 'apps'" class="cfg-panel">
        <div class="cfg-panel__head">
          开放应用
          <span class="cfg-muted">共 {{ apps.data.value.total }} 个 · 密钥只在创建/轮换时显示一次</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="sys-open__filter">
            <input
              v-model="appFilter"
              class="cfg-input"
              type="search"
              placeholder="应用名称 / appKey"
              @keyup.enter="applyAppFilter"
            />
            <CfgButton variant="primary" icon="filter" @click="applyAppFilter">查询</CfgButton>
            <CfgButton variant="ghost" @click="appFilter = ''; applyAppFilter()">重置</CfgButton>
          </div>
          <AppTable
            :rows="apps.data.value.list"
            :columns="APP_COLUMNS"
            row-key="id"
            :loading="apps.loading.value"
            empty="还没有开放应用"
            testid="sys-open-apps"
          >
            <template #cell-appName="{ row }">
              <div>{{ row.appName }}</div>
              <div v-if="row.contact || row.note" class="cfg-muted">
                {{ row.contact || row.note }}
              </div>
            </template>
            <template #cell-appKey="{ row }">
              <span class="cfg-mono">{{ row.appKey }}</span>
            </template>
            <template #cell-scopes="{ row }">
              <span class="cfg-muted">{{ scopeText(row) }}</span>
            </template>
            <template #cell-status="{ row }">
              <AppTag :tone="row.status === 'ACTIVE' ? 'done' : 'neutral'" size="sm">
                {{ row.status === 'ACTIVE' ? '启用' : '停用' }}
              </AppTag>
            </template>
            <template #cell-rateLimitPerHour="{ row }">
              {{ row.rateLimitPerHour ?? '—' }}
            </template>
            <template #cell-secretHint="{ row }">
              <span class="cfg-mono">{{ row.secretHint ?? '—' }}</span>
            </template>
            <template #cell-lastUsedAt="{ row }">
              {{ row.lastUsedAt ? formatDateTime(row.lastUsedAt) : '从未调用' }}
            </template>
            <template #cell-ops="{ row }">
              <div class="cfg-ops">
                <CfgAction tone="neutral" @click.stop="openAppDrawer(row)">编辑</CfgAction>
                <CfgAction tone="warn" @click.stop="rotateSecret(row)">轮换密钥</CfgAction>
                <CfgAction tone="neutral" @click.stop="toggleApp(row)">
                  {{ row.status === 'ACTIVE' ? '停用' : '启用' }}
                </CfgAction>
                <CfgAction tone="danger" @click.stop="removeApp(row)">删除</CfgAction>
              </div>
            </template>
          </AppTable>
          <AppPagination
            v-model:page="appPage"
            v-model:page-size="appPageSize"
            :total="apps.data.value.total"
            @change="apps.reload()"
          />
        </div>
      </section>

      <!-- ------------------------------------------------------ Webhook -->
      <section v-else-if="tab === 'webhooks'" class="cfg-panel">
        <div class="cfg-panel__head">
          Webhook 订阅
          <span class="cfg-muted">
            六类事件 · 至少一次投递 · 签名 {{ webhookMeta?.signature ?? '—' }}
          </span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="webhooks.data.value.list"
            :columns="HOOK_COLUMNS"
            row-key="id"
            :loading="webhooks.loading.value"
            empty="还没有订阅端点"
            testid="sys-open-webhooks"
          >
            <template #cell-code="{ row }">
              <span class="cfg-mono">{{ row.code }}</span>
            </template>
            <template #cell-url="{ row }">
              <span class="cfg-mono">{{ row.url }}</span>
            </template>
            <template #cell-events="{ row }">
              <span class="cfg-muted">{{ eventsText(row) }}</span>
            </template>
            <template #cell-enabled="{ row }">
              <AppTag :tone="row.enabled ? 'done' : 'neutral'" size="sm">
                {{ row.enabled ? '启用' : '停用' }}
              </AppTag>
            </template>
            <template #cell-failStreak="{ row }">{{ row.failStreak ?? 0 }}</template>
            <template #cell-lastSuccessAt="{ row }">
              {{ row.lastSuccessAt ? formatDateTime(row.lastSuccessAt) : '—' }}
            </template>
            <template #cell-ops="{ row }">
              <div class="cfg-ops">
                <CfgAction tone="neutral" @click.stop="openHookDrawer(row)">编辑</CfgAction>
                <CfgAction tone="brand" @click.stop="testHook(row)">测试发送</CfgAction>
                <CfgAction tone="danger" @click.stop="removeHook(row)">删除</CfgAction>
              </div>
            </template>
          </AppTable>
          <AppPagination
            v-model:page="hookPage"
            v-model:page-size="hookPageSize"
            :total="webhooks.data.value.total"
            @change="webhooks.reload()"
          />
        </div>
      </section>

      <!-- ----------------------------------------------------- 投递记录 -->
      <section v-else-if="tab === 'deliveries'" class="cfg-panel">
        <div class="cfg-panel__head">
          投递记录
          <span class="cfg-muted">共 {{ deliveries.data.value.total }} 条</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="sys-open__filter">
            <select v-model="deliveryStatus" class="cfg-select" @change="applyDeliveryFilter">
              <option value="">全部状态</option>
              <option value="PENDING">待投递</option>
              <option value="SUCCESS">成功</option>
              <option value="FAILED">失败重试</option>
              <option value="DEAD">死信</option>
            </select>
            <select v-model="deliveryEvent" class="cfg-select" @change="applyDeliveryFilter">
              <option value="">全部事件</option>
              <option v-for="item in EVENT_OPTIONS" :key="item.code" :value="item.code">
                {{ item.name }}
              </option>
            </select>
            <CfgButton variant="primary" icon="filter" @click="applyDeliveryFilter">查询</CfgButton>
            <CfgButton
              variant="ghost"
              @click="deliveryStatus = ''; deliveryEvent = ''; applyDeliveryFilter()"
            >
              重置
            </CfgButton>
          </div>
          <AppTable
            :rows="deliveries.data.value.list"
            :columns="DELIVERY_COLUMNS"
            row-key="id"
            :loading="deliveries.loading.value"
            empty="还没有投递记录"
            testid="sys-open-deliveries"
          >
            <template #cell-eventType="{ row }">
              {{ eventName.get(row.eventType) ?? row.eventType }}
            </template>
            <template #cell-eventId="{ row }">
              <span class="cfg-mono">{{ row.eventId }}</span>
            </template>
            <template #cell-status="{ row }">
              <AppTag :tone="DELIVERY_STATUS_TONE[row.status] ?? 'neutral'" size="sm">
                {{ DELIVERY_STATUS_LABEL[row.status] ?? row.status }}
              </AppTag>
            </template>
            <template #cell-attempts="{ row }">{{ row.attempts ?? 0 }}</template>
            <template #cell-lastStatusCode="{ row }">{{ row.lastStatusCode ?? '—' }}</template>
            <template #cell-endpointUrl="{ row }">
              <span class="cfg-mono">{{ row.endpointUrl ?? '—' }}</span>
            </template>
            <template #cell-lastError="{ row }">
              <span :class="row.lastError ? 'cfg-danger' : 'cfg-muted'">
                {{ row.lastError || '—' }}
              </span>
            </template>
            <template #cell-createdAt="{ row }">{{ formatDateTime(row.createdAt) }}</template>
            <template #cell-ops="{ row }">
              <CfgAction tone="brand" @click.stop="replay(row)">重放</CfgAction>
            </template>
          </AppTable>
          <AppPagination
            v-model:page="deliveryPage"
            v-model:page-size="deliveryPageSize"
            :total="deliveries.data.value.total"
            @change="deliveries.reload()"
          />
        </div>
      </section>

      <!-- ----------------------------------------------------- 协议说明 -->
      <section v-else class="sys-open__protocol">
        <div class="cfg-panel">
          <div class="cfg-panel__head">签名算法</div>
          <div class="cfg-panel__body">
            <p class="cfg-muted">开放接口（IF-21）：{{ meta.data.value.signature || '—' }}</p>
            <p class="cfg-muted">Webhook（IF-22）：{{ webhookMeta?.signature ?? '—' }}</p>
            <div class="sys-open__grid">
              <div>
                <h4>开放接口请求头</h4>
                <ul>
                  <li v-for="(desc, key) in meta.data.value.headers" :key="key">
                    <span class="cfg-mono">{{ key }}</span> — {{ desc }}
                  </li>
                </ul>
              </div>
              <div>
                <h4>Webhook 请求头</h4>
                <ul>
                  <li v-for="(desc, key) in webhookMeta?.headers ?? {}" :key="key">
                    <span class="cfg-mono">{{ key }}</span> — {{ desc }}
                  </li>
                </ul>
              </div>
            </div>
          </div>
        </div>

        <div class="cfg-panel">
          <div class="cfg-panel__head">
            调用示例
            <CfgButton variant="ghost" size="sm" icon="copy" @click="copyText(sampleCurl, '示例')">
              复制
            </CfgButton>
          </div>
          <div class="cfg-panel__body">
            <pre class="sys-open__code">{{ sampleCurl }}</pre>
          </div>
        </div>

        <div class="cfg-panel">
          <div class="cfg-panel__head">可订阅事件</div>
          <div class="cfg-panel__body">
            <div class="sys-open__grid">
              <div v-for="item in EVENT_OPTIONS" :key="item.code" class="sys-open__event">
                <span class="cfg-mono">{{ item.code }}</span>
                <span>{{ item.name }}</span>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- ------------------------------------------------------- 应用抽屉 -->
    <AppDrawer
      :open="appDrawer.open"
      :title="appDrawer.id ? '编辑应用' : '新建应用'"
      :width="640"
      :loading="appDrawer.saving"
      show-footer
      confirm-text="保存"
      @close="appDrawer.open = false"
      @confirm="saveApp"
    >
      <div class="cfg-stack">
        <CfgField label="应用名称" required>
          <input v-model="appForm.appName" class="cfg-input" type="text" placeholder="如 MES 集成" />
        </CfgField>
        <CfgField label="权限范围" required hint="勾选「全部权限」等价于 *，一般只给读接口">
          <div class="sys-open__scopes">
            <button
              type="button"
              class="sys-open__scope"
              :class="{ 'is-active': appForm.scopes.includes('*') }"
              @click="toggleScope('*')"
            >
              全部权限
            </button>
            <button
              v-for="item in meta.data.value.scopes.filter((row) => row.code !== '*')"
              :key="item.code"
              type="button"
              class="sys-open__scope"
              :class="{ 'is-active': appForm.scopes.includes(item.code) }"
              @click="toggleScope(item.code)"
            >
              {{ item.name }}
            </button>
          </div>
        </CfgField>
        <CfgField label="限流（次/小时）" hint="0 表示不限流，默认取系统配置">
          <input v-model.number="appForm.rateLimitPerHour" class="cfg-input" type="number" min="0" />
        </CfgField>
        <CfgField label="IP 白名单" hint="逗号分隔，留空表示不限制">
          <input v-model="appForm.ipWhitelist" class="cfg-input" type="text" placeholder="10.0.0.1,10.0.0.2" />
        </CfgField>
        <CfgField label="联系人">
          <input v-model="appForm.contact" class="cfg-input" type="text" />
        </CfgField>
        <CfgField label="备注">
          <textarea v-model="appForm.note" class="cfg-input" rows="3" />
        </CfgField>
      </div>
    </AppDrawer>

    <!-- ----------------------------------------------------- 订阅抽屉 -->
    <AppDrawer
      :open="hookDrawer.open"
      :title="hookDrawer.id ? '编辑订阅' : '新建订阅'"
      :width="640"
      :loading="hookDrawer.saving"
      show-footer
      confirm-text="保存"
      @close="hookDrawer.open = false"
      @confirm="saveHook"
    >
      <div class="cfg-stack">
        <CfgField label="订阅名称" required>
          <input v-model="hookForm.name" class="cfg-input" type="text" placeholder="如 ERP 同步" />
        </CfgField>
        <CfgField label="编码" hint="留空自动生成">
          <input v-model="hookForm.code" class="cfg-input" type="text" />
        </CfgField>
        <CfgField label="回调地址" required hint="必须 http:// 或 https:// 开头">
          <input v-model="hookForm.url" class="cfg-input" type="text" placeholder="https://erp.example.com/hook" />
        </CfgField>
        <CfgField label="签名密钥" hint="留空表示沿用原密钥；新建时留空则自动生成">
          <input v-model="hookForm.secret" class="cfg-input" type="password" autocomplete="new-password" />
        </CfgField>
        <CfgField label="订阅事件" hint="不勾选表示订阅全部事件">
          <div class="sys-open__scopes">
            <button
              v-for="item in EVENT_OPTIONS"
              :key="item.code"
              type="button"
              class="sys-open__scope"
              :class="{ 'is-active': hookForm.events.includes(item.code) }"
              @click="toggleHookEvent(item.code)"
            >
              {{ item.name }}
            </button>
          </div>
        </CfgField>
        <CfgField label="自定义请求头" hint="一行一条，如 X-Token: abc">
          <textarea v-model="hookForm.headerText" class="cfg-input" rows="3" />
        </CfgField>
        <CfgField label="启用">
          <select v-model="hookForm.enabled" class="cfg-select">
            <option :value="true">启用</option>
            <option :value="false">停用</option>
          </select>
        </CfgField>
      </div>
    </AppDrawer>

    <!-- ------------------------------------------------- 一次性密钥弹窗 -->
    <AppModal
      :open="secretModal.open"
      title="请立即保存密钥"
      :width="560"
      confirm-text="我已保存"
      cancel-text="关闭"
      @close="secretModal.open = false"
      @confirm="secretModal.open = false"
    >
      <div class="cfg-stack">
        <p class="cfg-danger">
          密钥明文只显示这一次，关闭后无法再次查看；如遗失请重新轮换。
        </p>
        <CfgField :label="`${secretModal.appName} 的 appKey`">
          <div class="sys-open__secret">
            <code>{{ secretModal.appKey }}</code>
            <CfgButton variant="ghost" size="sm" icon="copy" @click="copyText(secretModal.appKey, 'appKey')">
              复制
            </CfgButton>
          </div>
        </CfgField>
        <CfgField label="appSecret">
          <div class="sys-open__secret">
            <code data-testid="app-secret">{{ secretModal.appSecret }}</code>
            <CfgButton variant="ghost" size="sm" icon="copy" @click="copyText(secretModal.appSecret, 'appSecret')">
              复制
            </CfgButton>
          </div>
        </CfgField>
      </div>
    </AppModal>
  </CfgLayout>
</template>

<style scoped>
.sys-open {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sys-open__kpi {
  display: flex;
  gap: 22px;
  flex-wrap: wrap;
}

.sys-open__kpi-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sys-open__kpi-label {
  font-size: 12px;
  color: var(--c-muted, #5B5551);
}

.sys-open__kpi-value {
  font-size: 20px;
  font-weight: 700;
}

.sys-open__kpi-item--warn .sys-open__kpi-value {
  color: var(--c-danger, #dc2626);
}

.sys-open__tabs {
  display: flex;
  gap: 6px;
  padding: 4px;
  border-radius: 12px;
  background: var(--c-surface-soft, #FAF8F6);
  width: fit-content;
}

.sys-open__tab {
  padding: 7px 16px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  color: var(--c-muted, #5B5551);
  cursor: pointer;
}

.sys-open__tab.is-active {
  background: var(--c-surface, #fff);
  color: var(--brand-500, #F2681F);
  box-shadow: 0 1px 3px rgb(15 23 42 / 8%);
}

.sys-open__filter {
  display: flex;
  gap: 8px;
  padding: 0 4px 12px;
  flex-wrap: wrap;
}

.sys-open__filter .cfg-input {
  flex: 1;
  min-width: 200px;
}

.sys-open__stat {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
}

.sys-open__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sys-open__chip {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  background: var(--c-surface-soft, #FAF8F6);
  color: var(--c-muted, #5B5551);
}

.sys-open__protocol {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sys-open__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}

.sys-open__grid h4 {
  margin: 0 0 6px;
  font-size: 13px;
}

.sys-open__grid ul {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  color: var(--c-muted, #5B5551);
}

.sys-open__code {
  margin: 0;
  padding: 14px;
  border-radius: 10px;
  background: #16100A;
  color: #F3EDE8;
  font-family: var(--c-font-mono, ui-monospace, monospace);
  font-size: 12px;
  line-height: 1.55;
  overflow-x: auto;
}

.sys-open__event {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--c-surface-soft, #FAF8F6);
  font-size: 13px;
}

.sys-open__scopes {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sys-open__scope {
  padding: 5px 12px;
  border: 1px solid var(--c-line, #E7E3E0);
  border-radius: 999px;
  background: var(--c-surface, #fff);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  color: inherit;
}

.sys-open__scope.is-active {
  border-color: var(--brand-500, #F2681F);
  background: color-mix(in srgb, var(--brand-500, #F2681F) 10%, transparent);
  color: var(--brand-500, #F2681F);
  font-weight: 600;
}

.sys-open__secret {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--c-surface-soft, #FAF8F6);
}

.sys-open__secret code {
  flex: 1;
  min-width: 0;
  font-family: var(--c-font-mono, ui-monospace, monospace);
  font-size: 13px;
  word-break: break-all;
}
</style>
