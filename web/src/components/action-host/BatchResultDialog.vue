<script setup lang="ts">
import { computed } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppModal from '@/components/ui/AppModal.vue'
import { useActionUiStore } from '@/stores/actionUi'
import type { BatchFailureRow } from '@/stores/actionUi'
import { downloadCsv, timestampSuffix, toCsv } from './csv'

/** 批量执行结果（ui-spec A10 / A22）：成功与失败逐条可核对，失败可下载。 */
const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()
void props

const store = useActionUiStore()

const title = computed(() => String(store.payload.title ?? '批量执行结果'))
const total = computed(() => Number(store.payload.total ?? 0))
const successCount = computed(() => Number(store.payload.successCount ?? 0))
const failures = computed<BatchFailureRow[]>(() => store.payload.failures ?? [])
const failedCount = computed(() => failures.value.length)

function download(): void {
  const csv = toCsv(
    ['记录编号', '失败原因'],
    failures.value.map((item) => [item.code, item.message]),
  )
  downloadCsv(`失败清单-${timestampSuffix()}.csv`, csv)
}
</script>

<template>
  <AppModal :open="open" :title="title" :width="560" @close="emit('close')">
    <section class="br">
      <p class="br__summary">
        共 {{ total }} 条，<strong class="br__ok">成功 {{ successCount }} 条</strong>，
        <strong :class="failedCount ? 'br__fail' : 'br__ok'">失败 {{ failedCount }} 条</strong>
      </p>
      <table v-if="failedCount" class="br__table">
        <thead>
          <tr><th>记录编号</th><th>失败原因</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in failures" :key="item.id">
            <td>{{ item.code }}</td>
            <td>{{ item.message }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="br__empty">全部成功，无需处理。</p>
    </section>
    <template #footer>
      <div class="br__grow" />
      <AppButton v-if="failedCount" data-testid="batch-download-failed" @click="download">下载失败清单</AppButton>
      <AppButton variant="primary" @click="emit('close')">知道了</AppButton>
    </template>
  </AppModal>
</template>

<style scoped>
.br {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.br__summary {
  margin: 0;
}
.br__ok {
  color: var(--success);
}
.br__fail {
  color: var(--danger);
}
.br__table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-sm);
}
.br__table th,
.br__table td {
  padding: var(--sp-2);
  border-bottom: 1px solid var(--line);
  text-align: left;
}
.br__table th {
  color: var(--text-1);
  font-weight: 700;
}
.br__empty {
  margin: 0;
  color: var(--text-3);
}
.br__grow {
  flex: 1;
}
</style>
