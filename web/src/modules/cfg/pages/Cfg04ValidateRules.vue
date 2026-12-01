<script setup lang="ts">
/**
 * CFG-04 表单校验规则
 * 表格 + 抽屉编辑；表达式为后端可解析的简单条件串（AND/OR/is_empty 等）。
 */
import { computed, onMounted, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { toRows, validateRulesApi } from '@/services/configApi'
import type { PageData, ValidateRule } from '@/services/configApi'
import type { TableColumn } from '@/types/ui'
import CfgAction from '../components/CfgAction.vue'
import CfgButton from '../components/CfgButton.vue'
import CfgLayout from '../components/CfgLayout.vue'
import CfgField from '../components/CfgField.vue'
import { ENTITY_OPTIONS, entityLabel } from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const blankPage: PageData<ValidateRule> = { list: [], total: 0, page: 1, pageSize: 200, totalPages: 1 }
const { data, loading, error, reload } = useAsyncData(() => validateRulesApi.list({}), blankPage)

const entity = ref('')
const page = ref(1)
const pageSize = ref(20)

const scoped = computed(() =>
  data.value.list.filter((rule) => !entity.value || rule.entity === entity.value),
)
const total = computed(() => scoped.value.length)
const pageRows = computed(() => scoped.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value))

watch(entity, () => {
  page.value = 1
})

const columns: TableColumn[] = [
  { key: 'name', title: '规则名称', primary: true, width: 200 },
  { key: 'entity', title: '适用实体', width: 130 },
  { key: 'code', title: '规则编码', width: 170 },
  { key: 'trigger', title: '触发时机', width: 100 },
  { key: 'level', title: '级别', width: 90 },
  { key: 'expression', title: '表达式', minWidth: 220 },
  { key: 'enabled', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 130 },
]

const drawerOpen = ref(false)
const editing = ref<ValidateRule | null>(null)
const saving = ref(false)
const drawerError = ref('')
const formError = ref('')

const form = ref({
  entity: 'work_order',
  code: '',
  name: '',
  trigger: 'SAVE',
  level: 'ERROR',
  expression: '',
  message: '',
  enabled: true,
})

const pendingDelete = ref<ValidateRule | null>(null)
const deleting = ref(false)

function findRule(row: Record<string, unknown>): ValidateRule | undefined {
  return data.value.list.find((rule) => rule.id === Number(row.id))
}

function openCreate(): void {
  editing.value = null
  drawerError.value = ''
  formError.value = ''
  form.value = {
    entity: entity.value || 'work_order',
    code: '',
    name: '',
    trigger: 'SAVE',
    level: 'ERROR',
    expression: '',
    message: '',
    enabled: true,
  }
  drawerOpen.value = true
}

function openEdit(row: Record<string, unknown>): void {
  const target = findRule(row)
  if (!target) return
  editing.value = target
  drawerError.value = ''
  formError.value = ''
  form.value = {
    entity: target.entity,
    code: target.code,
    name: target.name,
    trigger: target.trigger || 'SAVE',
    level: target.level || 'ERROR',
    expression: target.expression,
    message: target.message,
    enabled: target.enabled !== false,
  }
  drawerOpen.value = true
}

async function submit(): Promise<void> {
  formError.value = ''
  drawerError.value = ''
  if (!form.value.entity) {
    formError.value = '请选择适用实体'
    return
  }
  if (!form.value.code.trim()) {
    formError.value = '请填写规则编码'
    return
  }
  if (!form.value.expression.trim()) {
    formError.value = '请填写校验表达式'
    return
  }
  const payload: Record<string, unknown> = {
    entity: form.value.entity,
    code: form.value.code.trim(),
    name: form.value.name.trim(),
    trigger: form.value.trigger,
    level: form.value.level,
    expression: form.value.expression.trim(),
    message: form.value.message.trim() || '校验未通过',
    enabled: form.value.enabled,
  }
  saving.value = true
  const isEdit = Boolean(editing.value)
  try {
    if (editing.value) await validateRulesApi.update(editing.value.id, payload)
    else await validateRulesApi.create(payload)
    drawerOpen.value = false
    editing.value = null
    store.notify(isEdit ? '校验规则已更新' : '校验规则已创建', 'success')
    await reload()
  } catch (err) {
    drawerError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

async function toggleEnabled(row: Record<string, unknown>): Promise<void> {
  const target = findRule(row)
  if (!target) return
  try {
    await validateRulesApi.update(target.id, { enabled: !target.enabled })
    store.notify(target.enabled ? '规则已停用' : '规则已启用', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

async function confirmDelete(): Promise<void> {
  const target = pendingDelete.value
  if (!target) return
  deleting.value = true
  try {
    await validateRulesApi.remove(target.id)
    pendingDelete.value = null
    store.notify('校验规则已删除', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

onMounted(reload)
</script>

<template>
  <CfgLayout page-id="CFG-04" :loading="loading" :error="error" @retry="reload">
    <template #head>
      <span class="cfg-muted">保存/提交时按表达式校验表单，打断不合规的录入。</span>
    </template>
    <template #head-actions>
      <select v-model="entity" class="cfg-select" style="width: 180px">
        <option value="">全部实体</option>
        <option v-for="option in ENTITY_OPTIONS" :key="String(option.value)" :value="String(option.value)">
          {{ option.label }}
        </option>
      </select>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建校验规则</CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <span>校验规则</span>
        <span class="cfg-muted">共 {{ total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="toRows(pageRows)"
          :columns="columns"
          row-key="id"
          :loading="loading"
          :page-start="(page - 1) * pageSize"
          testid="cfg-04-table"
          :empty="{ type: 'default', title: '暂无校验规则', description: '点击右上角「新建校验规则」添加' }"
        >
          <template #cell-entity="{ value }">{{ entityLabel(value) }}</template>
          <template #cell-code="{ value }"><span class="cfg-mono">{{ value }}</span></template>
          <template #cell-expression="{ value }"><span class="cfg-mono">{{ value }}</span></template>
          <template #cell-level="{ value }">
            <AppTag :tone="value === 'ERROR' ? 'delay' : 'warning'">{{ value === 'ERROR' ? '阻断' : '警告' }}</AppTag>
          </template>
          <template #cell-enabled="{ row }">
            <AppTag :tone="row.enabled ? 'done' : 'idle'" dot>{{ row.enabled ? '已启用' : '已停用' }}</AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops cfg-ops--wide">
              <CfgAction tone="brand" icon="edit" @click.stop="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="warn" icon="power" @click.stop="toggleEnabled(row)">{{ row.enabled ? '停用' : '启用' }}</CfgAction>
              <CfgAction tone="danger" icon="trash" @click.stop="pendingDelete = findRule(row) ?? null">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="padding: var(--sp-2) var(--sp-3)">
          <AppPagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
        </div>
      </div>
    </div>
  </CfgLayout>

  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑校验规则 · ${editing.name || editing.code}` : '新建校验规则'"
    :width="640"
    show-footer
    confirm-text="保存"
    :loading="saving"
    @close="drawerOpen = false"
    @confirm="submit"
  >
    <div class="cfg-stack">
      <div class="cfg-inline" style="gap: var(--sp-3)">
        <CfgField label="适用实体" required>
          <select v-model="form.entity" class="cfg-select" style="width: 180px">
            <option v-for="option in ENTITY_OPTIONS" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="触发时机">
          <select v-model="form.trigger" class="cfg-select" style="width: 150px">
            <option value="SAVE">保存时</option>
            <option value="SUBMIT">提交时</option>
            <option value="APPROVE">审核时</option>
          </select>
        </CfgField>
        <CfgField label="校验级别">
          <select v-model="form.level" class="cfg-select" style="width: 150px">
            <option value="ERROR">阻断</option>
            <option value="WARN">警告</option>
          </select>
        </CfgField>
      </div>
      <CfgField label="规则编码" required hint="大写字母/数字/下划线，实体内唯一">
        <input v-model="form.code" class="cfg-input" :readonly="Boolean(editing)" placeholder="DEFECT_NEED_PHOTO" />
      </CfgField>
      <CfgField label="规则名称">
        <input v-model="form.name" class="cfg-input" placeholder="不良必须上传照片" />
      </CfgField>
      <CfgField label="校验表达式" required hint="条件成立表示校验不通过，例如：defectQty > 0 AND defectPhoto is_empty">
        <textarea v-model="form.expression" class="cfg-textarea" rows="4" placeholder="defectQty > 0 AND defectPhoto is_empty" />
      </CfgField>
      <CfgField label="不通过提示">
        <input v-model="form.message" class="cfg-input" placeholder="不良数大于 0 时必须上传现场照片" />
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
    title="删除校验规则"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pendingDelete = null"
    @confirm="confirmDelete"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除规则「{{ pendingDelete?.name || pendingDelete?.code }}」吗？删除后该实体不再执行此校验。
    </p>

    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pendingDelete = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDelete">删除</CfgButton>
    </template>
  </AppModal>
</template>
