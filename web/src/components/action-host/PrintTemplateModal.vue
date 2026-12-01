<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppModal from '@/components/ui/AppModal.vue'
import { termAlias } from '@/composables/useTerm'
import { useToast } from '@/composables/useToast'
import { printTemplatesApi } from '@/services/configApi'
import type { PrintTemplate } from '@/services/configApi'
import { useActionUiStore } from '@/stores/actionUi'
import { renderPrintTemplate, renderToPlainText } from '@/utils/printTemplate'

/**
 * 打印模板（ui-spec A21）：读取 CFG-05 配置的真实模板 → 用记录数据渲染 → 浏览器打印。
 *
 * 没有可用模板时退回「按字段罗列」的纯文本预览，保证任何页面都能打印。
 */
interface PrintableTemplate {
  id: string
  name: string
  content: string
}

const props = defineProps<{ open: boolean; pageId?: string }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const toast = useToast()

const templates = ref<PrintableTemplate[]>([])
const templateId = ref('')
const loading = ref(false)

const row = computed<Record<string, unknown>>(() => store.payload.row ?? {})
const current = computed(() => templates.value.find((item) => item.id === templateId.value))

/** 无模板兜底：把行数据逐条罗列（保持旧行为）。 */
const fallbackLines = computed(() =>
  Object.entries(row.value)
    .filter(([key]) => !['version', 'isDeleted', 'processes'].includes(key))
    .map(([key, value]) => `${key}: ${String(value)}`),
)

const previewText = computed(() => {
  const template = current.value
  if (!template?.content) return ''
  return renderToPlainText(
    renderPrintTemplate(template.content, {
      row: row.value,
      labelOf: (key) => termAlias(key, key),
      empty: '—',
    }),
  )
})

function toPrintable(template: PrintTemplate): PrintableTemplate | null {
  const content = String(template.content ?? '').trim()
  if (!content) return null
  return { id: String(template.id), name: template.name || template.code || '未命名模板', content }
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const page = await printTemplatesApi.list({})
    templates.value = (page.list ?? [])
      .map(toPrintable)
      .filter((item): item is PrintableTemplate => item !== null)
  } catch {
    templates.value = []
  } finally {
    if (templates.value.length === 0) templates.value = []
    templateId.value = templates.value[0]?.id ?? ''
    loading.value = false
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) void load()
  },
  { immediate: true },
)

function print(): void {
  toast.success(current.value ? `已按「${current.value.name}」打印` : '已发送到打印机')
  emit('close')
  window.setTimeout(() => window.print(), 300)
}
</script>

<template>
  <AppModal :open="open" title="打印模板" :width="720" @close="emit('close')">
    <section class="pt">
      <label class="pt__select">
        <span>模板</span>
        <select v-model="templateId" data-testid="print-template-select" :disabled="loading || !templates.length">
          <option v-for="item in templates" :key="item.id" :value="item.id">{{ item.name }}</option>
          <option v-if="!templates.length" value="">默认字段清单</option>
        </select>
        <span v-if="pageId" class="pt__hint">{{ pageId }}</span>
      </label>
      <div class="pt__paper">
        <h3 class="pt__title">{{ current?.name ?? '默认字段清单' }}</h3>
        <pre v-if="previewText" class="pt__text" data-testid="print-preview">{{ previewText }}</pre>
        <ul v-else-if="fallbackLines.length" class="pt__lines">
          <li v-for="line in fallbackLines" :key="line">{{ line }}</li>
        </ul>
        <p v-else class="pt__empty">未选中具体记录，将按空白模板打印。</p>
      </div>
    </section>
    <template #footer>
      <div class="pt__grow" />
      <AppButton @click="emit('close')">取消</AppButton>
      <AppButton variant="primary" data-testid="print-confirm" @click="print">打印</AppButton>
    </template>
  </AppModal>
</template>

<style scoped>
.pt {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.pt__select {
  display: flex;
  gap: var(--sp-2);
  align-items: center;
  font-size: var(--fs-sm);
}
.pt__paper {
  padding: var(--sp-4);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-md);
  background: var(--surface-2);
}
.pt__title {
  margin: 0 0 var(--sp-2);
  font-size: var(--fs-md);
}
.pt__lines {
  margin: 0;
  padding-left: var(--sp-4);
  color: var(--text-2);
  font-size: var(--fs-sm);
}
.pt__text {
  margin: 0;
  max-height: 320px;
  overflow: auto;
  color: var(--text-2);
  font-family: var(--font-mono, monospace);
  font-size: var(--fs-sm);
  white-space: pre-wrap;
}
.pt__hint {
  color: var(--text-3);
  font-size: var(--fs-xs);
}
.pt__empty {
  margin: 0;
  color: var(--text-3);
  font-size: var(--fs-sm);
}
.pt__grow {
  flex: 1;
}
</style>
