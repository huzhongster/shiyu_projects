<script setup lang="ts">
/**
 * CFG-02 自定义表单布局
 * 左：已有布局；中：分组画布（增减分组/字段/跨度）；右：可用字段与预览。
 */
import { computed, onMounted, ref, watch } from 'vue'

import AppModal from '@/components/ui/AppModal.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import { customFieldsApi, layoutsApi } from '@/services/configApi'
import type { CustomField, FormLayout } from '@/services/configApi'
import CfgAction from '../components/CfgAction.vue'
import CfgButton from '../components/CfgButton.vue'
import CfgIcon from '../components/CfgIcon.vue'
import CfgLayout from '../components/CfgLayout.vue'
import CfgField from '../components/CfgField.vue'
import { ENTITY_OPTIONS, LAYOUT_SCENE_OPTIONS, entityLabel } from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

interface LayoutField {
  key: string
  span: number
  required: boolean
  readonly: boolean
}

interface LayoutGroup {
  key: string
  title: string
  columns: number
  fields: LayoutField[]
}

/** 常用内置字段候选（按实体区分）。 */
const BUILTIN_FIELDS: Record<string, Array<{ key: string; label: string }>> = {
  work_order: [
    { key: 'code', label: '工单号' },
    { key: 'productId', label: '产品' },
    { key: 'planQty', label: '计划数量' },
    { key: 'plannedStart', label: '计划开始' },
    { key: 'plannedEnd', label: '计划完成' },
    { key: 'status', label: '状态' },
    { key: 'remark', label: '备注' },
  ],
  work_report: [
    { key: 'goodQty', label: '合格数量' },
    { key: 'defectQty', label: '不良数量' },
    { key: 'reportTime', label: '报工时间' },
    { key: 'workerId', label: '报工人' },
    { key: 'remark', label: '备注' },
  ],
  task: [
    { key: 'code', label: '任务号' },
    { key: 'processId', label: '工序' },
    { key: 'assigneeId', label: '负责人' },
    { key: 'planQty', label: '计划数量' },
    { key: 'status', label: '状态' },
  ],
}

const entity = ref('work_order')
const scene = ref('FORM')
const name = ref('')
const isDefault = ref(true)
const groups = ref<LayoutGroup[]>([])
const editingId = ref<number | null>(null)
const dirty = ref(false)
/** true 表示当前画布是一份「尚未保存的新布局」草稿。 */
const creating = ref(false)
/** 红色草稿提示条是否可见。 */
const draftNotice = ref(false)
/** 有未保存修改时点「新建布局」的确认弹窗。 */
const pendingDiscard = ref(false)

const layouts = useAsyncData<FormLayout[]>(
  () => layoutsApi.list({ entity: entity.value, scene: scene.value }),
  [],
)
const fields = useAsyncData<CustomField[]>(() => customFieldsApi.active({ entity: entity.value }), [])

const saving = ref(false)

/** 场景值 → 中文标签（左栏布局项副标题使用）。 */
function sceneLabel(value: unknown): string {
  const found = LAYOUT_SCENE_OPTIONS.find((option) => String(option.value) === String(value ?? ''))
  return found?.label ?? String(value ?? '-')
}

const customCandidates = computed<Array<{ key: string; label: string }>>(() =>
  fields.data.value.map((field) => ({ key: field.fieldKey, label: field.label })),
)

const builtinCandidates = computed<Array<{ key: string; label: string }>>(
  () => BUILTIN_FIELDS[entity.value] ?? BUILTIN_FIELDS.work_order ?? [],
)

const usedKeys = computed(() => new Set(groups.value.flatMap((group) => group.fields.map((field) => field.key))))

const availableCandidates = computed(() =>
  [...builtinCandidates.value, ...customCandidates.value].filter((item) => !usedKeys.value.has(item.key)),
)

function labelOf(key: string): string {
  const all = [...builtinCandidates.value, ...customCandidates.value]
  return all.find((item) => item.key === key)?.label ?? key
}

function normalizeKey(raw: unknown): string {
  return String(raw ?? '')
    .trim()
    .replace(/[^\w]/g, '_')
    .toLowerCase()
}

function normalize(raw: unknown): LayoutGroup[] {
  let list: unknown[] = []
  if (Array.isArray(raw)) {
    list = raw
  } else if (raw && typeof raw === 'object') {
    const inner = (raw as { groups?: unknown }).groups
    if (Array.isArray(inner)) list = inner
  }
  return list.map((group, index) => {
    const record = (group ?? {}) as Record<string, unknown>
    const groupFields = Array.isArray(record.fields) ? record.fields : []
    return {
      key: String(record.key ?? `group_${index + 1}`),
      title: String(record.title ?? `分组 ${index + 1}`),
      columns: Number(record.columns ?? 2) || 1,
      fields: groupFields.map((field) => {
        const item = (field ?? {}) as Record<string, unknown>
        return {
          key: String(item.key ?? ''),
          span: Number(item.span ?? 1) || 1,
          required: Boolean(item.required),
          readonly: Boolean(item.readonly),
        }
      }),
    }
  })
}

/** 新布局的默认名称：与已有布局重名时自动加序号，保证点击后名字一定有变化。 */
function nextLayoutName(): string {
  const base = `${entityLabel(entity.value)}${scene.value === 'FORM' ? '表单' : '布局'}`
  const taken = new Set(layouts.data.value.map((item) => item.name))
  if (!taken.has(base)) return base
  let index = 2
  while (taken.has(`${base} ${index}`)) index += 1
  return `${base} ${index}`
}

/** 把画布重置为一份空白的新布局草稿。 */
function resetDraft(): void {
  editingId.value = null
  name.value = nextLayoutName()
  isDefault.value = true
  groups.value = [{ key: 'base', title: '基本信息', columns: 2, fields: [] }]
  dirty.value = false
}

/** 进入「新建布局」模式：一定产生可见变化（名称、选中态、新建中标识、红色提示）。 */
function startCreate(): void {
  // 已有布局被改过，或正在编辑的新布局草稿被改过，都先弹红色确认。
  if (dirty.value && (editingId.value !== null || creating.value)) {
    // 用页面内的红色弹窗代替浏览器原生 confirm，按钮颜色与文案都更醒目。
    pendingDiscard.value = true
    return
  }
  enterCreate()
}

function enterCreate(): void {
  creating.value = true
  draftNotice.value = true
  resetDraft()
  store.notify('已进入新建布局，填写名称后点击「保存布局」', 'warning')
}

function confirmDiscard(): void {
  pendingDiscard.value = false
  enterCreate()
}

function loadLayout(layout: FormLayout | null): void {
  if (!layout) {
    startCreate()
    return
  }
  creating.value = false
  editingId.value = layout.id
  name.value = layout.name
  isDefault.value = Boolean(layout.isDefault)
  groups.value = normalize(layout.layout)
  dirty.value = false
}

watch(
  layouts.data,
  (list) => {
    // 正在新建时列表刷新不能覆盖草稿（切实体、保存后 reload 都会触发）。
    if (creating.value) return
    if (list.length === 0) {
      resetDraft()
      return
    }
    const current = editingId.value ? list.find((item) => item.id === editingId.value) : undefined
    const target = current ?? list[0]
    if (!target) {
      resetDraft()
      return
    }
    loadLayout(target)
  },
  { immediate: true },
)

watch([entity, scene], () => {
  creating.value = false
  void layouts.reload()
  void fields.reload()
})

function touch(): void {
  dirty.value = true
}

function addGroup(): void {
  groups.value = [
    ...groups.value,
    { key: `group_${groups.value.length + 1}`, title: `分组 ${groups.value.length + 1}`, columns: 2, fields: [] },
  ]
  touch()
}

function removeGroup(index: number): void {
  groups.value = groups.value.filter((_, position) => position !== index)
  touch()
}

function addField(groupIndex: number, key: string): void {
  const normalized = normalizeKey(key)
  if (!normalized) return
  const group = groups.value[groupIndex]
  if (!group) return
  if (group.fields.some((field) => field.key === normalized)) return
  group.fields.push({ key: normalized, span: 1, required: false, readonly: false })
  touch()
}

function addCustomField(groupIndex: number): void {
  const key = window.prompt('输入字段标识（如 customer_order_no）')
  if (key) addField(groupIndex, key)
}

/** 下拉选择字段后回写到分组，并把 select 复位。 */
function onPickField(groupIndex: number, event: Event): void {
  const target = event.target as HTMLSelectElement | null
  if (!target || !target.value) return
  addField(groupIndex, target.value)
  target.value = ''
}

function removeField(groupIndex: number, fieldIndex: number): void {
  const group = groups.value[groupIndex]
  if (!group) return
  group.fields = group.fields.filter((_, position) => position !== fieldIndex)
  touch()
}

function toggleSpan(groupIndex: number, fieldIndex: number): void {
  const field = groups.value[groupIndex]?.fields[fieldIndex]
  if (!field) return
  field.span = field.span === 2 ? 1 : 2
  touch()
}

async function save(): Promise<void> {
  if (!name.value.trim()) {
    store.notify('请填写布局名称', 'warning')
    return
  }
  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      entity: entity.value,
      scene: scene.value,
      name: name.value.trim(),
      layout: groups.value,
      isDefault: isDefault.value,
    }
    if (editingId.value) payload.id = editingId.value
    const saved = await layoutsApi.save(payload)
    dirty.value = false
    creating.value = false
    // 新建后直接选中刚创建的那条，避免列表刷新后跳回第一条。
    const savedId = Number((saved as { id?: unknown } | null)?.id ?? 0)
    if (Number.isFinite(savedId) && savedId > 0) editingId.value = savedId
    store.notify('布局已保存', 'success')
    await layouts.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

const pendingDelete = ref<FormLayout | null>(null)
const deleting = ref(false)

async function confirmDelete(): Promise<void> {
  const target = pendingDelete.value
  if (!target) return
  deleting.value = true
  try {
    await layoutsApi.remove(target.id)
    pendingDelete.value = null
    editingId.value = null
    creating.value = false
    store.notify('布局已删除', 'success')
    await layouts.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  void layouts.reload()
  void fields.reload()
})
</script>

<template>
  <CfgLayout page-id="CFG-02" :loading="layouts.loading.value" :error="layouts.error.value" @retry="layouts.reload">
    <template #head>
      <select v-model="entity" class="cfg-select" style="width: 180px">
        <option v-for="option in ENTITY_OPTIONS" :key="String(option.value)" :value="String(option.value)">
          {{ option.label }}
        </option>
      </select>
      <select v-model="scene" class="cfg-select" style="width: 130px">
        <option v-for="option in LAYOUT_SCENE_OPTIONS" :key="String(option.value)" :value="String(option.value)">
          {{ option.label }}
        </option>
      </select>
      <span v-if="creating" class="cfg-chip cfg-chip--danger">新建中</span>
      <span v-else-if="dirty" class="cfg-muted">有未保存的修改</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="plus" @click="startCreate">新建布局</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" :disabled="!dirty && editingId !== null && !creating" @click="save">保存布局</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">已有布局<span class="cfg-muted">{{ layouts.data.value.length }} 个</span></div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-list">
            <div v-if="creating" class="cfg-list__item is-active">
              <span class="cfg-list__icon"><CfgIcon name="plus" :size="15" /></span>
              <span class="cfg-list__item-main">
                {{ name || '未命名布局' }}
                <span class="cfg-list__item-sub">{{ sceneLabel(scene) }} · 未保存</span>
              </span>
              <span class="cfg-list__badge cfg-chip--danger">新建中</span>
            </div>
            <div
              v-for="layout in layouts.data.value"
              :key="layout.id"
              class="cfg-list__item"
              :class="{ 'is-active': layout.id === editingId }"
            >
              <span class="cfg-list__icon"><CfgIcon name="layers" :size="15" /></span>
              <button
                type="button"
                class="cfg-list__item-main"
                style="padding: 0; border: 0; background: transparent; color: inherit; cursor: pointer; font: inherit; text-align: left"
                @click="loadLayout(layout)"
              >
                {{ layout.name }}
                <span class="cfg-list__item-sub">{{ sceneLabel(layout.scene) }}</span>
              </button>
              <span v-if="layout.isDefault" class="cfg-list__badge">默认</span>
              <CfgAction tone="danger" icon="trash" @click.stop="pendingDelete = layout">删除</CfgAction>
            </div>
            <div v-if="layouts.data.value.length === 0 && !creating" class="cfg-empty">该实体暂无布局</div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">布局属性</div>
        <div class="cfg-panel__body">
          <CfgField label="布局名称" required>
            <input v-model="name" class="cfg-input" @input="touch" />
          </CfgField>
          <label class="cfg-check"><input v-model="isDefault" type="checkbox" @change="touch" />设为默认布局</label>
          <span class="cfg-field__hint">同一实体+场景只能有一个默认布局，保存时会自动取消其它默认。</span>
        </div>
      </div>
    </template>

    <div v-if="creating && draftNotice" class="cfg-alert" role="alert">
      <span class="cfg-alert__icon" aria-hidden="true">!</span>
      <span class="cfg-alert__text">
        正在新建布局：这是一份尚未保存的草稿，填写布局名称并点击「保存布局」后才会生效。
      </span>
      <button type="button" class="cfg-alert__close" aria-label="关闭提示" @click="draftNotice = false">×</button>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <span>表单画布</span>
        <CfgButton variant="soft" size="sm" icon="plus" @click="addGroup">新增分组</CfgButton>
      </div>
      <div class="cfg-panel__body">
        <div v-if="groups.length === 0" class="cfg-empty">还没有分组，点击「新增分组」开始搭建表单</div>
        <div class="cfg-canvas">
          <div v-for="(group, groupIndex) in groups" :key="group.key" class="cfg-canvas__group">
            <div class="cfg-canvas__group-head">
              <input v-model="group.title" class="cfg-input" style="width: 180px" @input="touch" />
              <div class="cfg-inline">
                <select v-model.number="group.columns" class="cfg-select" style="width: 110px" @change="touch">
                  <option :value="1">单列</option>
                  <option :value="2">两列</option>
                  <option :value="3">三列</option>
                </select>
                <CfgAction tone="danger" icon="trash" @click="removeGroup(groupIndex)">删除分组</CfgAction>
              </div>
            </div>
            <div class="cfg-canvas__fields" :style="{ gridTemplateColumns: `repeat(${group.columns}, minmax(0, 1fr))` }">
              <div
                v-for="(field, fieldIndex) in group.fields"
                :key="`${field.key}-${fieldIndex}`"
                class="cfg-canvas__field"
                :style="{ gridColumn: `span ${Math.min(field.span, group.columns)}` }"
              >
                <span>
                  {{ labelOf(field.key) }}
                  <span class="cfg-mono cfg-muted">{{ field.key }}</span>
                </span>
                <span class="cfg-inline" style="gap: var(--sp-2)">
                  <CfgAction tone="neutral" @click="toggleSpan(groupIndex, fieldIndex)">
                    {{ field.span === 2 ? '整行' : '半宽' }}
                  </CfgAction>
                  <CfgAction tone="danger" icon="trash" @click="removeField(groupIndex, fieldIndex)">移除</CfgAction>
                </span>
              </div>
              <div v-if="group.fields.length === 0" class="cfg-empty" style="grid-column: 1 / -1; padding: var(--sp-4)">
                从右侧可用字段中添加
              </div>
            </div>
            <div class="cfg-inline" style="padding: 0 var(--sp-3) var(--sp-3)">
              <select class="cfg-select" style="width: 200px" @change="onPickField(groupIndex, $event)">
                <option value="">+ 添加字段</option>
                <optgroup label="内置字段">
                  <option v-for="item in builtinCandidates" :key="item.key" :value="item.key">{{ item.label }}（{{ item.key }}）</option>
                </optgroup>
                <optgroup label="自定义字段">
                  <option v-for="item in customCandidates" :key="item.key" :value="item.key">{{ item.label }}（{{ item.key }}）</option>
                </optgroup>
              </select>
              <CfgAction tone="brand" icon="edit" @click="addCustomField(groupIndex)">手动输入标识</CfgAction>
            </div>
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">可用字段<span class="cfg-muted">{{ availableCandidates.length }}</span></div>
        <div class="cfg-panel__body">
          <div v-if="availableCandidates.length === 0" class="cfg-muted">该实体的字段都已加入画布</div>
          <div class="cfg-taglist">
            <button
              v-for="item in availableCandidates"
              :key="item.key"
              type="button"
              class="cfg-chip"
              @click="addField(groups.length - 1, item.key)"
            >
              <CfgIcon name="plus" :size="12" />
              {{ item.label }}
            </button>
          </div>
          <span class="cfg-field__hint">点击字段加入最后一个分组。</span>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">自定义字段</div>
        <div class="cfg-panel__body">
          <div v-if="fields.data.value.length === 0" class="cfg-muted">该实体还没有自定义字段（见 CFG-01）</div>
          <div v-for="field in fields.data.value" :key="field.id" class="cfg-row">
            <span>{{ field.label }}</span>
            <AppTag v-if="usedKeys.has(field.fieldKey)" tone="done">已用</AppTag>
            <span v-else class="cfg-mono">{{ field.fieldKey }}</span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>

  <AppModal
    :open="pendingDiscard"
    title="放弃未保存的修改？"
    :width="480"
    @close="pendingDiscard = false"
    @confirm="confirmDiscard"
  >
    <div class="cfg-alert" role="alert" style="margin-bottom: 0">
      <span class="cfg-alert__icon" aria-hidden="true">!</span>
      <span class="cfg-alert__text">
        当前{{ creating ? '新建的布局草稿' : `布局「${name}」` }}还有未保存的修改，新建布局会<b>丢弃这些修改</b>且无法恢复。
      </span>
    </div>

    <template #footer>
      <CfgButton variant="ghost" @click="pendingDiscard = false">返回修改</CfgButton>
      <CfgButton variant="danger-solid" icon="plus" @click="confirmDiscard">仍要新建</CfgButton>
    </template>
  </AppModal>

  <AppModal
    :open="Boolean(pendingDelete)"
    title="删除表单布局"
    confirm-text="删除"
    confirm-variant="danger"
    :loading="deleting"
    @close="pendingDelete = null"
    @confirm="confirmDelete"
  >
    <p style="margin: 0; color: var(--text-2); font-size: var(--fs-13)">
      确定删除布局「{{ pendingDelete?.name }}」吗？删除后该实体会回到默认表单。
    </p>

    <template #footer>
      <CfgButton variant="ghost" :disabled="deleting" @click="pendingDelete = null">取消</CfgButton>
      <CfgButton variant="danger-solid" icon="trash" :loading="deleting" @click="confirmDelete">删除</CfgButton>
    </template>
  </AppModal>
</template>
