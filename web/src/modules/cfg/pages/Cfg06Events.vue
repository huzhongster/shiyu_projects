<script setup lang="ts">
/**
 * CFG-06 自定义事件
 * Tab1：事件规则（触发器 → 动作）；Tab2：触发日志（只读）。
 */
import { computed, onMounted, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { customEventsApi, formatDateTime, toRows } from '@/services/configApi'
import type { CustomEvent, EventLog, PageData } from '@/services/configApi'
import type { TableColumn, TabItem } from '@/types/ui'
import CfgAction from '../components/CfgAction.vue'
import CfgButton from '../components/CfgButton.vue'
import CfgLayout from '../components/CfgLayout.vue'
import CfgField from '../components/CfgField.vue'
import CfgJson from '../components/CfgJson.vue'
import { EVENT_ACTION_OPTIONS, EVENT_NAME_OPTIONS, eventActionLabel } from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const tab = ref('events')

const blankEvents: PageData<CustomEvent> = { list: [], total: 0, page: 1, pageSize: 200, totalPages: 1 }
const blankLogs: PageData<EventLog> = { list: [], total: 0, page: 1, pageSize: 200, totalPages: 1 }

const events = useAsyncData(() => customEventsApi.list({}), blankEvents)
const logs = useAsyncData(() => customEventsApi.logs({}), blankLogs)

const tabs = computed<TabItem[]>(() => [
  { key: 'events', label: '事件规则', count: events.data.value.list.length },
  { key: 'logs', label: '触发日志', count: logs.data.value.list.length },
])

const eventColumns: TableColumn[] = [
  { key: 'name', title: '规则名称', primary: true, width: 200 },
  { key: 'code', title: '规则编码', width: 190 },
  { key: 'event', title: '触发事件', width: 180 },
  { key: 'action', title: '执行动作', width: 160 },
  { key: 'enabled', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 160, align: 'right' },
]

const logColumns: TableColumn[] = [
  { key: 'event', title: '事件', width: 180, primary: true },
  { key: 'entity', title: '业务对象', width: 130 },
  { key: 'entityId', title: '对象 ID', width: 100, type: 'number' },
  { key: 'result', title: '结果', width: 100 },
  { key: 'message', title: '说明', minWidth: 200 },
  { key: 'firedAt', title: '触发时间', width: 160 },
]

const eventPage = ref(1)
const logPage = ref(1)
const pageSize = ref(20)

const eventTotal = computed(() => events.data.value.list.length)
const logTotal = computed(() => logs.data.value.list.length)
const eventRows = computed(() =>
  events.data.value.list.slice((eventPage.value - 1) * pageSize.value, eventPage.value * pageSize.value),
)
const logRows = computed(() =>
  logs.data.value.list.slice((logPage.value - 1) * pageSize.value, logPage.value * pageSize.value),
)

watch(tab, (value) => {
  if (value === 'logs') void logs.reload()
})

/* ------------------------------------------------------------ 抽屉 */
const drawerOpen = ref(false)
const editing = ref<CustomEvent | null>(null)
const saving = ref(false)
const drawerError = ref('')
const formError = ref('')

const form = ref({
  code: '',
  name: '',
  event: 'work_report.created',
  action: 'WEBHOOK',
  config: null as unknown,
  enabled: true,
})

const pendingDelete = ref<CustomEvent | null>(null)
const deleting = ref(false)

function findEvent(row: Record<string, unknown>): CustomEvent | undefined {
  return events.data.value.list.find((item) => item.id === Number(row.id))
}

function openCreate(): void {
  editing.value = null
  drawerError.value = ''
  formError.value = ''
  form.value = {
    code: '',
    name: '',
    event: 'work_report.created',
    action: 'WEBHOOK',
    config: { url: 'https://example.com/hook' },
    enabled: true,
  }
  drawerOpen.value = true
}

function openEdit(row: Record<string, unknown>): void {
  const target = findEvent(row)
  if (!target) return
  editing.value = target
  drawerError.value = ''
  formError.value = ''
  form.value = {
    code: target.code,
    name: target.name,
    event: target.event,
    action: target.action,
    config: target.config,
    enabled: target.enabled !== false,
  }
  drawerOpen.value = true
}

async function submit(): Promise<void> {
  formError.value = ''
  drawerError.value = ''
  if (!form.value.code.trim()) {
    formError.value = '请填写规则编码'
    return
  }
  if (!form.value.event) {
    formError.value = '请选择触发事件'
    return
  }
  const payload: Record<string, unknown> = {
    code: form.value.code.trim(),
    name: form.value.name.trim(),
    event: form.value.event,
    action: form.value.action,
    config: form.value.config,
    enabled: form.value.enabled,
  }
  saving.value = true
  const isEdit = Boolean(editing.value)
  try {
    if (editing.value) await customEventsApi.save({ ...payload, id: editing.value.id })
    else await customEventsApi.save(payload)
    drawerOpen.value = false
    editing.value = null
    store.notify(isEdit ? '事件规则已更新' : '事件规则已创建', 'success')
    await events.reload()
  } catch (err) {
    drawerError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

async function confirmDelete(): Promise<void> {
  const target = pendingDelete.value
  if (!target) return
  deleting.value = true
  try {
    await customEventsApi.remove(target.id)
    pendingDelete.value = null
    store.notify('事件规则已删除', 'success')
    await events.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  void events.reload()
})
</script>

<template>
  <CfgLayout page-id="CFG-06" :loading="events.loading.value" :error="events.error.value" @retry="events.reload">
    <template #head>
      <AppTabs v-model="tab" :items="tabs" />
    </template>
    <template #head-actions>
      <CfgButton v-if="tab === 'events'" variant="primary" icon="plus" @click="openCreate">新建事件规则</CfgButton>
      <CfgButton v-else variant="ghost" icon="refresh" :loading="logs.loading.value" @click="logs.reload">刷新日志</CfgButton>
    </template>

    <div v-if="tab === 'events'" class="cfg-panel">
      <div class="cfg-panel__head">
        <span>事件规则</span>
        <span class="cfg-muted">共 {{ eventTotal }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="toRows(eventRows)"
          :columns="eventColumns"
          row-key="id"
          :loading="events.loading.value"
          :page-start="(eventPage - 1) * pageSize"
          testid="cfg-06-events"
          :empty="{ type: 'default', title: '暂无事件规则', description: '点击右上角「新建事件规则」添加' }"
        >
          <template #cell-code="{ value }"><span class="cfg-mono">{{ value }}</span></template>
          <template #cell-action="{ value }">
            <AppTag tone="neutral">{{ eventActionLabel(value) }}</AppTag>
          </template>
          <template #cell-enabled="{ row }">
            <AppTag :tone="row.enabled ? 'done' : 'idle'" dot>{{ row.enabled ? '已启用' : '已停用' }}</AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops cfg-ops--wide">
              <CfgAction tone="brand" icon="edit" @click.stop="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="danger" icon="trash" @click.stop="pendingDelete = findEvent(row) ?? null">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="padding: var(--sp-2) var(--sp-3)">
          <AppPagination v-model:page="eventPage" v-model:page-size="pageSize" :total="eventTotal" />
        </div>
      </div>
    </div>

    <div v-else class="cfg-panel">
      <div class="cfg-panel__head">
        <span>触发日志</span>
        <span class="cfg-muted">共 {{ logTotal }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="toRows(logRows)"
          :columns="logColumns"
          row-key="id"
          :loading="logs.loading.value"
          :page-start="(logPage - 1) * pageSize"
          testid="cfg-06-logs"
          :empty="{ type: 'default', title: '暂无触发记录', description: '事件规则被业务动作触发后会在此留痕' }"
        >
          <template #cell-event="{ value }"><span class="cfg-mono">{{ value }}</span></template>
          <template #cell-result="{ value }">
            <AppTag :tone="value === 'SUCCESS' ? 'done' : value === 'FAILED' ? 'delay' : 'idle'">{{ value }}</AppTag>
          </template>
          <template #cell-firedAt="{ value }">{{ formatDateTime(value) }}</template>
        </AppTable>
        <div style="padding: var(--sp-2) var(--sp-3)">
          <AppPagination v-model:page="logPage" v-model:page-size="pageSize" :total="logTotal" />
        </div>
      </div>
    </div>
  </CfgLayout>

  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑事件规则 · ${editing.name || editing.code}` : '新建事件规则'"
    :width="640"
    show-footer
    confirm-text="保存"
    :loading="saving"
    @close="drawerOpen = false"
    @confirm="submit"
  >
    <div class="cfg-stack">
      <div class="cfg-inline" style="gap: var(--sp-3)">
        <CfgField label="规则编码" required>
          <input v-model="form.code" class="cfg-input" :readonly="Boolean(editing)" placeholder="LAST_REPORT_STOCK_IN" style="width: 220px" />
        </CfgField>
        <CfgField label="规则名称">
          <input v-model="form.name" class="cfg-input" placeholder="末道报工自动入库" style="width: 220px" />
        </CfgField>
      </div>
      <div class="cfg-inline" style="gap: var(--sp-3)">
        <CfgField label="触发事件" required>
          <select v-model="form.event" class="cfg-select" style="width: 220px">
            <option v-for="option in EVENT_NAME_OPTIONS" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}（{{ option.value }}）
            </option>
          </select>
        </CfgField>
        <CfgField label="执行动作" required>
          <select v-model="form.action" class="cfg-select" style="width: 220px">
            <option v-for="option in EVENT_ACTION_OPTIONS" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}
            </option>
          </select>
        </CfgField>
      </div>
      <CfgField label="动作参数" hint="JSON 对象，随动作类型不同而不同（如 url / receivers / orderType）">
        <CfgJson v-model="form.config" :rows="8" placeholder="{ }" />
      </CfgField>
      <label class="cfg-check"><input v-model="form.enabled" type="checkbox" />启用该规则</label>
      <p v-if="formError" class="cfg-field__error">{{ formError }}</p>
      <p v-else-if="drawerError" class="cfg-field__error">{{ drawerError }}</p>
    </div>

    <template #footer>
      <CfgButton variant="ghost" :disabled="saving" @click="drawerOpen = false">取消</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" @click="submit">保存</CfgButton>
    </template>
  </AppDrawer>

  <AppModal
    :open="Boolean(pendingDelete)"
    title="删除事件规则"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pendingDelete = null"
    @confirm="confirmDelete"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除规则「{{ pendingDelete?.name || pendingDelete?.code }}」吗？
    </p>

    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pendingDelete = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDelete">删除</CfgButton>
    </template>
  </AppModal>
</template>
