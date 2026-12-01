<script setup lang="ts">
/**
 * CFG-05 打印模板
 * 表格 + 抽屉编辑（含变量提取与占位符预览）。
 */
import { computed, onMounted, ref, watch } from 'vue'

import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppModal from '@/components/ui/AppModal.vue'
import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { printTemplatesApi, toRows } from '@/services/configApi'
import type { PageData, PrintTemplate } from '@/services/configApi'
import type { TableColumn } from '@/types/ui'
import CfgAction from '../components/CfgAction.vue'
import CfgButton from '../components/CfgButton.vue'
import CfgLayout from '../components/CfgLayout.vue'
import CfgField from '../components/CfgField.vue'
import { PAPER_OPTIONS, PRINT_ENTITY_OPTIONS } from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import {
  PLACEHOLDER as PRINT_PLACEHOLDER,
  extractPlaceholders,
  previewPrintTemplate,
} from '@/utils/printTemplate'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const blankPage: PageData<PrintTemplate> = { list: [], total: 0, page: 1, pageSize: 200, totalPages: 1 }
const { data, loading, error, reload } = useAsyncData(() => printTemplatesApi.list({}), blankPage)

const keyword = ref('')
const page = ref(1)
const pageSize = ref(20)

const scoped = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return data.value.list.filter((template) => {
    if (!kw) return true
    return (
      template.name.toLowerCase().includes(kw) ||
      template.code.toLowerCase().includes(kw) ||
      template.entity.toLowerCase().includes(kw)
    )
  })
})
const total = computed(() => scoped.value.length)

/** 模板占位符示例（放在 script 里，避免模板中嵌套双大括号被当成插值）。 */
const PLACEHOLDER = PRINT_PLACEHOLDER
const pageRows = computed(() => scoped.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value))

watch(keyword, () => {
  page.value = 1
})

const columns: TableColumn[] = [
  { key: 'name', title: '模板名称', primary: true, width: 200 },
  { key: 'code', title: '模板编码', width: 170 },
  { key: 'entity', title: '适用单据', width: 160 },
  { key: 'paper', title: '纸张', width: 100 },
  { key: 'isDefault', title: '默认', width: 80, align: 'center' },
  { key: 'status', title: '状态', width: 90 },
  { key: 'ops', title: '操作', width: 210, align: 'right' },
]

const drawerOpen = ref(false)
const editing = ref<PrintTemplate | null>(null)
const saving = ref(false)
const drawerError = ref('')
const formError = ref('')

const form = ref({
  code: '',
  name: '',
  entity: 'work_order_card',
  paper: 'A4',
  content: '<div class="tpl">\n  <h1>{{code}}</h1>\n</div>',
  variablesText: 'code',
  isDefault: false,
})

const pendingDelete = ref<PrintTemplate | null>(null)
const deleting = ref(false)

/** 从模板正文里提取 `{{变量}}`（与打印动作共用同一套解析）。 */
const parsedVariables = computed(() => extractPlaceholders(form.value.content))

const previewText = computed(() => previewPrintTemplate(form.value.content))

function toVariables(text: string): string[] {
  return text
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function findTemplate(row: Record<string, unknown>): PrintTemplate | undefined {
  return data.value.list.find((template) => template.id === Number(row.id))
}

function openCreate(): void {
  editing.value = null
  drawerError.value = ''
  formError.value = ''
  form.value = {
    code: '',
    name: '',
    entity: 'work_order_card',
    paper: 'A4',
    content: '<div class="tpl">\n  <h1>{{code}}</h1>\n</div>',
    variablesText: 'code',
    isDefault: false,
  }
  drawerOpen.value = true
}

function openEdit(row: Record<string, unknown>): void {
  const target = findTemplate(row)
  if (!target) return
  editing.value = target
  drawerError.value = ''
  formError.value = ''
  const variables = Array.isArray(target.variables) ? target.variables.map((item) => String(item)) : []
  form.value = {
    code: target.code,
    name: target.name,
    entity: target.entity,
    paper: target.paper || 'A4',
    content: typeof target.content === 'string' ? target.content : JSON.stringify(target.content ?? '', null, 2),
    variablesText: variables.join(', '),
    isDefault: Boolean(target.isDefault),
  }
  drawerOpen.value = true
}

async function submit(): Promise<void> {
  formError.value = ''
  drawerError.value = ''
  if (!form.value.code.trim()) {
    formError.value = '请填写模板编码'
    return
  }
  if (!form.value.name.trim()) {
    formError.value = '请填写模板名称'
    return
  }
  if (!form.value.content.trim()) {
    formError.value = '请填写模板正文'
    return
  }
  const payload: Record<string, unknown> = {
    code: form.value.code.trim(),
    name: form.value.name.trim(),
    entity: form.value.entity,
    paper: form.value.paper,
    content: form.value.content,
    variables: toVariables(form.value.variablesText),
    isDefault: form.value.isDefault,
  }
  saving.value = true
  const isEdit = Boolean(editing.value)
  try {
    if (editing.value) await printTemplatesApi.save({ ...payload, id: editing.value.id })
    else await printTemplatesApi.save(payload)
    drawerOpen.value = false
    editing.value = null
    store.notify(isEdit ? '模板已更新' : '模板已创建', 'success')
    await reload()
  } catch (err) {
    drawerError.value = errorMessage(err)
  } finally {
    saving.value = false
  }
}

async function setDefault(row: Record<string, unknown>): Promise<void> {
  const target = findTemplate(row)
  if (!target) return
  try {
    await printTemplatesApi.save({
      id: target.id,
      code: target.code,
      name: target.name,
      entity: target.entity,
      paper: target.paper,
      content: target.content,
      variables: target.variables,
      isDefault: true,
    })
    store.notify('已设为默认模板', 'success')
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
    await printTemplatesApi.remove(target.id)
    pendingDelete.value = null
    store.notify('模板已删除', 'success')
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
  <CfgLayout page-id="CFG-05" :loading="loading" :error="error" @retry="reload">
    <template #head>
      <span class="cfg-muted">维护流转卡、标签等打印模板；正文支持 <code class="cfg-mono">{{ PLACEHOLDER }}</code> 占位符。</span>
    </template>
    <template #head-actions>
      <input v-model="keyword" class="cfg-input" style="width: 220px" type="search" placeholder="搜索模板名称/编码" />
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="primary" icon="plus" @click="openCreate">新建模板</CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <span>打印模板</span>
        <span class="cfg-muted">共 {{ total }} 条</span>
      </div>
      <div class="cfg-panel__body cfg-panel__body--tight">
        <AppTable
          :rows="toRows(pageRows)"
          :columns="columns"
          row-key="id"
          :loading="loading"
          :page-start="(page - 1) * pageSize"
          testid="cfg-05-table"
          :empty="{ type: 'default', title: '暂无打印模板', description: '点击右上角「新建模板」添加' }"
        >
          <template #cell-code="{ value }"><span class="cfg-mono">{{ value }}</span></template>
          <template #cell-isDefault="{ value }">
            <AppTag v-if="value === 'true'" tone="done">默认</AppTag>
            <span v-else class="cfg-muted">-</span>
          </template>
          <template #cell-status="{ row }">
            <AppTag :tone="row.status === 'ACTIVE' ? 'done' : 'idle'">{{ row.status === 'ACTIVE' ? '启用' : '停用' }}</AppTag>
          </template>
          <template #cell-ops="{ row }">
            <div class="cfg-ops cfg-ops--wide">
              <CfgAction tone="brand" icon="edit" @click.stop="openEdit(row)">编辑</CfgAction>
              <CfgAction tone="neutral" icon="star" :disabled="row.isDefault === true" @click.stop="setDefault(row)">设为默认</CfgAction>
              <CfgAction tone="danger" icon="trash" @click.stop="pendingDelete = findTemplate(row) ?? null">删除</CfgAction>
            </div>
          </template>
        </AppTable>
        <div style="padding: var(--sp-2) var(--sp-3)">
          <AppPagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">占位符预览</div>
        <div class="cfg-panel__body">
          <div v-if="parsedVariables.length === 0" class="cfg-muted">正文中还没有 <code>{{ PLACEHOLDER }}</code></div>
          <div v-else class="cfg-taglist">
            <span v-for="variable in parsedVariables" :key="variable" class="cfg-chip cfg-chip--static">{{ variable }}</span>
          </div>
          <pre class="cfg-preview-code">{{ previewText }}</pre>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppDrawer
    :open="drawerOpen"
    :title="editing ? `编辑模板 · ${editing.name}` : '新建打印模板'"
    :width="640"
    show-footer
    confirm-text="保存"
    :loading="saving"
    @close="drawerOpen = false"
    @confirm="submit"
  >
    <div class="cfg-stack">
      <div class="cfg-inline" style="gap: var(--sp-3)">
        <CfgField label="模板编码" required>
          <input v-model="form.code" class="cfg-input" :readonly="Boolean(editing)" placeholder="WO_FLOWCARD" style="width: 200px" />
        </CfgField>
        <CfgField label="模板名称" required>
          <input v-model="form.name" class="cfg-input" placeholder="流转卡" style="width: 200px" />
        </CfgField>
      </div>
      <div class="cfg-inline" style="gap: var(--sp-3)">
        <CfgField label="适用单据">
          <select v-model="form.entity" class="cfg-select" style="width: 200px">
            <option v-for="option in PRINT_ENTITY_OPTIONS" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="纸张">
          <select v-model="form.paper" class="cfg-select" style="width: 160px">
            <option v-for="option in PAPER_OPTIONS" :key="String(option.value)" :value="String(option.value)">
              {{ option.label }}
            </option>
          </select>
        </CfgField>
        <CfgField label="默认模板">
          <label class="cfg-check"><input v-model="form.isDefault" type="checkbox" />设为该单据默认</label>
        </CfgField>
      </div>
      <CfgField label="模板正文" required hint="HTML 片段，使用 {{变量}} 输出字段值，例如 {{qr:wo_qr}}">
        <textarea v-model="form.content" class="cfg-textarea" rows="10" spellcheck="false" />
      </CfgField>
      <CfgField label="可用变量" hint="逗号分隔；正文中出现的占位符会被自动识别">
        <input v-model="form.variablesText" class="cfg-input" placeholder="code, productName, planQty" />
      </CfgField>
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
    title="删除打印模板"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pendingDelete = null"
    @confirm="confirmDelete"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除模板「{{ pendingDelete?.name }}」吗？
    </p>

    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pendingDelete = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDelete">删除</CfgButton>
    </template>
  </AppModal>
</template>
