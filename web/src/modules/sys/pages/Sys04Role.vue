<script setup lang="ts">
/**
 * SYS-04 角色与权限
 *
 * 左：角色列表；中：角色基本信息 + 权限矩阵（module:action）+ 字段级权限；
 * 字段来自 `role`（code/name/isBuiltin/isAdmin/defaultDevice/dataScope/status/sortNo）
 * 与 `role_permission` / `role_field`。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { dataScopeLabel, formatDateTime, rolesApi } from '@/services/sysApi'
import type { FieldPermission, PermissionModule, Role } from '@/services/sysApi'
import type { TableColumn } from '@/types/ui'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const store = useAppStore()

const DEVICES = [
  { value: 'WEB', label: '网页端' },
  { value: 'MOBILE', label: '移动端' },
  { value: 'PDA', label: 'PDA' },
]
const SCOPES = ['ALL', 'DEPT', 'DEPT_AND_CHILDREN', 'SELF']
const ENTITIES = ['work_order', 'work_report', 'wage', 'employee', 'customer', 'supplier']
const ACCESS = [
  { value: 'readonly', label: '只读' },
  { value: 'hidden', label: '隐藏' },
]

const roles = useAsyncData(() => rolesApi.list({ pageSize: 200 }), {
  list: [] as Role[],
  total: 0,
  page: 1,
  pageSize: 200,
  totalPages: 1,
})
const catalog = useAsyncData(() => rolesApi.catalog(), [] as PermissionModule[])

const activeId = ref<number | null>(null)
const detail = ref<Role | null>(null)
const loadingDetail = ref(false)
const permissions = ref<string[]>([])
const fieldRows = ref<FieldPermission[]>([])
const permDirty = ref(false)
const fieldDirty = ref(false)

const activeRole = computed(() => roles.data.value.list.find((item) => item.id === activeId.value) ?? null)

const form = reactive({
  code: '',
  name: '',
  defaultDevice: 'WEB',
  dataScope: 'ALL',
  status: 'ACTIVE',
  sortNo: '10',
  remark: '',
})
const savingForm = ref(false)
const savingPerm = ref(false)
const savingField = ref(false)
const formError = ref('')

/** 动作列：按目录中出现的顺序去重。 */
const actionColumns = computed(() => {
  const seen: string[] = []
  catalog.data.value.forEach((module) => {
    module.actions.forEach((action) => {
      if (!seen.includes(action.action)) seen.push(action.action)
    })
  })
  return seen
})

const totalCells = computed(() =>
  catalog.data.value.reduce((sum, module) => sum + module.actions.length, 0),
)

function has(module: string, action: string): boolean {
  return permissions.value.includes(`${module}:${action}`)
}

function toggle(module: string, action: string): void {
  const code = `${module}:${action}`
  const index = permissions.value.indexOf(code)
  if (index >= 0) permissions.value.splice(index, 1)
  else permissions.value.push(code)
  permDirty.value = true
}

function moduleCheckedCount(module: PermissionModule): number {
  return module.actions.filter((action) => has(module.module, action.action)).length
}

function toggleModule(module: PermissionModule): void {
  const all = moduleCheckedCount(module) === module.actions.length
  module.actions.forEach((action) => {
    const code = `${module.module}:${action.action}`
    const index = permissions.value.indexOf(code)
    if (all && index >= 0) permissions.value.splice(index, 1)
    if (!all && index < 0) permissions.value.push(code)
  })
  permDirty.value = true
}

async function openRole(role: Role): Promise<void> {
  if (permDirty.value || fieldDirty.value) {
    notifyGuard(role)
    return
  }
  activeId.value = role.id
  loadingDetail.value = true
  detail.value = null
  try {
    const data = await rolesApi.detail(role.id)
    detail.value = data
    permissions.value = Array.isArray(data.permissions) ? [...data.permissions] : []
    fieldRows.value = Array.isArray(data.fieldPermissions)
      ? data.fieldPermissions.map((item) => ({ ...item }))
      : []
    form.code = data.code
    form.name = data.name
    form.defaultDevice = data.defaultDevice ?? 'WEB'
    form.dataScope = data.dataScope?.type ?? 'ALL'
    form.status = data.status ?? 'ACTIVE'
    form.sortNo = String(data.sortNo ?? 10)
    form.remark = data.remark ?? ''
    formError.value = ''
    permDirty.value = false
    fieldDirty.value = false
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    loadingDetail.value = false
  }
}

/* ------------------------------------------------------------------ 未保存拦截 */
const guard = ref<Role | null>(null)

function notifyGuard(role: Role): void {
  guard.value = role
}

function discardAndSwitch(): void {
  const role = guard.value
  permDirty.value = false
  fieldDirty.value = false
  guard.value = null
  if (role) void openRole(role)
}

/* ------------------------------------------------------------------ 保存 */
async function saveForm(): Promise<void> {
  if (!activeId.value) return
  if (!form.code.trim() || !form.name.trim()) {
    formError.value = '角色编码与名称必填'
    return
  }
  savingForm.value = true
  formError.value = ''
  try {
    await rolesApi.update(activeId.value, {
      code: form.code.trim(),
      name: form.name.trim(),
      defaultDevice: form.defaultDevice,
      dataScope: { type: form.dataScope },
      status: form.status,
      sortNo: Number(form.sortNo) || 10,
      remark: form.remark || null,
    })
    store.notify('角色信息已保存', 'success')
    await roles.reload()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    savingForm.value = false
  }
}

async function savePermissions(): Promise<void> {
  if (!activeId.value) return
  savingPerm.value = true
  try {
    await rolesApi.setPermissions(activeId.value, [...permissions.value])
    store.notify(`已保存 ${permissions.value.length} 个权限点`, 'success')
    permDirty.value = false
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    savingPerm.value = false
  }
}

async function saveFieldPermissions(): Promise<void> {
  if (!activeId.value) return
  savingField.value = true
  try {
    await rolesApi.setFieldPermissions(
      activeId.value,
      fieldRows.value.filter((item) => item.entity && item.field),
    )
    store.notify('字段级权限已保存', 'success')
    fieldDirty.value = false
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    savingField.value = false
  }
}

function addFieldRow(): void {
  fieldRows.value.push({ entity: 'work_order', field: '', access: 'hidden' })
  fieldDirty.value = true
}

function removeFieldRow(index: number): void {
  fieldRows.value.splice(index, 1)
  fieldDirty.value = true
}

/* ------------------------------------------------------------------ 新建 / 删除 */
const createOpen = ref(false)
const creating = ref(false)
const createForm = reactive({
  code: '',
  name: '',
  defaultDevice: 'WEB',
  dataScope: 'ALL',
  sortNo: '20',
  remark: '',
})

function openCreate(): void {
  createForm.code = ''
  createForm.name = ''
  createForm.defaultDevice = 'WEB'
  createForm.dataScope = 'ALL'
  createForm.sortNo = '20'
  createForm.remark = ''
  formError.value = ''
  createOpen.value = true
}

async function createRole(): Promise<void> {
  if (!createForm.code.trim() || !createForm.name.trim()) {
    formError.value = '角色编码与名称必填'
    return
  }
  creating.value = true
  try {
    const created = await rolesApi.create({
      code: createForm.code.trim(),
      name: createForm.name.trim(),
      defaultDevice: createForm.defaultDevice,
      dataScope: { type: createForm.dataScope },
      sortNo: Number(createForm.sortNo) || 20,
      remark: createForm.remark || null,
    })
    createOpen.value = false
    store.notify('角色已创建', 'success')
    await roles.reload()
    if (created?.id) await openRole(created)
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    creating.value = false
  }
}

const deleteTarget = ref<Role | null>(null)
const deleting = ref(false)

async function removeRole(): Promise<void> {
  const target = deleteTarget.value
  if (!target) return
  deleting.value = true
  try {
    await rolesApi.remove(target.id)
    store.notify('角色已删除', 'success')
    deleteTarget.value = null
    if (activeId.value === target.id) {
      activeId.value = null
      detail.value = null
      permissions.value = []
      fieldRows.value = []
    }
    await roles.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

const fieldColumns: TableColumn[] = [
  { key: 'entity', title: '业务实体', width: 150 },
  { key: 'field', title: '字段名', minWidth: 180 },
  { key: 'access', title: '访问级别', width: 120 },
  { key: 'ops', title: '', width: 60, align: 'right' },
]

watch(permDirty, (value) => {
  if (value) store.notify('权限有未保存的修改', 'warning', 2200)
})

onMounted(async () => {
  void catalog.reload()
  await roles.reload()
  const first = roles.data.value.list[0]
  if (first) await openRole(first)
})

function reloadAll(): void {
  void catalog.reload()
  void roles.reload()
}
</script>

<template>
  <CfgLayout page-id="SYS-04" :loading="roles.loading.value" :error="roles.error.value" @retry="reloadAll()">
    <template #head>
      <AppTag tone="neutral">{{ roles.data.value.total }} 个角色</AppTag>
      <AppTag tone="neutral">{{ totalCells }} 个权限点</AppTag>
      <span class="cfg-muted">权限码格式 <span class="cfg-mono">module:action</span>，字段级权限可隐藏金额与成本。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建角色</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          角色列表
          <span class="cfg-muted">{{ roles.data.value.total }}</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-list">
            <button
              v-for="role in roles.data.value.list"
              :key="role.id"
              type="button"
              class="cfg-list__item"
              :class="{ 'is-active': activeId === role.id }"
              @click="openRole(role)"
            >
              <span class="cfg-list__icon"><CfgIcon name="user" :size="14" /></span>
              <span class="cfg-list__item-main">
                <span class="cfg-list__group">
                  {{ role.name }}
                  <AppTag v-if="role.isBuiltin" tone="neutral" size="sm">内置</AppTag>
                  <AppTag v-else-if="role.isAdmin" tone="running" size="sm">管理</AppTag>
                </span>
                <span class="cfg-list__item-sub">
                  <span class="cfg-mono">{{ role.code }}</span> · {{ dataScopeLabel(role.dataScope?.type) }}
                </span>
              </span>
            </button>
            <div v-if="roles.data.value.list.length === 0" class="cfg-empty">还没有角色</div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        角色信息
        <span v-if="activeRole" class="cfg-muted cfg-mono">#{{ activeRole.id }} · {{ activeRole.code }}</span>
      </div>
      <div class="cfg-panel__body">
        <div v-if="!activeId" class="cfg-empty">请从左侧选择一个角色</div>
        <div v-else class="cfg-stack">
          <div class="cfg-row">
            <div class="cfg-stack" style="flex: 1">
              <CfgField label="角色编码" required>
                <input v-model="form.code" class="cfg-input" :readonly="Boolean(detail?.isBuiltin)" />
              </CfgField>
            </div>
            <div class="cfg-stack" style="flex: 1">
              <CfgField label="角色名称" required>
                <input v-model="form.name" class="cfg-input" />
              </CfgField>
            </div>
            <div class="cfg-stack" style="flex: 1">
              <CfgField label="排序号">
                <input v-model="form.sortNo" class="cfg-input" type="number" min="1" />
              </CfgField>
            </div>
          </div>
          <div class="cfg-row">
            <div class="cfg-stack" style="flex: 1">
              <CfgField label="数据范围" hint="控制可查看的工单与报工">
                <select v-model="form.dataScope" class="cfg-select">
                  <option v-for="scope in SCOPES" :key="scope" :value="scope">{{ dataScopeLabel(scope) }}</option>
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
          <CfgField label="备注">
            <input v-model="form.remark" class="cfg-input" placeholder="选填" />
          </CfgField>
          <div v-if="formError" class="cfg-field__error">{{ formError }}</div>
          <div class="cfg-inline">
            <CfgButton variant="primary" icon="save" :loading="savingForm" @click="saveForm">保存角色信息</CfgButton>
            <CfgButton
              v-if="activeRole && !activeRole.isBuiltin"
              variant="ghost"
              icon="trash"
              @click="deleteTarget = activeRole"
            >
              删除角色
            </CfgButton>
            <span class="cfg-muted" style="margin-left: auto; font-size: var(--fs-12)">
              更新时间 {{ formatDateTime(detail?.updatedAt) }}
            </span>
          </div>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        功能权限
        <span class="cfg-muted">{{ permissions.length }} / {{ totalCells }} 已勾选</span>
        <div v-if="activeId" class="cfg-inline" style="margin-left: auto">
          <CfgButton variant="ghost" size="sm" icon="reset" @click="permissions = []">清空</CfgButton>
          <CfgButton variant="primary" size="sm" icon="save" :loading="savingPerm" @click="savePermissions">
            保存权限
          </CfgButton>
        </div>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <div v-if="loadingDetail" class="cfg-empty">加载权限中…</div>
        <div v-else-if="!activeId" class="cfg-empty">请先选择角色</div>
        <div v-else class="sys-matrix__wrap">
          <table class="sys-matrix">
            <thead>
              <tr>
                <th>模块</th>
                <th v-for="action in actionColumns" :key="action">{{ action }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="module in catalog.data.value" :key="module.module">
                <th scope="row" style="font-weight: 600">
                  <button type="button" class="cfg-link" :title="`全选/取消 ${module.name}`" @click="toggleModule(module)">
                    {{ module.name }}
                    <span class="cfg-muted">{{ moduleCheckedCount(module) }}/{{ module.actions.length }}</span>
                  </button>
                </th>
                <td
                  v-for="action in actionColumns"
                  :key="`${module.module}:${action}`"
                  :class="module.actions.some((item) => item.action === action) ? (has(module.module, action) ? 'is-on' : 'is-off') : ''"
                >
                  <template v-if="module.actions.some((item) => item.action === action)">
                    <input
                      type="checkbox"
                      :checked="has(module.module, action)"
                      :aria-label="`${module.name} ${action}`"
                      @change="toggle(module.module, action)"
                    />
                  </template>
                  <span v-else class="cfg-muted">·</span>
                </td>
              </tr>
              <tr v-if="catalog.data.value.length === 0">
                <td :colspan="actionColumns.length + 1" class="cfg-muted">权限目录为空（后端未返回）</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        字段级权限
        <span class="cfg-muted">隐藏 = 不返回该字段；只读 = 可见不可改</span>
        <div class="cfg-inline" style="margin-left: auto">
          <CfgButton variant="ghost" size="sm" icon="plus" :disabled="!activeId" @click="addFieldRow">添加规则</CfgButton>
          <CfgButton variant="primary" size="sm" icon="save" :loading="savingField" :disabled="!activeId" @click="saveFieldPermissions">
            保存
          </CfgButton>
        </div>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="fieldRows as unknown as Record<string, unknown>[]"
          :columns="fieldColumns"
          row-key="field"
          :show-index="false"
          testid="sys-04-field-table"
          :empty="{ type: 'default', title: '暂无字段级限制', description: '默认所有字段对当前角色可见' }"
        >
          <template #cell-entity="{ row, value }">
            <select v-model="row.entity" class="cfg-select" style="height: 26px" @change="fieldDirty = true">
              <option v-for="entity in ENTITIES" :key="entity" :value="entity">{{ entity }}</option>
              <option v-if="!ENTITIES.includes(String(value))" :value="value">{{ value }}</option>
            </select>
          </template>
          <template #cell-field="{ row }">
            <input
              v-model="row.field"
              class="cfg-input"
              style="height: 26px"
              placeholder="如 unit_price"
              @input="fieldDirty = true"
            />
          </template>
          <template #cell-access="{ row }">
            <select v-model="row.access" class="cfg-select" style="height: 26px" @change="fieldDirty = true">
              <option v-for="item in ACCESS" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </template>
          <template #cell-ops="{ row }">
            <CfgAction tone="danger" icon="trash" @click.stop="removeFieldRow(fieldRows.indexOf(row as unknown as FieldPermission))">
              移除
            </CfgAction>
          </template>
        </AppTable>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">权限概览</div>
        <div class="cfg-panel__body">
          <div class="cfg-stats">
            <div class="cfg-stat">
              <div class="cfg-stat__head">
                <span class="cfg-stat__icon"><CfgIcon name="grid" :size="15" /></span>
                <span class="cfg-stat__label">模块</span>
              </div>
              <span class="cfg-stat__value">{{ catalog.data.value.length }}</span>
            </div>
            <div class="cfg-stat">
              <div class="cfg-stat__head">
                <span class="cfg-stat__icon"><CfgIcon name="sliders" :size="15" /></span>
                <span class="cfg-stat__label">已勾选</span>
              </div>
              <span class="cfg-stat__value">{{ permissions.length }}</span>
            </div>
            <div class="cfg-stat">
              <div class="cfg-stat__head">
                <span class="cfg-stat__icon"><CfgIcon name="file" :size="15" /></span>
                <span class="cfg-stat__label">字段规则</span>
              </div>
              <span class="cfg-stat__value">{{ fieldRows.length }}</span>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">规则说明</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>内置角色</span>
            <span class="cfg-muted">不可删除，可改权限</span>
          </div>
          <div class="cfg-row">
            <span>已分配用户</span>
            <span class="cfg-muted">不可删除</span>
          </div>
          <div class="cfg-row">
            <span>数据范围</span>
            <span class="cfg-muted">与部门层级联动</span>
          </div>
          <div class="cfg-row">
            <span>权限生效</span>
            <span class="cfg-muted">保存后清缓存即时生效</span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="createOpen"
    title="新建角色"
    confirm-text="创建"
    :width="560"
    :loading="creating"
    @close="createOpen = false"
    @confirm="createRole"
  >
    <div class="cfg-stack">
      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="角色编码" required>
            <input v-model="createForm.code" class="cfg-input" placeholder="如 SHIFT_LEADER" />
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="角色名称" required>
            <input v-model="createForm.name" class="cfg-input" placeholder="如 班组长" />
          </CfgField>
        </div>
      </div>
      <div class="cfg-row">
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="数据范围">
            <select v-model="createForm.dataScope" class="cfg-select">
              <option v-for="scope in SCOPES" :key="scope" :value="scope">{{ dataScopeLabel(scope) }}</option>
            </select>
          </CfgField>
        </div>
        <div class="cfg-stack" style="flex: 1">
          <CfgField label="默认终端">
            <select v-model="createForm.defaultDevice" class="cfg-select">
              <option v-for="item in DEVICES" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </CfgField>
        </div>
      </div>
      <CfgField label="备注">
        <input v-model="createForm.remark" class="cfg-input" placeholder="选填" />
      </CfgField>
      <div v-if="formError" class="cfg-field__error">{{ formError }}</div>
    </div>
  </AppModal>

  <AppModal
    :open="Boolean(deleteTarget)"
    title="删除角色"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="deleteTarget = null"
    @confirm="removeRole"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除「{{ deleteTarget?.name }}」？若该角色已分配给用户，后端会拒绝删除。
    </p>
  </AppModal>

  <AppModal
    :open="Boolean(guard)"
    title="有未保存的修改"
    confirm-text="放弃并切换"
    cancel-text="留在当前角色"
    confirm-variant="danger"
    @close="guard = null"
    @confirm="discardAndSwitch"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      当前角色的权限修改尚未保存，切换到「{{ guard?.name }}」将丢失这些修改。
    </p>
  </AppModal>
</template>
