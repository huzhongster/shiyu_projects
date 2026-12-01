<script setup lang="ts">
/**
 * 自定义字段分组（F-PLT-009）。
 *
 * 自己按 `entity` 拉一次 `/api/v1/meta/{entity}`（走 module 级缓存，多页面共用），
 * 只渲染 `source === 'custom'` 的字段。实体没配自定义字段时**整块不渲染**，
 * 所以可以无脑塞进任何详情页/表单，零视觉副作用。
 *
 * 值以对象形式双向绑定，形状即后端 `payload.customFields`：
 * `{ [field_key]: 值 }`，键是**原始 field_key（snake）**，不做 camelCase。
 */
import { computed, onMounted, ref, watch } from 'vue'

import { getEntityMeta, customFieldsOf } from '@/services/metaApi'
import type { EntityMeta, MetaField } from '@/services/metaApi'
import DynamicField from './DynamicField.vue'

const props = withDefaults(defineProps<{
  entity: string
  modelValue?: Record<string, unknown>
  readonly?: boolean
  title?: string
  /** 每行字段数（2/3/4），窄容器用 1。 */
  columns?: number
}>(), {
  modelValue: () => ({}),
  readonly: false,
  title: '扩展信息',
  columns: 2,
})

const emit = defineEmits<{ 'update:modelValue': [value: Record<string, unknown>] }>()

const meta = ref<EntityMeta | null>(null)
const error = ref('')

const fields = computed<MetaField[]>(() => customFieldsOf(meta.value))
const visible = computed(() => fields.value.length > 0 || error.value !== '')

async function load(entity: string): Promise<void> {
  if (!entity) {
    meta.value = null
    return
  }
  try {
    meta.value = await getEntityMeta(entity)
    error.value = ''
  } catch (err) {
    meta.value = null
    error.value = err instanceof Error ? err.message : '元数据加载失败'
  }
}

onMounted(() => void load(props.entity))
watch(() => props.entity, (entity) => void load(entity))

function valueOf(key: string): unknown {
  return props.modelValue?.[key] ?? null
}

function setValue(key: string, value: unknown): void {
  const next = { ...(props.modelValue ?? {}) }
  if (value === null || value === undefined || value === '' || (Array.isArray(value) && value.length === 0)) {
    // 保留 key 并显式置 null：删掉 key 会让后端无法区分「没改」和「清空」，
    // 导致把输入框清空后保存，旧值仍然留在 EAV 里（且列表投影继续显示老值）。
    next[key] = null
  } else {
    next[key] = value
  }
  emit('update:modelValue', next)
}

/** 只读态下没有任何值就整块隐藏，避免详情页出现一片「—」。 */
const hasValue = computed(() =>
  fields.value.some((field) => valueOf(field.key) !== null && valueOf(field.key) !== ''),
)

defineExpose({ fields, reload: () => load(props.entity) })
</script>

<template>
  <div v-if="visible && (!readonly || hasValue)" class="cf-section" :data-entity="entity">
    <div class="cf-section__head">
      <span class="cf-section__title">{{ title }}</span>
      <span class="cf-section__count">{{ fields.length }} 个自定义字段</span>
    </div>

    <p v-if="error" class="cf-section__error">{{ error }}</p>

    <div v-else class="cf-grid" :style="{ '--cf-cols': String(columns) }">
      <DynamicField
        v-for="field in fields"
        :key="field.key"
        :field="field"
        :model-value="valueOf(field.key)"
        :readonly="readonly"
        size="sm"
        @update:model-value="(value: unknown) => setValue(field.key, value)"
      />
    </div>
  </div>
</template>

<style scoped>
.cf-section {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-4);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}
.cf-section__head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-2);
}
.cf-section__title {
  font-size: var(--fs-14);
  font-weight: 600;
  color: var(--text-1);
}
.cf-section__count {
  font-size: var(--fs-12);
  color: var(--text-3);
}
.cf-section__error {
  margin: 0;
  color: var(--danger);
  font-size: var(--fs-12);
}
.cf-grid {
  display: grid;
  grid-template-columns: repeat(var(--cf-cols, 2), minmax(0, 1fr));
  gap: var(--sp-3) var(--sp-4);
}
@media (max-width: 720px) {
  .cf-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
