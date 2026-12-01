<script setup lang="ts">
/** 行详情抽屉：把当前行的列定义渲染成两列说明表（480px，符合 PRD）。 */
import { computed } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import type { ReportColumnMeta, ReportRow } from '@/services/reportTypes'

const props = withDefaults(
  defineProps<{
    open: boolean
    title?: string
    row: ReportRow | null
    columns: ReportColumnMeta[]
    loading?: boolean
  }>(),
  { title: '详情', row: null, loading: false },
)

const emit = defineEmits<{ close: []; action: [key: string, row: ReportRow] }>()

const items = computed(() =>
  props.columns
    .filter((column) => column.type !== 'progress')
    .map((column) => {
      const value = props.row?.[column.key]
      let text = '—'
      if (value !== null && value !== undefined && value !== '') {
        if (column.type === 'money') text = Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2 })
        else if (column.type === 'percent') text = `${Number(value).toFixed(2)}%`
        else if (column.type === 'number') text = Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
        else text = String(value)
      }
      return { key: column.key, label: column.label, value: text }
    }),
)

const progress = computed(() => {
  const column = props.columns.find((item) => item.type === 'progress')
  return column ? Math.max(0, Math.min(100, Number(props.row?.[column.key] ?? 0))) : null
})
</script>

<template>
  <AppDrawer
    :open="open"
    :title="title"
    :width="480"
    :loading="loading"
    show-footer
    @close="emit('close')"
  >
    <div v-if="row" class="rs-detail">
      <div v-if="progress !== null" class="rs-detail__item">
        <span class="rs-detail__label">进度</span>
        <span class="rs-progress">
          <span class="rs-progress__track">
            <span class="rs-progress__fill" :style="{ width: `${progress}%` }" />
          </span>
          <span class="rs-progress__text">{{ progress.toFixed(1) }}%</span>
        </span>
      </div>

      <div class="rs-detail__grid">
        <div v-for="item in items" :key="item.key" class="rs-detail__item">
          <span class="rs-detail__label">{{ item.label }}</span>
          <span class="rs-detail__value">{{ item.value }}</span>
        </div>
      </div>

      <div v-if="$slots.extra" class="rs-detail">
        <div class="rs-detail__section">更多</div>
        <slot name="extra" :row="row" />
      </div>
    </div>

    <template #footer>
      <slot name="footer">
        <AppButton @click="emit('close')">关闭</AppButton>
        <AppButton variant="primary" @click="row && emit('action', 'jump', row)">查看关联单据</AppButton>
      </slot>
    </template>
  </AppDrawer>
</template>
