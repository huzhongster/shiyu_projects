<script setup lang="ts">
/**
 * 报表筛选条：按字段描述渲染，支持日期区间 / 关键字 / 单选 / 多选标签。
 * 值统一放在一个对象里（`v-model`），页面把它整体交给 `useReportQuery`。
 */
import AppButton from '@/components/ui/AppButton.vue'
import type { FilterOption, RsFilterField } from './types'

type Model = Record<string, unknown>

const model = defineModel<Model>({ required: true })

withDefaults(
  defineProps<{
    fields: RsFilterField[]
    loading?: boolean
    showReset?: boolean
    submitText?: string
  }>(),
  { loading: false, showReset: true, submitText: '查询' },
)

const emit = defineEmits<{ submit: []; reset: [] }>()

function asString(value: unknown): string {
  return value === null || value === undefined ? '' : String(value)
}

function setValue(key: string, value: unknown): void {
  model.value = { ...model.value, [key]: value }
}

function toggleTag(field: { key: string; options: FilterOption[] }, value: string | number): void {
  const current = Array.isArray(model.value[field.key])
    ? (model.value[field.key] as Array<string | number>).slice()
    : []
  const index = current.findIndex((item) => String(item) === String(value))
  if (index >= 0) current.splice(index, 1)
  else current.push(value)
  setValue(field.key, current)
}

function isTagActive(key: string, value: string | number): boolean {
  const current = model.value[key]
  return Array.isArray(current) && current.some((item) => String(item) === String(value))
}
</script>

<template>
  <form class="rs-filter" @submit.prevent="emit('submit')">
    <div v-for="field in fields" :key="field.key" class="rs-filter__field">
      <span class="rs-filter__label">{{ field.label }}</span>

      <template v-if="field.type === 'range'">
        <div class="rs-filter__range">
          <input
            class="rs-filter__control"
            type="date"
            :aria-label="`${field.label}开始`"
            :value="asString(model[field.fromKey])"
            @input="setValue(field.fromKey, ($event.target as HTMLInputElement).value)"
          />
          <span class="rs-filter__divider">至</span>
          <input
            class="rs-filter__control"
            type="date"
            :aria-label="`${field.label}结束`"
            :value="asString(model[field.toKey])"
            @input="setValue(field.toKey, ($event.target as HTMLInputElement).value)"
          />
        </div>
      </template>

      <template v-else-if="field.type === 'month'">
        <input
          class="rs-filter__control"
          type="month"
          :aria-label="field.label"
          :value="asString(model[field.key])"
          @input="setValue(field.key, ($event.target as HTMLInputElement).value)"
        />
      </template>

      <template v-else-if="field.type === 'select'">
        <select
          class="rs-filter__control"
          :aria-label="field.label"
          :value="asString(model[field.key])"
          @change="setValue(field.key, ($event.target as HTMLSelectElement).value)"
        >
          <option value="">{{ field.placeholder ?? '全部' }}</option>
          <option v-for="option in field.options" :key="String(option.value)" :value="String(option.value)">
            {{ option.label }}
          </option>
        </select>
      </template>

      <template v-else-if="field.type === 'tags'">
        <div class="rs-chips">
          <button
            v-for="option in field.options"
            :key="String(option.value)"
            type="button"
            class="rs-chip"
            :class="{ 'is-active': isTagActive(field.key, option.value) }"
            @click="toggleTag(field, option.value)"
          >
            {{ option.label }}
          </button>
        </div>
      </template>

      <template v-else>
        <input
          class="rs-filter__control"
          type="search"
          :placeholder="field.placeholder ?? '请输入'"
          :style="field.width ? { width: `${field.width}px` } : undefined"
          :aria-label="field.label"
          :value="asString(model[field.key])"
          @input="setValue(field.key, ($event.target as HTMLInputElement).value)"
        />
      </template>
    </div>

    <span class="rs-filter__spacer" />

    <div class="rs-filter__ops">
      <slot name="extra" />
      <AppButton v-if="showReset" size="sm" @click="emit('reset')">重置</AppButton>
      <AppButton variant="primary" size="sm" type="submit" :loading="loading">{{ submitText }}</AppButton>
    </div>
  </form>
</template>
