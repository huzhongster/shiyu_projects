<script setup lang="ts">
/**
 * JSON 文本编辑器：失焦时解析并回传对象，非法 JSON 只在本组件内提示，不向上抛出。
 */
import { ref, watch } from 'vue'

import { prettyJson } from '@/services/configApi'
import CfgButton from './CfgButton.vue'

const props = withDefaults(
  defineProps<{
    modelValue: unknown
    rows?: number
    placeholder?: string
    disabled?: boolean
  }>(),
  { rows: 6, placeholder: '', disabled: false },
)

const emit = defineEmits<{ 'update:modelValue': [unknown] }>()

const text = ref(prettyJson(props.modelValue))
const error = ref('')

watch(
  () => props.modelValue,
  (value) => {
    const next = prettyJson(value)
    if (next === text.value) return
    // 仅在外部值与当前文本语义一致时不打断用户输入
    if (safeParse(text.value) === undefined && next !== '') {
      text.value = next
    }
  },
  { deep: true },
)

function safeParse(value: string): unknown {
  const trimmed = value.trim()
  if (!trimmed) return null
  try {
    return JSON.parse(trimmed) as unknown
  } catch {
    return undefined
  }
}

function commit(): void {
  const trimmed = text.value.trim()
  if (!trimmed) {
    error.value = ''
    emit('update:modelValue', null)
    return
  }
  const parsed = safeParse(trimmed)
  if (parsed === undefined) {
    error.value = 'JSON 格式不正确，请检查括号与引号'
    return
  }
  error.value = ''
  emit('update:modelValue', parsed)
}

function format(): void {
  const parsed = safeParse(text.value)
  if (parsed === undefined) {
    error.value = 'JSON 格式不正确，无法格式化'
    return
  }
  text.value = prettyJson(parsed)
  error.value = ''
  emit('update:modelValue', parsed)
}
</script>

<template>
  <div class="cfg-stack">
    <textarea
      v-model="text"
      class="cfg-textarea"
      :rows="rows"
      :placeholder="placeholder"
      :disabled="disabled"
      spellcheck="false"
      @blur="commit"
    />
    <div class="cfg-inline">
      <CfgButton variant="soft" size="sm" icon="sliders" :disabled="disabled" @click="format">格式化</CfgButton>
      <span v-if="error" class="cfg-field__error">{{ error }}</span>
    </div>
  </div>
</template>
