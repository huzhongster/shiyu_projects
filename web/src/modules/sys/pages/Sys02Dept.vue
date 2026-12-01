<script setup lang="ts">
/**
 * SYS-02 部门管理
 *
 * 左：部门树（缩进 + 用户数）；中：部门/班组表格；右：新建/编辑表单。
 * 字段来自 `dept`（parentId/code/name/level/levelPath/leaderUserId/sortNo/status）
 * 与 `team`（code/name/deptId/leaderEmployeeId/status）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { deptsApi, teamsApi, usersApi } from '@/services/sysApi'
import type { Dept, SysUser, Team } from '@/services/sysApi'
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

const blankUsers = { list: [] as SysUser[], total: 0, page: 1, pageSize: 200, totalPages: 1 }

const tree = useAsyncData(() => deptsApi.tree(), [] as Dept[])
const teams = useAsyncData(() => teamsApi.list({ pageSize: 200 }), {
  list: [] as Team[],
  total: 0,
  page: 1,
  pageSize: 200,
  totalPages: 1,
})
const users = useAsyncData(() => usersApi.list({ pageSize: 200 }), blankUsers)

const loading = computed(() => tree.loading.value || teams.loading.value || users.loading.value)
const failure = computed(() => tree.error.value || teams.error.value || users.error.value)

const tab = ref<'dept' | 'team'>('dept')
const activeDeptId = ref<number | null>(null)

/** 扁平化的部门列表（带缩进层级），供表格与父级下拉使用。 */
interface FlatDept extends Dept {
  depth: number
  userCount: number
}

const flatDepts = computed<FlatDept[]>(() => {
  const counts: Record<number, number> = {}
  users.data.value.list.forEach((user) => {
    if (user.deptId) counts[user.deptId] = (counts[user.deptId] ?? 0) + 1
  })
  const rows: FlatDept[] = []
  const walk = (nodes: Dept[], depth: number): void => {
    nodes.forEach((node) => {
      rows.push({ ...node, depth, userCount: counts[node.id] ?? 0 })
      if (node.children?.length) walk(node.children, depth + 1)
    })
  }
  walk(tree.data.value, 0)
  return rows
})

/** 左树选中后过滤表格（含下级）。 */
const visibleDepts = computed(() => {
  const rootId = activeDeptId.value
  if (!rootId) return flatDepts.value
  const root = flatDepts.value.find((item) => item.id === rootId)
  if (!root) return flatDepts.value
  const prefix = root.levelPath ?? ''
  return flatDepts.value.filter((item) => item.id === rootId || (prefix && (item.levelPath ?? '').startsWith(prefix)))
})

const visibleTeams = computed(() => {
  if (!activeDeptId.value) return teams.data.value.list
  return teams.data.value.list.filter((team) => team.deptId === activeDeptId.value)
})

const userMap = computed<Record<number, SysUser>>(() => {
  const map: Record<number, SysUser> = {}
  users.data.value.list.forEach((user) => {
    map[user.id] = user
  })
  return map
})

const deptMap = computed<Record<number, Dept>>(() => {
  const map: Record<number, Dept> = {}
  flatDepts.value.forEach((item) => {
    map[item.id] = item
  })
  return map
})

function userName(id: number | null | undefined): string {
  if (!id) return '未指定'
  const user = userMap.value[id]
  return user ? `${user.name}（${user.account}）` : `#${id}`
}

/* ------------------------------------------------------------------ 表单 */
const deptForm = reactive({
  parentId: '' as string | number,
  code: '',
  name: '',
  leaderUserId: '' as string | number,
  sortNo: '1',
  status: 'ACTIVE',
  remark: '',
})

const teamForm = reactive({
  code: '',
  name: '',
  deptId: '' as string | number,
  leaderEmployeeId: '' as string | number,
  status: 'ACTIVE',
  remark: '',
})

const editingDept = ref<Dept | null>(null)
const editingTeam = ref<Team | null>(null)
const saving = ref(false)
const formError = ref('')

const deptOptions = computed(() => flatDepts.value.map((item) => ({ id: item.id, label: `${'—'.repeat(item.depth)} ${item.name}` })))

function resetDeptForm(): void {
  editingDept.value = null
  formError.value = ''
  deptForm.parentId = activeDeptId.value ?? ''
  deptForm.code = ''
  deptForm.name = ''
  deptForm.leaderUserId = ''
  deptForm.sortNo = '1'
  deptForm.status = 'ACTIVE'
  deptForm.remark = ''
}

function resetTeamForm(): void {
  editingTeam.value = null
  formError.value = ''
  teamForm.code = ''
  teamForm.name = ''
  teamForm.deptId = activeDeptId.value ?? ''
  teamForm.leaderEmployeeId = ''
  teamForm.status = 'ACTIVE'
  teamForm.remark = ''
}

function editDept(row: Record<string, unknown>): void {
  const target = flatDepts.value.find((item) => item.id === Number(row.id))
  if (!target) return
  editingDept.value = target
  formError.value = ''
  deptForm.parentId = target.parentId ?? ''
  deptForm.code = target.code
  deptForm.name = target.name
  deptForm.leaderUserId = target.leaderUserId ?? ''
  deptForm.sortNo = String(target.sortNo ?? 1)
  deptForm.status = target.status ?? 'ACTIVE'
  deptForm.remark = target.remark ?? ''
}

function editTeam(row: Record<string, unknown>): void {
  const target = teams.data.value.list.find((item) => item.id === Number(row.id))
  if (!target) return
  editingTeam.value = target
  formError.value = ''
  teamForm.code = target.code
  teamForm.name = target.name
  teamForm.deptId = target.deptId ?? ''
  teamForm.leaderEmployeeId = target.leaderEmployeeId ?? ''
  teamForm.status = target.status ?? 'ACTIVE'
  teamForm.remark = target.remark ?? ''
}

async function saveDept(): Promise<void> {
  if (!deptForm.code.trim() || !deptForm.name.trim()) {
    formError.value = '部门编码与名称必填'
    return
  }
  saving.value = true
  formError.value = ''
  const payload = {
    parentId: deptForm.parentId === '' ? null : Number(deptForm.parentId),
    code: deptForm.code.trim(),
    name: deptForm.name.trim(),
    leaderUserId: deptForm.leaderUserId === '' ? null : Number(deptForm.leaderUserId),
    sortNo: Number(deptForm.sortNo) || 1,
    status: deptForm.status,
    remark: deptForm.remark || null,
  }
  try {
    if (editingDept.value) await deptsApi.update(editingDept.value.id, payload)
    else await deptsApi.create(payload)
    store.notify(editingDept.value ? '部门已更新' : '部门已创建', 'success')
    resetDeptForm()
    await Promise.all([tree.reload(), users.reload()])
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

async function saveTeam(): Promise<void> {
  if (!teamForm.code.trim() || !teamForm.name.trim()) {
    formError.value = '班组编码与名称必填'
    return
  }
  saving.value = true
  formError.value = ''
  const payload = {
    code: teamForm.code.trim(),
    name: teamForm.name.trim(),
    deptId: teamForm.deptId === '' ? null : Number(teamForm.deptId),
    leaderEmployeeId: teamForm.leaderEmployeeId === '' ? null : Number(teamForm.leaderEmployeeId),
    status: teamForm.status,
    remark: teamForm.remark || null,
  }
  try {
    if (editingTeam.value) await teamsApi.update(editingTeam.value.id, payload)
    else await teamsApi.create(payload)
    store.notify(editingTeam.value ? '班组已更新' : '班组已创建', 'success')
    resetTeamForm()
    await teams.reload()
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

/* ------------------------------------------------------------------ 删除 */
const pending = ref<{ kind: 'dept' | 'team'; id: number; label: string } | null>(null)
const deleting = ref(false)

async function confirmDelete(): Promise<void> {
  const target = pending.value
  if (!target) return
  deleting.value = true
  try {
    if (target.kind === 'dept') await deptsApi.remove(target.id)
    else await teamsApi.remove(target.id)
    pending.value = null
    store.notify('已删除', 'success')
    if (target.kind === 'dept') await tree.reload()
    else await teams.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

/* ------------------------------------------------------------------ 表格列 */
const deptColumns: TableColumn[] = [
  { key: 'name', title: '部门名称', primary: true, minWidth: 200 },
  { key: 'code', title: '部门编码', width: 130 },
  { key: 'level', title: '层级', width: 70, align: 'center' },
  { key: 'leaderUserId', title: '负责人', width: 170 },
  { key: 'userCount', title: '成员', width: 70, align: 'right' },
  { key: 'sortNo', title: '排序', width: 70, align: 'right' },
  { key: 'status', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 170, align: 'right' },
]

const teamColumns: TableColumn[] = [
  { key: 'name', title: '班组名称', primary: true, minWidth: 180 },
  { key: 'code', title: '班组编码', width: 130 },
  { key: 'deptId', title: '所属部门', width: 160 },
  { key: 'leaderEmployeeId', title: '组长工号', width: 110 },
  { key: 'status', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 170, align: 'right' },
]

const tabItems = computed(() => [
  { key: 'dept', label: '部门', count: flatDepts.value.length },
  { key: 'team', label: '班组', count: teams.data.value.total },
])

watch(tab, () => {
  if (tab.value === 'dept') resetDeptForm()
  else resetTeamForm()
})

function reloadAll(): void {
  void tree.reload()
  void teams.reload()
  void users.reload()
}

onMounted(reloadAll)
</script>

<template>
  <CfgLayout page-id="SYS-02" :loading="loading" :error="failure" @retry="reloadAll">
    <template #head>
      <AppTag tone="neutral">{{ flatDepts.length }} 个部门</AppTag>
      <AppTag tone="neutral">{{ teams.data.value.total }} 个班组</AppTag>
      <span class="cfg-muted">部门层级决定数据范围（本部门 / 本部门及下级）与派工范围。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="tab === 'dept' ? resetDeptForm() : resetTeamForm()">
        新建{{ tab === 'dept' ? '部门' : '班组' }}
      </CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          组织架构
          <span class="cfg-muted">{{ flatDepts.length }}</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="sys-tree">
            <button
              type="button"
              class="sys-tree__row"
              :class="{ 'is-active': activeDeptId === null }"
              @click="activeDeptId = null"
            >
              <span class="sys-tree__name">全部部门</span>
              <span class="sys-tree__count">{{ flatDepts.length }}</span>
            </button>
            <button
              v-for="node in flatDepts"
              :key="node.id"
              type="button"
              class="sys-tree__row"
              :class="{ 'is-active': activeDeptId === node.id }"
              :style="{ paddingLeft: `${10 + node.depth * 14}px` }"
              @click="activeDeptId = node.id"
            >
              <span class="sys-tree__name">{{ node.name }}</span>
              <span class="sys-tree__code">{{ node.code }}</span>
              <span class="sys-tree__count">{{ node.userCount }}</span>
            </button>
            <div v-if="flatDepts.length === 0" class="cfg-empty">还没有部门，请在右侧新建</div>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <AppTabs v-model="tab" :items="tabItems" variant="pill" aria-label="部门或班组" />
        <span class="cfg-muted">
          {{ activeDeptId ? `已筛选：${deptMap[activeDeptId]?.name ?? ''}` : '全部数据' }}
        </span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          v-if="tab === 'dept'"
          :rows="visibleDepts as unknown as Record<string, unknown>[]"
          :columns="deptColumns"
          row-key="id"
          :loading="tree.loading.value"
          testid="sys-02-dept-table"
          :empty="{ type: 'default', title: '还没有部门', description: '点击右上角「新建部门」建立部门层级' }"
        >
          <template #cell-name="{ row }">
            <span :style="{ paddingLeft: `${Number((row as unknown as FlatDept).depth) * 14}px`, fontWeight: 600 }">
              {{ row.name }}
            </span>
          </template>
          <template #cell-code="{ value }">
            <span class="cfg-mono">{{ value }}</span>
          </template>
          <template #cell-level="{ value }">
            <AppTag tone="neutral" size="sm">L{{ value }}</AppTag>
          </template>
          <template #cell-leaderUserId="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ userName(Number(value) || null) }}</span>
          </template>
          <template #cell-status="{ value }">
            <AppTag :tone="value === 'ACTIVE' ? 'done' : 'idle'" dot>{{ value === 'ACTIVE' ? '启用' : '停用' }}</AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" icon="edit" @click.stop="editDept(row)">编辑</CfgAction>
              <CfgAction
                tone="danger"
                icon="trash"
                @click.stop="pending = { kind: 'dept', id: Number(row.id), label: String(row.name) }"
              >
                删除
              </CfgAction>
            </div>
          </template>
        </AppTable>

        <AppTable
          v-else
          :rows="visibleTeams as unknown as Record<string, unknown>[]"
          :columns="teamColumns"
          row-key="id"
          :loading="teams.loading.value"
          testid="sys-02-team-table"
          :empty="{ type: 'default', title: '还没有班组', description: '班组用于派工与绩效统计' }"
        >
          <template #cell-code="{ value }">
            <span class="cfg-mono">{{ value }}</span>
          </template>
          <template #cell-deptId="{ value }">
            <span :class="value ? '' : 'cfg-muted'">{{ deptMap[Number(value)]?.name ?? '未归属' }}</span>
          </template>
          <template #cell-leaderEmployeeId="{ value }">
            <span :class="value ? 'cfg-mono' : 'cfg-muted'">{{ value ?? '未指定' }}</span>
          </template>
          <template #cell-status="{ value }">
            <AppTag :tone="value === 'ACTIVE' ? 'done' : 'idle'" dot>{{ value === 'ACTIVE' ? '启用' : '停用' }}</AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops">
              <CfgAction tone="brand" icon="edit" @click.stop="editTeam(row)">编辑</CfgAction>
              <CfgAction
                tone="danger"
                icon="trash"
                @click.stop="pending = { kind: 'team', id: Number(row.id), label: String(row.name) }"
              >
                删除
              </CfgAction>
            </div>
          </template>
        </AppTable>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          {{ editingDept || editingTeam ? '编辑' : '新建' }}{{ tab === 'dept' ? '部门' : '班组' }}
          <span v-if="editingDept || editingTeam" class="cfg-muted">#{{ (editingDept ?? editingTeam)?.id }}</span>
        </div>
        <div class="cfg-panel__body">
          <div v-if="tab === 'dept'" class="cfg-stack">
            <CfgField label="上级部门" hint="留空表示顶级部门">
              <select v-model="deptForm.parentId" class="cfg-select">
                <option value="">（顶级）</option>
                <option v-for="item in deptOptions" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="部门编码" required hint="建议 D + 层级序号，如 D0101">
              <input v-model="deptForm.code" class="cfg-input" placeholder="D0101" />
            </CfgField>
            <CfgField label="部门名称" required>
              <input v-model="deptForm.name" class="cfg-input" placeholder="如：生产部" />
            </CfgField>
            <CfgField label="负责人" hint="用于审批与消息接收">
              <select v-model="deptForm.leaderUserId" class="cfg-select">
                <option value="">未指定</option>
                <option v-for="user in users.data.value.list" :key="user.id" :value="user.id">
                  {{ user.name }}（{{ user.account }}）
                </option>
              </select>
            </CfgField>
            <CfgField label="排序号" hint="数字越小越靠前">
              <input v-model="deptForm.sortNo" class="cfg-input" type="number" min="1" />
            </CfgField>
            <CfgField label="状态">
              <select v-model="deptForm.status" class="cfg-select">
                <option value="ACTIVE">启用</option>
                <option value="DISABLED">停用</option>
              </select>
            </CfgField>
            <CfgField label="备注">
              <textarea v-model="deptForm.remark" class="cfg-textarea" rows="2" placeholder="选填" />
            </CfgField>
            <div v-if="formError" class="cfg-field__error">{{ formError }}</div>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="save" :loading="saving" block @click="saveDept">
                {{ editingDept ? '保存修改' : '创建部门' }}
              </CfgButton>
              <CfgButton v-if="editingDept" variant="ghost" icon="reset" @click="resetDeptForm">取消</CfgButton>
            </div>
          </div>

          <div v-else class="cfg-stack">
            <CfgField label="所属部门">
              <select v-model="teamForm.deptId" class="cfg-select">
                <option value="">未归属</option>
                <option v-for="item in deptOptions" :key="item.id" :value="item.id">{{ item.label }}</option>
              </select>
            </CfgField>
            <CfgField label="班组编码" required>
              <input v-model="teamForm.code" class="cfg-input" placeholder="T01" />
            </CfgField>
            <CfgField label="班组名称" required>
              <input v-model="teamForm.name" class="cfg-input" placeholder="如：一号班组" />
            </CfgField>
            <CfgField label="组长员工 ID" hint="对应 employee.id，可留空">
              <input v-model="teamForm.leaderEmployeeId" class="cfg-input" type="number" min="1" placeholder="选填" />
            </CfgField>
            <CfgField label="状态">
              <select v-model="teamForm.status" class="cfg-select">
                <option value="ACTIVE">启用</option>
                <option value="DISABLED">停用</option>
              </select>
            </CfgField>
            <CfgField label="备注">
              <textarea v-model="teamForm.remark" class="cfg-textarea" rows="2" placeholder="选填" />
            </CfgField>
            <div v-if="formError" class="cfg-field__error">{{ formError }}</div>
            <div class="cfg-inline">
              <CfgButton variant="primary" icon="save" :loading="saving" block @click="saveTeam">
                {{ editingTeam ? '保存修改' : '创建班组' }}
              </CfgButton>
              <CfgButton v-if="editingTeam" variant="ghost" icon="reset" @click="resetTeamForm">取消</CfgButton>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">组织提示</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>层级上限</span>
            <span class="cfg-muted">建议 3 层以内</span>
          </div>
          <div class="cfg-row">
            <span>删除限制</span>
            <span class="cfg-muted">有下级或成员时会被拒绝</span>
          </div>
          <div class="cfg-row">
            <span>编码唯一</span>
            <span class="cfg-muted">同租户内不可重复</span>
          </div>
          <div class="cfg-row">
            <span>图标</span>
            <span class="cfg-muted"><CfgIcon name="layers" :size="14" /> 层级路径自动生成</span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="Boolean(pending)"
    title="确认删除"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pending = null"
    @confirm="confirmDelete"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除「{{ pending?.label }}」吗？删除后该{{ pending?.kind === 'dept' ? '部门' : '班组' }}将不再可选。
    </p>
    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pending = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDelete">删除</CfgButton>
    </template>
  </AppModal>
</template>
