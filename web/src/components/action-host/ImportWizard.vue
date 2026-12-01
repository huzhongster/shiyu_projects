<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppModal from '@/components/ui/AppModal.vue'
import { useToast } from '@/composables/useToast'
import { adapterOf } from '@/services/resourceAdapters'
import { reloadSoon } from '@/services/routerBridge'
import { useActionUiStore } from '@/stores/actionUi'
import { downloadCsv, toCsv } from './csv'

/** 导入向导（ui-spec A18）：下载模板 → 选择文件 → 校验 → 逐行入库 → 结果汇总。 */
const TEMPLATE_HEADER = ['编号', '名称', '分类', '负责人', '数量', '状态']
const TEMPLATE_KEYS = ['code', 'name', 'category', 'owner', 'quantity', 'status'] as const

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const toast = useToast()

const label = computed(() => String(store.payload.label ?? '数据'))
const resource = computed(() => String(store.payload.resource ?? ''))
const parsed = ref<Array<Record<string, string>>>([])
const fileName = ref('')
const errors = ref<string[]>([])

watch(
  () => props.open,
  () => {
    if (!props.open) return
    parsed.value = []
    fileName.value = ''
    errors.value = []
  },
  { immediate: true },
)

function downloadTemplate(): void {
  const csv = toCsv(TEMPLATE_HEADER, [
    ['CODE-0001', `示例${label.value}`, '默认分类', '张三', '10', '草稿'],
  ])
  downloadCsv(`${label.value}导入模板.csv`, csv)
}

async function onFile(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  fileName.value = file.name
  const text = (await file.text()).replace(/^\uFEFF/, '')
  errors.value = []
  const lines = text.split(/\r?\n/).filter((line) => line.trim() !== '')
  const body = lines.slice(1)
  const rows: Array<Record<string, string>> = []
  body.forEach((line, index) => {
    const cells = line.split(',').map((cell) => cell.replace(/^"|"$/g, '').trim())
    if (cells.length < TEMPLATE_HEADER.length) {
      errors.value.push(`第 ${index + 2} 行：列数不足（需要 ${TEMPLATE_HEADER.length} 列）`)
      return
    }
    const row: Record<string, string> = {}
    TEMPLATE_KEYS.forEach((key, cellIndex) => {
      row[key] = cells[cellIndex] ?? ''
    })
    if (!row.code) {
      errors.value.push(`第 ${index + 2} 行：编号不能为空`)
      return
    }
    rows.push(row)
  })
  parsed.value = rows
  if (rows.length === 0 && errors.value.length === 0) toast.warning('文件里没有可导入的数据行')
}

function submit(): void {
  if (parsed.value.length === 0) {
    toast.warning('请先选择要导入的文件')
    return
  }
  const adapter = adapterOf(resource.value, label.value)
  const failures: Array<{ id: string; code: string; message: string }> = []
  let success = 0
  parsed.value.forEach((row) => {
    try {
      adapter.create({ ...row })
      success += 1
    } catch (error) {
      failures.push({ id: row.code ?? '', code: row.code ?? '', message: error instanceof Error ? error.message : '未知错误' })
    }
  })
  emit('close')
  if (failures.length > 0) {
    store.show('batchResult', {
      title: `${label.value}导入结果`,
      total: parsed.value.length,
      successCount: success,
      failures,
    })
    return
  }
  toast.success(`成功导入 ${success} 条`)
  reloadSoon()
}
</script>

<template>
  <AppModal :open="open" :title="`导入${label}`" :width="560" @close="emit('close')">
    <section class="im">
      <ol class="im__steps">
        <li>
          <div class="im__step-head">
            <strong>1. 下载模板</strong>
            <AppButton size="sm" data-testid="import-template" @click="downloadTemplate">下载 CSV 模板</AppButton>
          </div>
          <p class="im__hint">表头顺序：{{ TEMPLATE_HEADER.join('、') }}</p>
        </li>
        <li>
          <div class="im__step-head">
            <strong>2. 选择填好的文件</strong>
          </div>
          <input type="file" accept=".csv,text/csv" data-testid="import-file" @change="onFile" />
          <p v-if="fileName" class="im__hint">已选择：{{ fileName }}</p>
        </li>
        <li>
          <div class="im__step-head">
            <strong>3. 校验结果</strong>
          </div>
          <p class="im__hint">可导入 {{ parsed.length }} 行，异常 {{ errors.length }} 行</p>
          <ul v-if="errors.length" class="im__errors">
            <li v-for="item in errors.slice(0, 6)" :key="item">{{ item }}</li>
          </ul>
        </li>
      </ol>
    </section>
    <template #footer>
      <div class="im__grow" />
      <AppButton @click="emit('close')">取消</AppButton>
      <AppButton variant="primary" :disabled="parsed.length === 0" data-testid="import-confirm" @click="submit">
        开始导入
      </AppButton>
    </template>
  </AppModal>
</template>

<style scoped>
.im__steps {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  margin: 0;
  padding-left: var(--sp-5);
}
.im__step-head {
  display: flex;
  gap: var(--sp-3);
  align-items: center;
  justify-content: space-between;
}
.im__hint {
  margin: var(--sp-1) 0 0;
  color: var(--text-3);
  font-size: var(--fs-xs);
}
.im__errors {
  margin: var(--sp-1) 0 0;
  padding-left: var(--sp-4);
  color: var(--danger);
  font-size: var(--fs-xs);
}
.im__grow {
  flex: 1;
}
</style>
