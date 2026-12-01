<script setup lang="ts">
/** 表单字段外壳：标签 + 必填星号 + 说明/错误提示。 */
withDefaults(
  defineProps<{
    label: string
    required?: boolean
    hint?: string
    error?: string
  }>(),
  { required: false, hint: '', error: '' },
)
</script>

<template>
  <div class="cfg-field">
    <span class="cfg-field__label">
      <em v-if="required">*</em>{{ label }}
    </span>
    <slot />
    <span v-if="error" class="cfg-field__error">{{ error }}</span>
    <span v-else-if="hint" class="cfg-field__hint">{{ hint }}</span>
  </div>
</template>
