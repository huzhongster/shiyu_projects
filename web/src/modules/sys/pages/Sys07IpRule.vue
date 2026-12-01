<script setup lang="ts">
/**
 * SYS-07 IP 访问限制
 *
 * 左：访问规则列表（`ip_rule`：name/ruleType/cidrs/scope/enabled）；
 * 中：规则编辑表单 + 明细；右：用户级策略（`user_ip_policy`：userId/ipRuleId/bindIps/enabled）。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { ipRulesApi, userIpPoliciesApi, usersApi } from '@/services/sysApi'
import type { IpRule, SysUser, UserIpPolicy } from '@/services/sysApi'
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

const RULE_TYPES = [
  { value: 'ALLOW', label: '白名单（仅允许）' },
  { value: 'DENY', label: '黑名单（禁止）' },
]
const SCOPES = [
  { value: 'ALL', label: '全部功能' },
  { value: 'LOGIN', label: '仅登录' },
  { value: 'API', label: '仅接口调用' },
]

const rules = useAsyncData(() => ipRulesApi.list({ pageSize: 100 }), {
  list: [] as IpRule[],
  total: 0,
  page: 1,
  pageSize: 100,
  totalPages: 1,
})
const policies = useAsyncData(() => userIpPoliciesApi.list({ pageSize: 100 }), {
  list: [] as UserIpPolicy[],
  total: 0,
  page: 1,
  pageSize: 100,
  totalPages: 1,
})
const users = useAsyncData(() => usersApi.list({ pageSize: 200 }), {
  list: [] as SysUser[],
  total: 0,
  page: 1,
  pageSize: 200,
  totalPages: 1,
})

const activeId = ref<number | null>(null)
const activeRule = computed(() => rules.data.value.list.find((item) => item.id === activeId.value) ?? null)

const form = reactive({
  name: '',
  ruleType: 'ALLOW',
  cidrs: '',
  scope: 'ALL',
  enabled: true,
  remark: '',
})
const formError = ref('')
const saving = ref(false)
const creating = ref(false)

const userMap = computed<Record<number, SysUser>>(() => {
  const map: Record<number, SysUser> = {}
  users.data.value.list.forEach((user) => {
    map[user.id] = user
  })
  return map
})

const ruleMap = computed<Record<number, IpRule>>(() => {
  const map: Record<number, IpRule> = {}
  rules.data.value.list.forEach((rule) => {
    map[rule.id] = rule
  })
  return map
})

const allowCount = computed(() => rules.data.value.list.filter((rule) => rule.ruleType === 'ALLOW' && rule.enabled).length)
const emptyWhitelist = computed(() => allowCount.value === 0)

function selectRule(rule: IpRule): void {
  activeId.value = rule.id
  form.name = rule.name
  form.ruleType = rule.ruleType
  form.cidrs = (rule.cidrs ?? []).join('\n')
  form.scope = rule.scope ?? 'ALL'
  form.enabled = rule.enabled
  form.remark = rule.remark ?? ''
  formError.value = ''
  creating.value = false
}

function startCreate(): void {
  activeId.value = null
  creating.value = true
  form.name = ''
  form.ruleType = 'ALLOW'
  form.cidrs = '192.168.0.0/16'
  form.scope = 'ALL'
  form.enabled = true
  form.remark = ''
  formError.value = ''
}

function parseCidrs(text: string): string[] {
  return text
    .split(/[\n,;]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

async function save(): Promise<void> {
  if (!form.name.trim()) {
    formError.value = '规则名称必填'
    return
  }
  const cidrs = parseCidrs(form.cidrs)
  if (cidrs.length === 0) {
    formError.value = '请至少填写一条 IP 或网段'
    return
  }
  saving.value = true
  formError.value = ''
  const payload = {
    name: form.name.trim(),
    ruleType: form.ruleType,
    cidrs,
    scope: form.scope,
    enabled: form.enabled,
    remark: form.remark || null,
  }
  try {
    if (creating.value || !activeId.value) {
      const created = await ipRulesApi.create(payload)
      store.notify('访问规则已创建', 'success')
      await rules.reload()
      if (created?.id) {
        const target = rules.data.value.list.find((item) => item.id === created.id)
        if (target) selectRule(target)
      }
      creating.value = false
    } else {
      await ipRulesApi.update(activeId.value, payload)
      store.notify('访问规则已保存', 'success')
      await rules.reload()
    }
  } catch (err) {
    formError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

const deleteTarget = ref<IpRule | null>(null)
const deleting = ref(false)

async function removeRule(): Promise<void> {
  const target = deleteTarget.value
  if (!target) return
  deleting.value = true
  try {
    await ipRulesApi.remove(target.id)
    store.notify('规则已删除', 'success')
    deleteTarget.value = null
    if (activeId.value === target.id) {
      activeId.value = null
      startCreate()
    }
    await Promise.all([rules.reload(), policies.reload()])
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

/* ------------------------------------------------------------------ 用户策略 */
const policyOpen = ref(false)
const policySaving = ref(false)
const policyError = ref('')
const editingPolicy = ref<UserIpPolicy | null>(null)
const policyForm = reactive({
  userId: '' as string | number,
  ipRuleId: '' as string | number,
  bindIps: '',
  enabled: true,
})

function openPolicy(policy?: UserIpPolicy): void {
  editingPolicy.value = policy ?? null
  policyError.value = ''
  policyForm.userId = policy?.userId ?? ''
  policyForm.ipRuleId = policy?.ipRuleId ?? (activeId.value ?? '')
  policyForm.bindIps = (policy?.bindIps ?? []).join(', ')
  policyForm.enabled = policy?.enabled ?? true
  policyOpen.value = true
}

async function savePolicy(): Promise<void> {
  if (policyForm.userId === '') {
    policyError.value = '请选择用户'
    return
  }
  policySaving.value = true
  policyError.value = ''
  const payload = {
    userId: Number(policyForm.userId),
    ipRuleId: policyForm.ipRuleId === '' ? null : Number(policyForm.ipRuleId),
    bindIps: parseCidrs(policyForm.bindIps),
    enabled: policyForm.enabled,
  }
  try {
    if (editingPolicy.value) await userIpPoliciesApi.update(editingPolicy.value.id, payload)
    else await userIpPoliciesApi.create(payload)
    store.notify('用户策略已保存', 'success')
    policyOpen.value = false
    await policies.reload()
  } catch (err) {
    policyError.value = errorMessage(err)
  } finally {
    policySaving.value = false
  }
}

const policyDelete = ref<UserIpPolicy | null>(null)
const policyDeleting = ref(false)

async function removePolicy(): Promise<void> {
  const target = policyDelete.value
  if (!target) return
  policyDeleting.value = true
  try {
    await userIpPoliciesApi.remove(target.id)
    store.notify('策略已删除', 'success')
    policyDelete.value = null
    await policies.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    policyDeleting.value = false
  }
}

const policyColumns: TableColumn[] = [
  { key: 'userName', title: '用户', primary: true, minWidth: 140 },
  { key: 'ipRuleId', title: '绑定规则', width: 140 },
  { key: 'bindIps', title: '必绑 IP', minWidth: 160 },
  { key: 'enabled', title: '状态', width: 90 },
  { key: 'ops', title: '', width: 130, align: 'right' },
]

type PolicyRow = Record<string, unknown> & { raw: UserIpPolicy }

const policyRows = computed<PolicyRow[]>(() =>
  policies.data.value.list.map((item) => ({
    id: item.id,
    userName: userMap.value[item.userId]?.name ?? `#${item.userId}`,
    ipRuleId: item.ipRuleId ? ruleMap.value[item.ipRuleId]?.name ?? `#${item.ipRuleId}` : '不限',
    bindIps: (item.bindIps ?? []).join(', ') || '—',
    enabled: item.enabled,
    raw: item,
  })),
)

function rawPolicy(row: Record<string, unknown>): UserIpPolicy {
  return row.raw as UserIpPolicy
}

function reloadAll(): void {
  void rules.reload()
  void policies.reload()
  void users.reload()
}

onMounted(async () => {
  await Promise.all([rules.reload(), policies.reload(), users.reload()])
  const first = rules.data.value.list[0]
  if (first) selectRule(first)
  else startCreate()
})
</script>

<template>
  <CfgLayout
    page-id="SYS-07"
    :loading="rules.loading.value || policies.loading.value"
    :error="rules.error.value"
    @retry="reloadAll"
  >
    <template #head>
      <AppTag :tone="emptyWhitelist ? 'delay' : 'done'">
        {{ allowCount }} 条启用白名单
      </AppTag>
      <AppTag tone="neutral">{{ policies.data.value.total }} 条用户策略</AppTag>
      <span class="cfg-muted">未命中白名单的登录会被拒绝，并在登录日志中记录原因。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reloadAll">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="startCreate">新建规则</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          访问规则
          <span class="cfg-muted">{{ rules.data.value.total }}</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-list">
            <button
              v-for="rule in rules.data.value.list"
              :key="rule.id"
              type="button"
              class="cfg-list__item"
              :class="{ 'is-active': activeId === rule.id }"
              @click="selectRule(rule)"
            >
              <span class="cfg-list__icon"><CfgIcon name="layers" :size="14" /></span>
              <span class="cfg-list__item-main">
                <span class="cfg-list__group">
                  {{ rule.name }}
                  <AppTag :tone="rule.ruleType === 'ALLOW' ? 'done' : 'delay'" size="sm">
                    {{ rule.ruleType === 'ALLOW' ? '白名单' : '黑名单' }}
                  </AppTag>
                </span>
                <span class="cfg-list__item-sub cfg-mono">
                  {{ (rule.cidrs ?? []).slice(0, 2).join(', ') || '未配置网段' }}
                  <span v-if="(rule.cidrs ?? []).length > 2">+{{ (rule.cidrs ?? []).length - 2 }}</span>
                </span>
              </span>
              <AppTag :tone="rule.enabled ? 'done' : 'idle'" size="sm" dot />
            </button>
            <div v-if="rules.data.value.list.length === 0" class="cfg-empty">还没有访问规则</div>
          </div>
        </div>
      </div>

      <div v-if="emptyWhitelist" class="cfg-alert">
        <span class="cfg-alert__icon"><CfgIcon name="power" :size="14" /></span>
        <span class="cfg-alert__text">当前没有启用的白名单规则，所有 IP 均可访问。生产环境建议至少保留一条内网白名单。</span>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        {{ creating ? '新建访问规则' : `规则详情 · ${activeRule?.name ?? ''}` }}
        <AppTag v-if="activeRule" tone="neutral" size="sm" class="cfg-mono">#{{ activeRule.id }}</AppTag>
      </div>
      <div class="cfg-panel__body">
        <div class="cfg-stack">
          <div class="cfg-row">
            <div class="cfg-stack" style="flex: 2">
              <CfgField label="规则名称" required hint="如：办公网白名单">
                <input v-model="form.name" class="cfg-input" placeholder="请输入规则名称" />
              </CfgField>
            </div>
            <div class="cfg-stack" style="flex: 1">
              <CfgField label="规则类型">
                <select v-model="form.ruleType" class="cfg-select">
                  <option v-for="item in RULE_TYPES" :key="item.value" :value="item.value">{{ item.label }}</option>
                </select>
              </CfgField>
            </div>
            <div class="cfg-stack" style="flex: 1">
              <CfgField label="生效范围">
                <select v-model="form.scope" class="cfg-select">
                  <option v-for="item in SCOPES" :key="item.value" :value="item.value">{{ item.label }}</option>
                </select>
              </CfgField>
            </div>
          </div>

          <CfgField label="IP / 网段" required hint="每行一条，支持单 IP、CIDR（10.0.0.0/8）与范围写法">
            <textarea
              v-model="form.cidrs"
              class="cfg-textarea cfg-textarea--mono"
              rows="5"
              placeholder="127.0.0.1&#10;10.0.0.0/8&#10;192.168.0.0/16"
            />
          </CfgField>

          <div class="cfg-inline" style="gap: var(--sp-2); flex-wrap: wrap">
            <AppTag v-for="cidr in parseCidrs(form.cidrs)" :key="cidr" tone="neutral" size="sm" class="cfg-mono">
              {{ cidr }}
            </AppTag>
            <span v-if="parseCidrs(form.cidrs).length === 0" class="cfg-muted">尚未填写网段</span>
          </div>

          <div class="cfg-row">
            <div class="cfg-stack" style="flex: 1">
              <CfgField label="备注">
                <input v-model="form.remark" class="cfg-input" placeholder="选填" />
              </CfgField>
            </div>
            <label class="cfg-check" style="align-self: flex-end; padding-bottom: 6px">
              <input v-model="form.enabled" type="checkbox" />
              <span>启用该规则</span>
            </label>
          </div>

          <div v-if="formError" class="cfg-field__error">{{ formError }}</div>

          <div class="cfg-inline">
            <CfgButton variant="primary" icon="save" :loading="saving" @click="save">
              {{ creating ? '创建规则' : '保存规则' }}
            </CfgButton>
            <CfgButton v-if="activeRule" variant="ghost" icon="reset" @click="selectRule(activeRule)">还原</CfgButton>
            <CfgButton
              v-if="activeRule"
              variant="danger"
              icon="trash"
              @click="deleteTarget = activeRule"
            >
              删除规则
            </CfgButton>
          </div>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        已配置网段
        <span class="cfg-muted">保存后立即生效</span>
      </div>
      <div class="cfg-panel__body">
        <div v-if="rules.data.value.list.length === 0" class="cfg-empty">暂无规则</div>
        <div v-for="rule in rules.data.value.list" :key="`detail-${rule.id}`" class="cfg-row">
          <span class="cfg-inline" style="gap: 8px">
            <AppTag :tone="rule.ruleType === 'ALLOW' ? 'done' : 'delay'" size="sm">
              {{ rule.ruleType === 'ALLOW' ? '允许' : '禁止' }}
            </AppTag>
            <span style="font-weight: 600">{{ rule.name }}</span>
            <span class="cfg-muted cfg-mono" style="font-size: var(--fs-12)">{{ rule.scope }}</span>
          </span>
          <span class="cfg-inline" style="gap: 4px; flex-wrap: wrap; justify-content: flex-end">
            <AppTag v-for="cidr in rule.cidrs ?? []" :key="cidr" tone="neutral" size="sm" class="cfg-mono">{{ cidr }}</AppTag>
            <span v-if="(rule.cidrs ?? []).length === 0" class="cfg-muted">未配置</span>
          </span>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          用户级策略
          <div class="cfg-inline" style="margin-left: auto">
            <CfgButton variant="ghost" size="sm" icon="plus" @click="openPolicy()">新增</CfgButton>
          </div>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="policyRows"
            :columns="policyColumns"
            row-key="id"
            :loading="policies.loading.value"
            :show-index="false"
            testid="sys-07-policy-table"
            :empty="{ type: 'default', title: '暂无用户策略', description: '可按用户绑定固定 IP' }"
          >
            <template #cell-ipRuleId="{ value }">
              <span :class="value === '不限' ? 'cfg-muted' : ''">{{ value }}</span>
            </template>
            <template #cell-bindIps="{ value }">
              <span class="cfg-mono" style="font-size: var(--fs-12)">{{ value }}</span>
            </template>
            <template #cell-enabled="{ value }">
              <AppTag :tone="value ? 'done' : 'idle'" size="sm" dot>{{ value ? '启用' : '停用' }}</AppTag>
            </template>
            <template #cell-ops="{ row }">
              <div class="cfg-ops">
                <CfgAction tone="brand" icon="edit" @click.stop="openPolicy(rawPolicy(row))">编辑</CfgAction>
                <CfgAction tone="danger" icon="trash" @click.stop="policyDelete = rawPolicy(row)">删除</CfgAction>
              </div>
            </template>
          </AppTable>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">网段写法</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span class="cfg-mono">127.0.0.1</span>
            <span class="cfg-muted">单个 IP</span>
          </div>
          <div class="cfg-row">
            <span class="cfg-mono">10.0.0.0/8</span>
            <span class="cfg-muted">A 段内网</span>
          </div>
          <div class="cfg-row">
            <span class="cfg-mono">192.168.0.0/16</span>
            <span class="cfg-muted">办公网段</span>
          </div>
          <div class="cfg-row">
            <span class="cfg-mono">0.0.0.0/0</span>
            <span class="cfg-muted">全部来源（慎用）</span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="policyOpen"
    :title="editingPolicy ? '编辑用户策略' : '新增用户策略'"
    :width="560"
    confirm-text="保存"
    :loading="policySaving"
    @close="policyOpen = false"
    @confirm="savePolicy"
  >
    <div class="cfg-stack">
      <CfgField label="用户" required>
        <select v-model="policyForm.userId" class="cfg-select">
          <option value="">请选择用户</option>
          <option v-for="user in users.data.value.list" :key="user.id" :value="user.id">
            {{ user.name }}（{{ user.account }}）
          </option>
        </select>
      </CfgField>
      <CfgField label="绑定规则" hint="留空表示仅使用必绑 IP">
        <select v-model="policyForm.ipRuleId" class="cfg-select">
          <option value="">不绑定</option>
          <option v-for="rule in rules.data.value.list" :key="rule.id" :value="rule.id">{{ rule.name }}</option>
        </select>
      </CfgField>
      <CfgField label="必绑 IP" hint="逗号分隔，登录时来源 IP 必须匹配">
        <input v-model="policyForm.bindIps" class="cfg-input" placeholder="203.0.113.7, 203.0.113.8" />
      </CfgField>
      <label class="cfg-check">
        <input v-model="policyForm.enabled" type="checkbox" />
        <span>启用该策略</span>
      </label>
      <div v-if="policyError" class="cfg-field__error">{{ policyError }}</div>
    </div>
  </AppModal>

  <AppModal
    :open="Boolean(deleteTarget)"
    title="删除访问规则"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="deleteTarget = null"
    @confirm="removeRule"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除「{{ deleteTarget?.name }}」？绑定该规则的用户策略会同时失效。
    </p>
  </AppModal>

  <AppModal
    :open="Boolean(policyDelete)"
    title="删除用户策略"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="policyDeleting"
    @close="policyDelete = null"
    @confirm="removePolicy"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">确定删除该用户的 IP 策略？删除后用户不再受 IP 限制。</p>
  </AppModal>
</template>
