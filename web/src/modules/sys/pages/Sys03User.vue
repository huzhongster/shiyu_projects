<script setup lang="ts">
/**
 * SYS-03 用户管理
 *
 * 字段严格对应 `user` 表：account / name / phone / email / identity / employeeNo /
 * deptId / teamId / loginScope / defaultDevice / status / roleIds，
 * 以及只读安全信息 failedCount / lockedUntil / lastLoginAt / lastLoginIp / pwdUpdatedAt。
 * `passwordHash` 永不渲染。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import {
  deptsApi,
  formatDateTime,
  identityLabel,
  rolesApi,
  teamsApi,
  usersApi,
} from '@/services/sysApi'
import type { Dept, Role, SysUser, Team } from '@/services/sysApi'
import { EXPIRY_LABEL, EXPIRY_TONE, formatExpire } from '@/stores/account'
import type { AccountState } from '@/stores/account'
import type { StatusTone, TableColumn } from '@/types/ui'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const store = useAppStore()

const IDENTITIES = [
  { value: 'ADMIN', label: '管理员' },
  { value: 'MANAGER', label: '管理者' },
  { value: 'EMPLOYEE', label: '员工' },
]

const DEVICES = [
  { value: 'WEB', label: '网页端' },
  { value: 'MOBILE', label: '移动端' },
  { value: 'PDA', label: 'PDA' },
]

const SCOPES = [
  { value: 'ALL', label: '不限制' },
  { value: 'INTRANET', label: '仅内网' },
]

const filters = reactive({
  keyword: '',
  status: '',
  identity: '',
  deptId: '' as string | number,
  expireState: '',
})

/** 有效期档位：与后端 `GET /users?expireState=` 一一对应 */
const EXPIRE_STATES = [
  { value: 'EXPIRED', label: '已到期' },
  { value: 'SOON', label: '即将到期' },
  { value: 'NORMAL', label: '正常' },
  { value: 'NONE', label: '永久有效' },
]

/** 顺延天数可选值（覆盖月付/季付/年付/三年） */
const RENEW_DAYS = [7, 30, 90, 365, 1095]
const page = ref(1)
const pageSize = ref(10)

const users = useAsyncData(
  () =>
    usersApi.list({
      page: page.value,
      pageSize: pageSize.value,
      ...(filters.keyword ? { keyword: filters.keyword } : {}),
      ...(filters.status ? { status: filters.status } : {}),
      ...(filters.identity ? { identity: filters.identity } : {}),
      ...(filters.deptId ? { deptId: Number(filters.deptId) } : {}),
      ...(filters.expireState ? { expireState: filters.expireState } : {}),
    }),
  { list: [] as SysUser[], total: 0, page: 1, pageSize: 10, totalPages: 1 },
)
const tree = useAsyncData(() => deptsApi.tree(), [] as Dept[])
const teams = useAsyncData(() => teamsApi.list({ pageSize: 200 }), {
  list: [] as Team[],
  total: 0,
  page: 1,
  pageSize: 200,
  totalPages: 1,
})
const roles = useAsyncData(() => rolesApi.list({ pageSize: 200 }), {
  list: [] as Role[],
  total: 0,
  page: 1,
  pageSize: 200,
  totalPages: 1,
})

const flatDepts = computed(() => {
  const rows: Array<{ id: number; label: string }> = []
  const walk = (nodes: Dept[], depth: number): void => {
    nodes.forEach((node) => {
      rows.push({ id: node.id, label: `${'—'.repeat(depth)} ${node.name}` })
      if (node.children?.length) walk(node.children, depth + 1)
    })
  }
  walk(tree.data.value, 0)
  return rows
})

const deptMap = computed<Record<number, string>>(() => {
  const map: Record<number, string> = {}
  flatDepts.value.forEach((item) => {
    map[item.id] = item.label.replace(/^—*\s*/, '')
  })
  return map
})

const teamMap = computed<Record<number, string>>(() => {
  const map: Record<number, string> = {}
  teams.data.value.list.forEach((item) => {
    map[item.id] = item.name
  })
  return map
})

const roleMap = computed<Record<number, string>>(() => {
  const map: Record<number, string> = {}
  roles.data.value.list.forEach((item) => {
    map[item.id] = item.name
  })
  return map
})

function applyFilters(): void {
  page.value = 1
  selectedKeys.value = []
  void users.reload()
}

function resetFilters(): void {
  filters.keyword = ''
  filters.status = ''
  filters.identity = ''
  filters.deptId = ''
  filters.expireState = ''
  applyFilters()
}

function reloadAll(): void {
  void users.reload()
  void tree.reload()
  void teams.reload()
  void roles.reload()
}

/* ------------------------------------------------------------------ 编辑抽屉 */
const drawerOpen = ref(false)
const saving = ref(false)
const formError = ref('')
const editing = ref<SysUser | null>(null)

const form = reactive({
  account: '',
  name: '',
  password: '',
  phone: '',
  email: '',
  identity: 'EMPLOYEE',
  employeeNo: '',
  deptId: '' as string | number,
  teamId: '' as string | number,
  loginScope: 'ALL',
  defaultDevice: 'WEB',
  status: 'ACTIVE',
  roleIds: [] as number[],
})

function openCreate(): void {
  editing.value = null
  formError.value = ''
  form.account = ''
  form.name = ''
  form.password = ''
  form.phone = ''
  form.email = ''
  form.identity = 'EMPLOYEE'
  form.employeeNo = ''
  form.deptId = ''
  form.teamId = ''
  form.loginScope = 'ALL'
  form.defaultDevice = 'WEB'
  form.status = 'ACTIVE'
  form.roleIds = []
  drawerOpen.value = true
}

function openEdit(row: Record<string, unknown>): void {
  const target = users.data.value.list.find((item) => item.id === Number(row.id))
  if (!target) return
  editing.value = target
  formError.value = ''
  form.account = target.account
  form.name = target.name
  form.password = ''
  form.phone = target.phone ?? ''
  form.email = target.email ?? ''
  form.identity = target.identity
  form.employeeNo = target.employeeNo ?? ''
  form.deptId = target.deptId ?? ''
  form.teamId = target.teamId ?? ''
  form.loginScope = target.loginScope ?? 'ALL'
  form.defaultDevice = target.defaultDevice ?? 'WEB'
  form.status = target.status ?? 'ACTIVE'
  form.roleIds = []
  drawerOpen.value = true
  void loadRoles(target.id)
}

async function loadRoles(id: number): Promise<void> {
  try {
    const detail = await usersApi.detail(id)
    form.roleIds = Array.isArray(detail.roleIds) ? [...detail.roleIds] : []
  } catch {
    form.roleIds = []
  }
}

function toggleRole(id: number): void {
  const index = form.roleIds.indexOf(id)
  if (index >= 0) form.roleIds.splice(index, 1)
  else form.roleIds.push(id)
}

async function save(): Promise<void> {
  if (!form.account.trim() || !form.name.trim()) {
    formError.value = '登录账号与姓名必填'
    return
  }
  if (!editing.value && form.password.length < 6) {
    formError.value = '初始密码至少 6 位'
    return
  }
  saving.value = true
  formError.value = ''
  const payload: Record<string, unknown> = {
    account: form.account.trim(),
    name: form.name.trim(),
    phone: form.phone || null,
    email: form.email || null,
    identity: form.identity,
    employeeNo: form.employeeNo || null,
    deptId: form.deptId === '' ? null : Number(form.deptId),
    teamId: form.teamId === '' ? null : Number(form.teamId),
    loginScope: form.loginScope,
    defaultDevice: form.defaultDevice,
    status: form.status,
    roleIds: form.roleIds,
  }
  if (form.password) payload.password = form.password
  try {
    if (editing.value) await usersApi.update(editing.value.id, payload)
    else await usersApi.create(payload)
    store.notify(editing.value ? '用户已更新' : '用户已创建', 'success')
    drawerOpen.value = false
    await users.reload()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 启停 / 删除 */
const pending = ref<{ kind: 'toggle' | 'delete'; user: SysUser } | null>(null)
const busy = ref(false)

function askToggle(row: Record<string, unknown>): void {
  const target = users.data.value.list.find((item) => item.id === Number(row.id))
  if (target) pending.value = { kind: 'toggle', user: target }
}

function askDelete(row: Record<string, unknown>): void {
  const target = users.data.value.list.find((item) => item.id === Number(row.id))
  if (target) pending.value = { kind: 'delete', user: target }
}

async function confirmPending(): Promise<void> {
  const target = pending.value
  if (!target) return
  busy.value = true
  try {
    if (target.kind === 'toggle') {
      const next = target.user.status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE'
      await usersApi.setStatus(target.user.id, next)
      store.notify(next === 'ACTIVE' ? '账号已启用' : '账号已停用', 'success')
    } else {
      await usersApi.remove(target.user.id)
      store.notify('用户已删除', 'success')
    }
    pending.value = null
    await users.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = false
  }
}

/* ------------------------------------------------------------------ 有效期 / 续费 */
const selectedKeys = ref<Array<string | number>>([])
const expireOpen = ref(false)
const expireBusy = ref(false)
const expireError = ref('')
/** 单账号时会带回被操作的账号；批量时为 null */
const expireTarget = ref<SysUser | null>(null)

const expireForm = reactive({
  /** `EXTEND` 顺延 N 天，`SET` 直接改成指定日期 */
  mode: 'EXTEND' as 'EXTEND' | 'SET',
  days: 30,
  expireAt: '',
  reason: '',
})

const batchCount = computed(() => selectedKeys.value.length)

function resetExpireForm(user: SysUser | null): void {
  expireForm.mode = 'EXTEND'
  expireForm.days = 30
  expireForm.expireAt = user?.expireAt ? user.expireAt.slice(0, 10) : ''
  expireForm.reason = ''
  expireError.value = ''
}

function openExpire(row: Record<string, unknown>): void {
  const target = users.data.value.list.find((item) => item.id === Number(row.id))
  if (!target) return
  expireTarget.value = target
  resetExpireForm(target)
  expireOpen.value = true
}

function openBatchExpire(): void {
  expireTarget.value = null
  resetExpireForm(null)
  expireOpen.value = true
}

async function submitExpire(): Promise<void> {
  expireBusy.value = true
  expireError.value = ''
  const reason = expireForm.reason || undefined
  try {
    if (expireTarget.value) {
      const id = expireTarget.value.id
      if (expireForm.mode === 'EXTEND') {
        await usersApi.renew(id, { days: expireForm.days, reason })
      } else {
        await usersApi.setExpire(id, expireForm.expireAt || null, reason)
      }
    } else {
      const ids = selectedKeys.value.map(Number)
      if (!ids.length) throw new Error('请先勾选要处理的账号')
      if (expireForm.mode === 'EXTEND') {
        await usersApi.batchExpire({ userIds: ids, mode: 'EXTEND', days: expireForm.days, reason })
      } else {
        await usersApi.batchExpire({
          userIds: ids,
          mode: 'SET',
          expireAt: expireForm.expireAt || null,
          reason,
        })
      }
      selectedKeys.value = []
    }
    store.notify(
      expireForm.mode === 'EXTEND'
        ? `已顺延 ${expireForm.days} 天`
        : expireForm.expireAt
          ? '有效期已更新'
          : '已恢复为永久有效',
      'success',
    )
    expireOpen.value = false
    await users.reload()
  } catch (err) {
    expireError.value = errorMessage(err)
  } finally {
    expireBusy.value = false
  }
}

/* ------------------------------------------------------------------ 表格 */
const columns: TableColumn[] = [
  { key: 'account', title: '登录账号', primary: true, minWidth: 140 },
  { key: 'name', title: '姓名', width: 110 },
  { key: 'identity', title: '身份', width: 96 },
  { key: 'deptId', title: '部门', width: 130 },
  { key: 'teamId', title: '班组', width: 110 },
  { key: 'employeeNo', title: '工号', width: 100 },
  { key: 'phone', title: '手机号', width: 130 },
  { key: 'expireAt', title: '有效期', width: 150 },
  { key: 'lastLoginAt', title: '最近登录', width: 150 },
  { key: 'status', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 300, align: 'right' },
]

/** 当前页里已到期 / 即将到期的数量，供顶部提示 */
const expiringCount = computed(
  () =>
    users.data.value.list.filter((item) =>
      ['SOON', 'EXPIRED'].includes(item.accountState?.state ?? ''),
    ).length,
)

/** 表格 `row` 在模板里是 `Record<string, unknown>`，这里统一收窄一次 */
function expireText(row: Record<string, unknown>): string {
  return formatExpire(row.expireAt as string | null | undefined)
}

function expireTag(row: Record<string, unknown>): { tone: StatusTone; text: string } | null {
  const state = (row.accountState as AccountState | undefined)?.state
  if (!state) return null
  const daysLeft = (row.accountState as AccountState).daysLeft
  return {
    tone: EXPIRY_TONE[state],
    text: state === 'SOON' && typeof daysLeft === 'number' ? `还剩 ${daysLeft} 天` : EXPIRY_LABEL[state],
  }
}

const activeCount = computed(() => users.data.value.list.filter((item) => item.status === 'ACTIVE').length)
const lockedCount = computed(() => users.data.value.list.filter((item) => Boolean(item.lockedUntil)).length)

onMounted(reloadAll)
</script>

<template>
  <CfgLayout
    page-id="SYS-03"
    :loading="users.loading.value"
    :error="users.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <AppTag tone="done">{{ activeCount }} 启用</AppTag>
      <AppTag v-if="lockedCount" tone="warning">{{ lockedCount }} 锁定</AppTag>
      <AppTag v-if="expiringCount" tone="delay">{{ expiringCount }} 有效期告警</AppTag>
      <AppTag tone="neutral">共 {{ users.data.value.total }} 人</AppTag>
      <span class="cfg-muted">账号、身份与数据可见范围；密码仅保存哈希，界面不展示。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新增用户</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">筛选条件</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <CfgField label="关键字" hint="账号 / 姓名 / 手机号">
              <input
                v-model="filters.keyword"
                class="cfg-input"
                type="search"
                placeholder="输入后回车"
                @keyup.enter="applyFilters"
              />
            </CfgField>
            <CfgField label="所属部门">
              <select v-model="filters.deptId" class="cfg-select" @change="applyFilters">
                <option value="">全部部门</option>
                <option v-for="item in flatDepts" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="身份">
              <select v-model="filters.identity" class="cfg-select" @change="applyFilters">
                <option value="">全部身份</option>
                <option v-for="item in IDENTITIES" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="状态">
              <select v-model="filters.status" class="cfg-select" @change="applyFilters">
                <option value="">全部状态</option>
                <option value="ACTIVE">启用</option>
                <option value="DISABLED">停用</option>
              </select>
            </CfgField>
            <CfgField label="有效期" hint="到期后账号将无法使用">
              <select v-model="filters.expireState" class="cfg-select" @change="applyFilters">
                <option value="">全部有效期</option>
                <option v-for="item in EXPIRE_STATES" :key="item.value" :value="item.value">
                  {{ item.label }}
                </option>
              </select>
            </CfgField>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="filter" block @click="applyFilters">查询</CfgButton>
              <CfgButton variant="ghost" icon="reset" @click="resetFilters">重置</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">身份说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>管理员</span>
            <span class="cfg-muted">全部配置权限</span>
          </div>
          <div class="cfg-row">
            <span>管理者</span>
            <span class="cfg-muted">审批与排产</span>
          </div>
          <div class="cfg-row">
            <span>员工</span>
            <span class="cfg-muted">仅报工与查看自己的任务</span>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        用户列表
        <span class="cfg-muted">共 {{ users.data.value.total }} 条</span>
        <CfgButton
          v-if="batchCount"
          variant="primary"
          icon="edit"
          @click="openBatchExpire"
        >
          批量设置有效期（{{ batchCount }}）
        </CfgButton>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="users.data.value.list as unknown as Record<string, unknown>[]"
          :columns="columns"
          row-key="id"
          selectable
          :selected-keys="selectedKeys"
          :loading="users.loading.value"
          testid="sys-03-user-table"
          :empty="{ type: 'default', title: '没有匹配的用户', description: '换个筛选条件，或新增一个用户' }"
          @update:selected-keys="selectedKeys = $event"
        >
          <template #cell-account="{ row }">
            <div class="cfg-stack" style="gap: 0">
              <span class="cfg-mono" style="font-weight: 600">{{ row.account }}</span>
              <span class="cfg-field__hint">{{ row.email ?? '未填邮箱' }}</span>
            </div>
          </template>
          <template #cell-identity="{ value }">
            <AppTag :tone="value === 'ADMIN' ? 'running' : value === 'MANAGER' ? 'done' : 'neutral'" size="sm">
              {{ identityLabel(String(value)) }}
            </AppTag>
          </template>
          <template #cell-deptId="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ? deptMap[Number(value)] ?? `#${value}` : '未分配' }}</span>
          </template>
          <template #cell-teamId="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ? teamMap[Number(value)] ?? `#${value}` : '未分配' }}</span>
          </template>
          <template #cell-employeeNo="{ value }">
            <span :class="value ? 'cfg-mono' : 'cfg-muted'">{{ value ?? '-' }}</span>
          </template>
          <template #cell-phone="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ value ?? '-' }}</span>
          </template>
          <template #cell-lastLoginAt="{ value }">
            <span class="cfg-muted">{{ formatDateTime(value) }}</span>
          </template>
          <template #cell-expireAt="{ row }">
            <div class="cfg-stack" style="gap: 2px">
              <span :class="row.expireAt ? 'cfg-mono' : 'cfg-muted'">{{ expireText(row) }}</span>
              <AppTag v-if="expireTag(row)" :tone="expireTag(row)?.tone ?? 'neutral'" size="sm">
                {{ expireTag(row)?.text }}
              </AppTag>
            </div>
          </template>
          <template #cell-status="{ value }">
            <AppTag :tone="value === 'ACTIVE' ? 'done' : 'idle'" dot>
              {{ value === 'ACTIVE' ? '启用' : '停用' }}
            </AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" icon="edit" @click.stop="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="brand" icon="save" @click.stop="openExpire(row)">续费</CfgAction>
              <CfgAction
                :tone="row.status === 'ACTIVE' ? 'warn' : 'neutral'"
                icon="power"
                @click.stop="askToggle(row)"
              >
                {{ row.status === 'ACTIVE' ? '停用' : '启用' }}
              </CfgAction>
              <CfgAction tone="danger" icon="trash" @click.stop="askDelete(row)">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="display: flex; justify-content: flex-end; padding: var(--sp-2) 0 0">
          <AppPagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="users.data.value.total"
            @change="selectedKeys = []; users.reload()"
          />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">账号规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>账号唯一</span>
            <span class="cfg-muted">同租户内不可重复</span>
          </div>
          <div class="cfg-row">
            <span>密码策略</span>
            <span class="cfg-muted">≥ 6 位，建议含大小写</span>
          </div>
          <div class="cfg-row">
            <span>失败锁定</span>
            <span class="cfg-muted">连续 5 次错误锁定 15 分钟</span>
          </div>
          <div class="cfg-row">
            <span>账号配额</span>
            <RouterLink class="cfg-link" to="/sys/SYS-01">查看用量</RouterLink>
          </div>
          <div class="cfg-row">
            <span>IP 限制</span>
            <RouterLink class="cfg-link" to="/sys/SYS-07">前往配置</RouterLink>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑用户 · ${editing.account}` : '新增用户'"
    :width="640"
    :loading="saving"
    show-footer
    :confirm-text="editing ? '保存修改' : '创建用户'"
    @close="drawerOpen = false"
    @confirm="save"
  >
    <div class="cfg-stack">
      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="登录账号" required>
            <input v-model="form.account" class="cfg-input" placeholder="字母+数字，如 zhang001" :readonly="Boolean(editing)" />
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="姓名" required>
            <input v-model="form.name" class="cfg-input" placeholder="真实姓名" />
          </CfgField>
        </div>
      </div>

      <CfgField
        :label="editing ? '重置密码' : '初始密码'"
        :required="!editing"
        :hint="editing ? '留空表示不修改密码' : '至少 6 位，首次登录建议修改'"
      >
        <input v-model="form.password" class="cfg-input" type="password" placeholder="••••••" autocomplete="new-password" />
      </CfgField>

      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="手机号">
            <input v-model="form.phone" class="cfg-input" placeholder="选填" />
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="邮箱">
            <input v-model="form.email" class="cfg-input" placeholder="选填" />
          </CfgField>
        </div>
      </div>

      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="身份" hint="决定默认权限范围">
            <select v-model="form.identity" class="cfg-select">
              <option v-for="item in IDENTITIES" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="工号" hint="关联计件工人的工号">
            <input v-model="form.employeeNo" class="cfg-input" placeholder="选填" />
          </CfgField>
        </div>
      </div>

      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="所属部门">
            <select v-model="form.deptId" class="cfg-select">
              <option value="">未分配</option>
              <option v-for="item in flatDepts" :key="item.id" :value="item.id">{{ item.label }}</option>
            </select>
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="所属班组">
            <select v-model="form.teamId" class="cfg-select">
              <option value="">未分配</option>
              <option v-for="item in teams.data.value.list" :key="item.id" :value="item.id">{{ item.name }}</option>
            </select>
          </CfgField>
        </div>
      </div>

      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="登录范围">
            <select v-model="form.loginScope" class="cfg-select">
              <option v-for="item in SCOPES" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="默认终端">
            <select v-model="form.defaultDevice" class="cfg-select">
              <option v-for="item in DEVICES" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="状态">
            <select v-model="form.status" class="cfg-select">
              <option value="ACTIVE">启用</option>
              <option value="DISABLED">停用</option>
            </select>
          </CfgField>
        </div>
      </div>

      <CfgField label="分配角色" hint="可多选，权限取并集">
        <div class="cfg-taglist">
          <label v-for="role in roles.data.value.list" :key="role.id" class="cfg-check">
            <input
              type="checkbox"
              :checked="form.roleIds.includes(role.id)"
              @change="toggleRole(role.id)"
            />
            <span>{{ role.name }}</span>
          </label>
          <span v-if="roles.data.value.list.length === 0" class="cfg-muted">暂无可分配角色</span>
        </div>
      </CfgField>
      <div v-if="form.roleIds.length" class="cfg-muted" style="font-size: var(--fs-12)">
        已选：{{ form.roleIds.map((id) => roleMap[id] ?? `#${id}`).join('、') }}
      </div>

      <div v-if="editing" class="cfg-panel" style="margin: 0">
        <div class="cfg-panel__head">安全信息（只读）</div>
        <div class="cfg-panel__body">
          <div class="sys-kv-grid">
            <div class="cfg-kv">
              <span class="cfg-kv__label">密码更新时间</span>
              <span class="cfg-kv__value">{{ formatDateTime(editing.pwdUpdatedAt) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">连续失败次数</span>
              <span class="cfg-kv__value">{{ editing.failedCount ?? 0 }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">锁定至</span>
              <span class="cfg-kv__value">{{ editing.lockedUntil ? formatDateTime(editing.lockedUntil) : '未锁定' }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">最近登录时间</span>
              <span class="cfg-kv__value">{{ formatDateTime(editing.lastLoginAt) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">最近登录 IP</span>
              <span class="cfg-kv__value cfg-mono">{{ editing.lastLoginIp ?? '-' }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">员工档案 ID</span>
              <span class="cfg-kv__value">{{ editing.employeeId ?? '-' }}</span>
            </div>
          </div>
        </div>
      </div>

      <div v-if="formError" class="cfg-alert">
        <span class="cfg-alert__text">{{ formError }}</span>
      </div>
    </div>
  </AppDrawer>

  <AppModal
    :open="Boolean(pending)"
    :title="pending?.kind === 'delete' ? '删除用户' : '变更账号状态'"
    :confirm-text="pending?.kind === 'delete' ? '删除' : '确定'"
    :confirm-variant="pending?.kind === 'delete' ? 'danger' : 'primary'"
    :loading="busy"
    @close="pending = null"
    @confirm="confirmPending"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      <template v-if="pending?.kind === 'delete'">
        确定删除「{{ pending.user.name }}（{{ pending.user.account }}）」？其报工与审批记录会保留，但账号立即失效。
      </template>
      <template v-else>
        确定将「{{ pending?.user.name }}」{{ pending?.user.status === 'ACTIVE' ? '停用' : '启用' }}吗？
        {{ pending?.user.status === 'ACTIVE' ? '停用后无法登录系统。' : '启用后可正常登录。' }}
      </template>
    </p>
  </AppModal>

  <AppModal
    :open="expireOpen"
    :title="
      expireTarget
        ? `续费 / 设置有效期 · ${expireTarget.account}`
        : `批量设置有效期（${batchCount} 个账号）`
    "
    confirm-text="确认"
    :loading="expireBusy"
    @close="expireOpen = false"
    @confirm="submitExpire"
  >
    <div class="cfg-stack">
      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="操作方式" hint="顺延不改变历史，覆盖即重设">
            <select v-model="expireForm.mode" class="cfg-select">
              <option value="EXTEND">顺延天数</option>
              <option value="SET">指定到期日</option>
            </select>
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField v-if="expireForm.mode === 'EXTEND'" label="顺延天数">
            <select v-model.number="expireForm.days" class="cfg-select">
              <option v-for="day in RENEW_DAYS" :key="day" :value="day">{{ day }} 天</option>
            </select>
          </CfgField>
          <CfgField v-else label="到期日" hint="留空表示恢复永久有效">
            <input v-model="expireForm.expireAt" class="cfg-input" type="date" />
          </CfgField>
        </div>
      </div>
      <CfgField label="备注" hint="会写入操作日志，便于对账">
        <input v-model="expireForm.reason" class="cfg-input" placeholder="如：客户续费一年" />
      </CfgField>
      <div class="cfg-muted" style="font-size: var(--fs-12)">
        顺延基准取「当前有效期」与「今天」中较晚的一个，因此已过期账号续费后立即恢复可用。
      </div>
      <div v-if="expireTarget" class="cfg-muted" style="font-size: var(--fs-12)">
        当前有效期：{{ formatExpire(expireTarget.expireAt) }}
        <span v-if="expireTarget.accountState">
          · {{ EXPIRY_LABEL[expireTarget.accountState.state] }}
        </span>
      </div>
      <div v-if="expireError" class="cfg-alert">
        <span class="cfg-alert__text">{{ expireError }}</span>
      </div>
    </div>
  </AppModal>
</template>
