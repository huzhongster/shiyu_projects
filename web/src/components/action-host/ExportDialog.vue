<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppModal from '@/components/ui/AppModal.vue'
import { useToast } from '@/composables/useToast'
import { useActionUiStore } from '@/stores/actionUi'
import { termLabels } from '@/composables/useTerm'
import { downloadCsv, timestampSuffix, toCsv } from './csv'

/** 导出弹窗（ui-spec A17）：选择导出字段后按当前筛选结果生成 CSV。 */
const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const toast = useToast()

const label = computed(() => String(store.payload.label ?? '数据'))
const rows = computed<Array<Record<string, unknown>>>(() => store.payload.rows ?? [])
const columns = computed<Array<{ key: string; title: string }>>(() => store.payload.columns ?? [])
const picked = ref<string[]>([])

watch(
  () => props.open,
  () => {
    if (!props.open) return
    picked.value = columns.value.map((column) => column.key)
  },
  { immediate: true },
)

function toggle(key: string): void {
  picked.value = picked.value.includes(key) ? picked.value.filter((item) => item !== key) : [...picked.value, key]
}

function download(): void {
  if (picked.value.length === 0) {
    toast.warning('请至少选择一个导出字段')
    return
  }
  if (rows.value.length === 0) {
    toast.warning('当前筛选结果为空，没有可导出的数据')
    return
  }
  const header = columns.value.filter((column) => picked.value.includes(column.key))
  const csv = toCsv(
    // 列标题来自页面配置的中文字面名，这里同样过一层术语反查（未定制时恒等）
    termLabels(header.map((column) => column.title)),
    rows.value.map((row) => header.map((column) => row[column.key])),
  )
  downloadCsv(`${label.value}-${timestampSuffix()}.csv`, csv)
  toast.success(`已导出 ${rows.value.length} 条`)
  emit('close')
}
</script>

<template>
  <AppModal :open="open" :title="`导出${label}`" :width="560" @close="emit('close')">
    <section class="ex">
      <p class="ex__summary">当前结果共 <strong>{{ rows.length }}</strong> 条，将导出为 CSV 文件。</p>
      <h3 class="ex__title">导出字段</h3>
      <div class="ex__fields">
        <label v-for="column in columns" :key="column.key" class="ex__field">
          <input
            type="checkbox"
            :checked="picked.includes(column.key)"
            :data-testid="`export-field-${column.key}`"
            @change="toggle(column.key)"
          />
          <span>{{ column.title }}</span>
        </label>
      </div>
    </section>
    <template #footer>
      <div class="ex__grow" />
      <AppButton @click="emit('close')">取消</AppButton>
      <AppButton variant="primary" data-testid="export-confirm" @click="download">开始导出</AppButton>
    </template>
  </AppModal>
</template>

<style scoped>
.ex {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.ex__summary {
  margin: 0;
}
.ex__title {
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--text-2);
}
.ex__fields {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-2);
}
.ex__field {
  display: flex;
  gap: var(--sp-2);
  align-items: center;
  font-size: var(--fs-sm);
}
.ex__grow {
  flex: 1;
}
</style>
