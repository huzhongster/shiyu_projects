<script setup lang="ts">
import { computed } from 'vue'
import { useActionUiStore } from '@/stores/actionUi'
import BatchResultDialog from './BatchResultDialog.vue'
import ColumnConfigPanel from './ColumnConfigPanel.vue'
import ExportDialog from './ExportDialog.vue'
import FilterSchemeDrawer from './FilterSchemeDrawer.vue'
import ImportWizard from './ImportWizard.vue'
import PreviewDialog from './PreviewDialog.vue'
import PrintTemplateModal from './PrintTemplateModal.vue'
import RecordFormDrawer from './RecordFormDrawer.vue'
import ScanDialog from './ScanDialog.vue'

/**
 * 动作承载层：挂在 `App.vue`，按 `useActionUiStore().kind` 渲染对应浮层。
 *
 * services 层的动作处理器只负责「请求界面 + 改数据」，
 * 具体界面全部收敛在这里，`SchemaPage.vue` 与 88 份 `definitions.ts` 零改动。
 */
const store = useActionUiStore()
const kind = computed(() => store.kind)
const printPageId = computed(() => {
  const value = (store.payload as Record<string, unknown>).pageId
  return typeof value === 'string' ? value : undefined
})

function close(): void {
  store.close()
}
</script>

<template>
  <ColumnConfigPanel :open="kind === 'columns'" @close="close" />
  <FilterSchemeDrawer :open="kind === 'filterSchemes'" @close="close" />
  <ImportWizard :open="kind === 'importWizard'" @close="close" />
  <ExportDialog :open="kind === 'exportDialog'" @close="close" />
  <BatchResultDialog :open="kind === 'batchResult'" @close="close" />
  <PrintTemplateModal :open="kind === 'printTemplate'" :page-id="printPageId" @close="close" />
  <ScanDialog :open="kind === 'scan'" @close="close" />
  <RecordFormDrawer :open="kind === 'record'" @close="close" />
  <PreviewDialog :open="kind === 'preview'" @close="close" />
</template>
