<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import DynamicField from '@/components/dynamic/DynamicField.vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import { useToast } from '@/composables/useToast'
import { allColumnsOf } from '@/services/columns'
import { customFieldsOf, getEntityMeta, resolveEntity } from '@/services/metaApi'
import type { MetaField } from '@/services/metaApi'
import { adapterOf } from '@/services/resourceAdapters'
import { reloadSoon } from '@/services/routerBridge'
import { useActionUiStore } from '@/stores/actionUi'

/**
 * 通用记录抽屉（新建 / 编辑 / 查看）。
 *
 * 字段来源按优先级：
 * 1. **元数据**——把 `resource` 归一成实体名（`work-orders` → `work_order`），
 *    取 `/meta/{entity}` 的字段定义，系统字段 + 自定义字段一起渲染，
 *    值以 JSON 原生类型提交（自定义字段打包进 `customFields`）。
 * 2. **列配置兜底**——实体不在可扩展目录里时，退回 master 列，再退
 *    名称 / 分类 / 负责人 / 数量 / 状态 五个基础字段。
 *
 * 这样新增一个自定义字段不需要改本文件的任何代码。
 */
interface FormField {
  key: string
  title: string
  numeric: boolean
  required: boolean
}

const FALLBACK_FIELDS: FormField[] = [
  { key: 'code', title: '编号', numeric: false, required: true },
  { key: 'name', title: '名称', numeric: false, required: true },
  { key: 'category', title: '分类', numeric: false, required: false },
  { key: 'owner', title: '负责人', numeric: false, required: false },
  { key: 'quantity', title: '数量', numeric: true, required: false },
  { key: 'status', title: '状态', numeric: false, required: false },
]

/** 不需要用户填写的列（主键 / 审计 / 版本）。 */
const INTERNAL_KEYS = new Set([
  'id',
  'version',
  'tenantId',
  'createdAt',
  'updatedAt',
  'createdBy',
  'updatedBy',
  'deletedAt',
  'isDeleted',
])

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const toast = useToast()

const pageId = computed(() => String(store.payload.pageId ?? ''))
const resource = computed(() => String(store.payload.resource ?? ''))
const label = computed(() => String(store.payload.label ?? '记录'))
const mode = computed(() => (store.payload.mode ?? 'create') as 'create' | 'edit' | 'view')
const title = computed(() => String(store.payload.title ?? `新建${label.value}`))
const readonly = computed(() => mode.value === 'view')

/** 元数据驱动的系统字段（不含隐藏 / 只读 / 审计列）。 */
const systemFields = ref<MetaField[]>([])
/** 元数据驱动的自定义字段（已过滤隐藏字段并按 sortNo 排序）。 */
const extensionFields = ref<MetaField[]>([])
/** 兜底：列配置 / 基础字段。 */
const legacyFields = ref<FormField[]>([])
const form = ref<Record<string, unknown>>({})
const saving = ref(false)

const metaDriven = computed(() => systemFields.value.length > 0 || extensionFields.value.length > 0)

function buildLegacyFields(): FormField[] {
  const columns = allColumnsOf(pageId.value).filter((column) => column.type !== 'actions')
  if (columns.length === 0) return FALLBACK_FIELDS
  return columns.map((column) => ({
    key: column.key,
    title: column.title,
    numeric: column.type === 'number',
    required: column.key === 'code' || column.key === 'name',
  }))
}

/** 行数据字段名不一定与通用列 key 一致（如工单用 productName / orderCode） */
const FIELD_ALIASES: Record<string, string[]> = {
  code: ['orderCode', 'taskCode', 'reportCode', 'billCode', 'no'],
  name: ['productName', 'title', 'productCode'],
  owner: ['reporter', 'operator', 'handler'],
  quantity: ['reportQty', 'plannedQty', 'qty'],
}

function pick(row: Record<string, unknown>, key: string): unknown {
  if (row[key] !== undefined && row[key] !== null) return row[key]
  const alias = FIELD_ALIASES[key]
  if (!alias) return undefined
  for (const candidate of alias) {
    if (row[candidate] !== undefined && row[candidate] !== null) return row[candidate]
  }
  return undefined
}

function isBlank(value: unknown): boolean {
  if (value === null || value === undefined) return true
  if (typeof value === 'string') return value.trim() === ''
  if (Array.isArray(value)) return value.length === 0
  return false
}

/** 自定义字段回写接口时必须用原始 `field_key`。 */
function keyOf(field: MetaField): string {
  return field.fieldKey ?? field.key
}

let loadToken = 0

async function loadFields(row: Record<string, unknown>): Promise<void> {
  const token = ++loadToken
  systemFields.value = []
  extensionFields.value = []
  legacyFields.value = []
  form.value = {}

  const resolved = await resolveEntity(resource.value)
  if (token !== loadToken) return
  if (resolved) {
    try {
      const meta = await getEntityMeta(resolved)
      if (token !== loadToken) return
      systemFields.value = meta.fields
        .filter((field) => field.source === 'system')
        .filter((field) => Boolean(field.column) && !field.hidden && !field.readOnly)
        .filter((field) => !INTERNAL_KEYS.has(field.key))
        .sort((a, b) => (a.sortNo ?? 0) - (b.sortNo ?? 0))
      extensionFields.value = customFieldsOf(meta)
    } catch {
      if (token !== loadToken) return
    }
  }

  const next: Record<string, unknown> = {}
  if (metaDriven.value) {
    systemFields.value.forEach((field) => {
      const raw = pick(row, field.key)
      if (raw !== undefined && raw !== null) next[field.key] = raw
    })
    const rowCustom = (row.customFields ?? {}) as Record<string, unknown>
    extensionFields.value.forEach((field) => {
      const key = keyOf(field)
      const raw = rowCustom[key] ?? row[key]
      if (raw !== undefined && raw !== null) next[field.key] = raw
    })
  } else {
    legacyFields.value = buildLegacyFields()
    legacyFields.value.forEach((field) => {
      const raw = pick(row, field.key)
      next[field.key] = raw === undefined || raw === null ? '' : String(raw)
    })
  }
  form.value = next
}

watch(
  () => props.open,
  (open) => {
    if (!open) return
    void loadFields((store.payload.row ?? {}) as Record<string, unknown>)
  },
  { immediate: true },
)

function setValue(key: string, value: unknown): void {
  form.value[key] = value
}

function requiredFields(): Array<{ title: string; key: string }> {
  if (metaDriven.value) {
    return [...systemFields.value, ...extensionFields.value]
      .filter((field) => field.required)
      .map((field) => ({ title: field.label, key: field.key }))
  }
  return legacyFields.value
    .filter((field) => field.required)
    .map((field) => ({ title: field.title, key: field.key }))
}

function buildPayload(): Record<string, unknown> {
  if (!metaDriven.value) return { ...form.value }
  const payload: Record<string, unknown> = {}
  systemFields.value.forEach((field) => {
    const value = form.value[field.key]
    if (!isBlank(value)) payload[field.key] = value
  })
  if (extensionFields.value.length > 0) {
    const custom: Record<string, unknown> = {}
    extensionFields.value.forEach((field) => {
      const value = form.value[field.key]
      if (!isBlank(value)) custom[keyOf(field)] = value
    })
    payload.customFields = custom
  }
  return payload
}

function save(): void {
  const missing = requiredFields().filter((field) => isBlank(form.value[field.key]))
  if (missing.length > 0) {
    toast.warning(`请填写${missing.map((field) => field.title).join('、')}`)
    return
  }
  saving.value = true
  try {
    const adapter = adapterOf(resource.value, label.value)
    const payload = buildPayload()
    if (mode.value === 'edit') {
      const id = String(store.payload.row?.id ?? '')
      const version = Number(store.payload.row?.version ?? 0)
      adapter.update(id, payload, version === 0 ? undefined : version)
      toast.success('保存成功')
    } else {
      adapter.create(payload)
      toast.success(`${label.value}已创建`)
    }
    emit('close')
    reloadSoon()
  } catch (error) {
    toast.error(error instanceof Error ? error.message : '保存失败')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <AppDrawer :open="open" :title="title" :width="640" show-footer @close="emit('close')">
    <div class="rec">
      <template v-if="metaDriven">
        <DynamicField
          v-for="field in systemFields"
          :key="field.key"
          :field="field"
          :model-value="form[field.key]"
          :readonly="readonly"
          @update:model-value="(value: unknown) => setValue(field.key, value)"
        />
        <template v-if="extensionFields.length > 0">
          <p class="rec__divider">扩展信息</p>
          <DynamicField
            v-for="field in extensionFields"
            :key="field.key"
            :field="field"
            :model-value="form[field.key]"
            :readonly="readonly"
            @update:model-value="(value: unknown) => setValue(field.key, value)"
          />
        </template>
      </template>
      <template v-else>
        <AppInput
          v-for="field in legacyFields"
          :key="field.key"
          :model-value="String(form[field.key] ?? '')"
          :label="field.title"
          :type="field.numeric ? 'number' : 'text'"
          :readonly="readonly"
          :required="field.required"
          :testid="`rec-${field.key}`"
          @update:model-value="(value: string) => setValue(field.key, value)"
        />
      </template>
      <p v-if="readonly" class="rec__hint">只读视图，如需修改请使用「编辑」。</p>
    </div>
    <template #footer>
      <div class="rec__grow" />
      <AppButton @click="emit('close')">{{ readonly ? '关闭' : '取消' }}</AppButton>
      <AppButton v-if="!readonly" variant="primary" :loading="saving" data-testid="record-save" @click="save">保存</AppButton>
    </template>
  </AppDrawer>
</template>

<style scoped>
.rec {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.rec__divider {
  margin: var(--sp-2) 0 0;
  padding-top: var(--sp-3);
  border-top: 1px dashed var(--line);
  color: var(--text-3);
  font-size: var(--fs-xs);
  letter-spacing: 0.02em;
}
.rec__hint {
  margin: 0;
  color: var(--text-3);
  font-size: var(--fs-xs);
}
.rec__grow {
  flex: 1;
}
</style>
