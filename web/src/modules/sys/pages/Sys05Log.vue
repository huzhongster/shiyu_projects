<script setup lang="ts">
/**
 * SYS-05 操作日志
 *
 * 双日志：`audit_log`（业务操作留痕）与 `login_log`（登录审计）。
 * 字段对应后端：module/action/entity/entityId/summary/payload/ip/traceId/result，
 * 以及 account/success/reason/userAgent/device。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { auditLogsApi, formatDateTime } from '@/services/sysApi'
import type { AuditLog, LoginLog } from '@/services/sysApi'
import type { TableColumn } from '@/types/ui'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgJson from '@/modules/cfg/components/CfgJson.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const store = useAppStore()

const tab = ref<'audit' | 'login'>('audit')
const page = ref(1)
const pageSize = ref(20)
const filters = reactive({ keyword: '', module: '', result: '', success: '' })

const MODULES = [
  { value: 'work_order', label: '生产工单' },
  { value: 'task', label: '工序任务' },
  { value: 'work_report', label: '报工' },
  { value: 'wage', label: '工资绩效' },
  { value: 'stock', label: '库存' },
  { value: 'purchase', label: '采购' },
  { value: 'sales', label: '销售' },
  { value: 'quality', label: '质量追溯' },
  { value: 'master', label: '基础资料' },
  { value: 'config', label: '系统配置' },
  { value: 'system', label: '系统管理' },
]

const audit = useAsyncData(
  () =>
    auditLogsApi.list({
      page: page.value,
      pageSize: pageSize.value,
      ...(filters.keyword ? { keyword: filters.keyword } : {}),
      ...(filters.module ? { module: filters.module } : {}),
      ...(filters.result ? { result: filters.result } : {}),
    }),
  { list: [] as AuditLog[], total: 0, page: 1, pageSize: 20, totalPages: 1 },
)

const login = useAsyncData(
  () =>
    auditLogsApi.loginLogs({
      page: page.value,
      pageSize: pageSize.value,
      ...(filters.keyword ? { keyword: filters.keyword } : {}),
      ...(filters.success !== '' ? { success: Number(filters.success) } : {}),
    }),
  { list: [] as LoginLog[], total: 0, page: 1, pageSize: 20, totalPages: 1 },
)

const loading = computed(() => (tab.value === 'audit' ? audit.loading.value : login.loading.value))
const failure = computed(() => (tab.value === 'audit' ? audit.error.value : login.error.value))
const total = computed(() => (tab.value === 'audit' ? audit.data.value.total : login.data.value.total))

function reload(): void {
  if (tab.value === 'audit') void audit.reload()
  else void login.reload()
}

function applyFilters(): void {
  page.value = 1
  reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.module = ''
  filters.result = ''
  filters.success = ''
  applyFilters()
}

watch(tab, () => {
  page.value = 1
  reload()
})

/* ------------------------------------------------------------------ 详情 */
const current = ref<AuditLog | null>(null)
const currentLogin = ref<LoginLog | null>(null)

function openAudit(row: Record<string, unknown>): void {
  const target = audit.data.value.list.find((item) => item.id === Number(row.id))
  if (target) current.value = target
}

function openLogin(row: Record<string, unknown>): void {
  const target = login.data.value.list.find((item) => item.id === Number(row.id))
  if (target) currentLogin.value = target
}

const auditColumns: TableColumn[] = [
  { key: 'createdAt', title: '时间', width: 150 },
  { key: 'userName', title: '操作人', width: 110 },
  { key: 'module', title: '模块', width: 110 },
  { key: 'action', title: '动作', width: 110 },
  { key: 'entity', title: '对象', minWidth: 160 },
  { key: 'summary', title: '摘要', minWidth: 240 },
  { key: 'result', title: '结果', width: 90 },
  { key: 'ip', title: 'IP', width: 130 },
  { key: 'ops', title: '', width: 80, align: 'right' },
]

const loginColumns: TableColumn[] = [
  { key: 'createdAt', title: '时间', width: 150 },
  { key: 'account', title: '账号', width: 130 },
  { key: 'action', title: '动作', width: 110 },
  { key: 'success', title: '结果', width: 90 },
  { key: 'reason', title: '失败原因', minWidth: 180 },
  { key: 'ip', title: 'IP', width: 130 },
  { key: 'device', title: '设备', width: 110 },
  { key: 'ops', title: '', width: 80, align: 'right' },
]

const moduleLabel = computed(() => {
  const map: Record<string, string> = {}
  MODULES.forEach((item) => {
    map[item.value] = item.label
  })
  return map
})

const successCount = computed(() => login.data.value.list.filter((row) => Number(row.success) === 1).length)
const failCount = computed(() => login.data.value.list.filter((row) => Number(row.success) !== 1).length)
const deniedCount = computed(() => audit.data.value.list.filter((row) => row.result !== 'SUCCESS').length)

function copyTrace(): void {
  const value = current.value?.traceId ?? ''
  if (!value) return
  void navigator.clipboard?.writeText(value).then(
    () => store.notify('traceId 已复制', 'success'),
    () => store.notify('复制失败，请手动选择', 'error'),
  )
}

onMounted(reload)
</script>

<template>
  <CfgLayout page-id="SYS-05" :loading="loading" :error="failure" @retry="reload">
    <template #head>
      <AppTag tone="neutral">{{ total }} 条记录</AppTag>
      <AppTag v-if="tab === 'audit' && deniedCount" tone="warning">{{ deniedCount }} 条非成功</AppTag>
      <AppTag v-if="tab === 'login' && failCount" tone="delay">{{ failCount }} 次失败登录</AppTag>
      <span class="cfg-muted">日志只读，保留 180 天；用于追责与排障。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置筛选</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">查询条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="摘要 / 账号 / IP">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <template v-if="tab === 'audit'">
              <CfgField label="业务模块">
                <select v-model="filters.module" class="cfg-select" @change="applyFilters">
                  <option value="">全部模块</option>
                  <option v-for="item in MODULES" :key="item.value" :value="item.value">{{ item.label }}</option>
                </select>
              </CfgField>
              <CfgField label="执行结果">
                <select v-model="filters.result" class="cfg-select" @change="applyFilters">
                  <option value="">全部结果</option>
                  <option value="SUCCESS">成功</option>
                  <option value="DENIED">无权限</option>
                  <option value="FAIL">失败</option>
                </select>
              </CfgField>
            </template>
            <CfgField v-else label="登录结果">
              <select v-model="filters.success" class="cfg-select" @change="applyFilters">
                <option value="">全部</option>
                <option value="1">成功</option>
                <option value="0">失败</option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" block @click="applyFilters">查询</CfgButton>
            </div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <AppTabs
          v-model="tab"
          :items="[
            { key: 'audit', label: '操作日志', count: audit.data.value.total },
            { key: 'login', label: '登录日志', count: login.data.value.total },
          ]"
          variant="pill"
          aria-label="日志类型"
        />
        <span class="cfg-muted">点击行查看明细</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          v-if="tab === 'audit'"
          :rows="audit.data.value.list as unknown as Record<string, unknown>[]"
          :columns="auditColumns"
          row-key="id"
          :loading="audit.loading.value"
          testid="sys-05-audit-table"
          :empty="{ type: 'default', title: '暂无操作日志', description: '有业务操作后会自动留痕' }"
        >
          <template #cell-createdAt="{ value }">
            <span class="cfg-mono" style="font-size: var(--fs-12)">{{ formatDateTime(value) }}</span>
          </template>
          <template #cell-userName="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '系统' }}</span>
          </template>
          <template #cell-module="{ value }">
            <AppTag tone="neutral" size="sm">{{ moduleLabel[String(value)] ?? value }}</AppTag>
          </template>
          <template #cell-action="{ value }">
            <span class="cfg-mono">{{ value }}</span>
          </template>
          <template #cell-entity="{ row }">
            <span class="cfg-mono">
              {{ row.entity ?? '-' }}<span v-if="row.entityId" class="cfg-muted">#{{ row.entityId }}</span>
            </span>
          </template>
          <template #cell-summary="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '-' }}</span>
          </template>
          <template #cell-result="{ value }">
            <AppTag :tone="value === 'SUCCESS' ? 'done' : 'delay'" size="sm" dot>{{ value }}</AppTag>
          </template>
          <template #cell-ip="{ value }">
            <span class="cfg-mono cfg-muted">{{ value ?? '-' }}</span>
          </template>
          <template #cell-ops="{ row }">
            <CfgAction tone="brand" icon="file" @click.stop="openAudit(row)">详情</CfgAction>
          </template>
        </AppTable>

        <AppTable
          v-else
          :rows="login.data.value.list as unknown as Record<string, unknown>[]"
          :columns="loginColumns"
          row-key="id"
          :loading="login.loading.value"
          testid="sys-05-login-table"
          :empty="{ type: 'default', title: '暂无登录日志', description: '账号登录后会自动留痕' }"
        >
          <template #cell-createdAt="{ value }">
            <span class="cfg-mono" style="font-size: var(--fs-12)">{{ formatDateTime(value) }}</span>
          </template>
          <template #cell-account="{ value }">
            <span class="cfg-mono" style="font-weight: 600">{{ value ?? '-' }}</span>
          </template>
          <template #cell-success="{ value }">
            <AppTag :tone="Number(value) === 1 ? 'done' : 'delay'" size="sm" dot>
              {{ Number(value) === 1 ? '成功' : '失败' }}
            </AppTag>
          </template>
          <template #cell-reason="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '-' }}</span>
          </template>
          <template #cell-ip="{ value }">
            <span class="cfg-mono cfg-muted">{{ value ?? '-' }}</span>
          </template>
          <template #cell-device="{ value }">
            <span class="cfg-muted">{{ value ?? '-' }}</span>
          </template>
          <template #cell-ops="{ row }">
            <CfgAction tone="brand" icon="file" @click.stop="openLogin(row)">详情</CfgAction>
          </template>
        </AppTable>

        <div style="display: flex; justify-content: space-between; align-items: center; padding: var(--sp-2) 0 0">
          <span class="cfg-muted" style="font-size: var(--fs-12)">
            成功 {{ successCount }} · 失败 {{ failCount }}
          </span>
          <AppPagination v-model:page="page" v-model:page-size="pageSize" :total="total" @change="reload" />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">保留策略</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>在线保留</span>
            <span class="cfg-muted">180 天</span>
          </div>
          <div class="cfg-row">
            <span>归档导出</span>
            <span class="cfg-muted">联系服务商</span>
          </div>
          <div class="cfg-row">
            <span>写入方式</span>
            <span class="cfg-muted">只追加，不可修改</span>
          </div>
          <div class="cfg-row">
            <span>追踪标识</span>
            <span class="cfg-muted"><CfgIcon name="hash" :size="14" /> traceId</span>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">提示</div>
        <div class="cfg-panel__body">
          <span class="cfg-muted" style="font-size: var(--fs-12); line-height: 1.6">
            报错时提供 <span class="cfg-mono">traceId</span> 可让服务商在 1 分钟内定位到后端日志。
            无权限访问会记录为 <span class="cfg-mono">DENIED</span>。
          </span>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppDrawer
    :open="Boolean(current)"
    title="操作日志详情"
    :width="640"
    :show-footer="true"
    @close="current = null"
  >
    <div v-if="current" class="sys-detail-list">
      <div class="cfg-row">
        <span>时间</span>
        <span class="cfg-mono">{{ formatDateTime(current.createdAt) }}</span>
      </div>
      <div class="cfg-row">
        <span>操作人</span>
        <span>{{ current.userName ?? '系统' }}<span class="cfg-muted">（ID {{ current.userId ?? '-' }}）</span></span>
      </div>
      <div class="cfg-row">
        <span>模块 / 动作</span>
        <span class="cfg-mono">{{ current.module }} : {{ current.action }}</span>
      </div>
      <div class="cfg-row">
        <span>业务对象</span>
        <span class="cfg-mono">{{ current.entity ?? '-' }}<span v-if="current.entityId" class="cfg-muted">#{{ current.entityId }}</span></span>
      </div>
      <div class="cfg-row">
        <span>执行结果</span>
        <AppTag :tone="current.result === 'SUCCESS' ? 'done' : 'delay'">{{ current.result }}</AppTag>
      </div>
      <div class="cfg-row">
        <span>来源 IP</span>
        <span class="cfg-mono">{{ current.ip ?? '-' }}</span>
      </div>
      <div class="cfg-row">
        <span>traceId</span>
        <span class="cfg-mono cfg-inline" style="gap: 6px">
          {{ current.traceId ?? '-' }}
          <CfgAction v-if="current.traceId" tone="brand" icon="copy" @click="copyTrace">复制</CfgAction>
        </span>
      </div>
      <div class="cfg-row">
        <span>摘要</span>
        <span>{{ current.summary ?? '-' }}</span>
      </div>
      <div style="margin-top: var(--sp-2)">
        <div class="cfg-field__label" style="margin-bottom: 4px">请求载荷（payload）</div>
        <CfgJson :model-value="current.payload" :rows="10" :disabled="true" />
      </div>
    </div>
    <template #footer>
      <CfgButton variant="ghost" @click="current = null">关闭</CfgButton>
    </template>
  </AppDrawer>

  <AppDrawer
    :open="Boolean(currentLogin)"
    title="登录日志详情"
    :width="480"
    @close="currentLogin = null"
  >
    <div v-if="currentLogin" class="sys-detail-list">
      <div class="cfg-row">
        <span>时间</span>
        <span class="cfg-mono">{{ formatDateTime(currentLogin.createdAt) }}</span>
      </div>
      <div class="cfg-row">
        <span>账号</span>
        <span class="cfg-mono">{{ currentLogin.account ?? '-' }}</span>
      </div>
      <div class="cfg-row">
        <span>动作</span>
        <span class="cfg-mono">{{ currentLogin.action }}</span>
      </div>
      <div class="cfg-row">
        <span>结果</span>
        <AppTag :tone="Number(currentLogin.success) === 1 ? 'done' : 'delay'" dot>
          {{ Number(currentLogin.success) === 1 ? '成功' : '失败' }}
        </AppTag>
      </div>
      <div class="cfg-row">
        <span>失败原因</span>
        <span>{{ currentLogin.reason ?? '-' }}</span>
      </div>
      <div class="cfg-row">
        <span>IP</span>
        <span class="cfg-mono">{{ currentLogin.ip ?? '-' }}</span>
      </div>
      <div class="cfg-row">
        <span>设备</span>
        <span>{{ currentLogin.device ?? '-' }}</span>
      </div>
      <div class="cfg-row">
        <span>User-Agent</span>
        <span class="cfg-muted" style="word-break: break-all">{{ currentLogin.userAgent ?? '-' }}</span>
      </div>
    </div>
    <template #footer>
      <CfgButton variant="ghost" @click="currentLogin = null">关闭</CfgButton>
    </template>
  </AppDrawer>
</template>
