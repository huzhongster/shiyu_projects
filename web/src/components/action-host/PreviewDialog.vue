<script setup lang="ts">
import { computed } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppModal from '@/components/ui/AppModal.vue'
import { useActionUiStore } from '@/stores/actionUi'

/** 表单预览（C 类页面「预览」动作）：以只读方式展示当前填写内容。 */
const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const entries = computed(() => {
  const labels = new Map<string, string>()
  ;(store.payload.columns ?? []).forEach((column) => labels.set(column.key, column.title))
  return Object.entries(store.payload.values ?? {}).map(([key, value]) => ({
    key,
    title: labels.get(key) ?? key,
    text: value === '' || value === undefined || value === null ? '—' : String(value),
  }))
})
void props
</script>

<template>
  <AppModal :open="open" title="表单预览" :width="560" @close="emit('close')">
    <section class="pv">
      <dl v-if="entries.length" class="pv__list">
        <template v-for="entry in entries" :key="entry.key">
          <dt>{{ entry.title }}</dt>
          <dd>{{ entry.text }}</dd>
        </template>
      </dl>
      <p v-else class="pv__empty">表单尚未填写内容。</p>
    </section>
    <template #footer>
      <div class="pv__grow" />
      <AppButton variant="primary" @click="emit('close')">关闭</AppButton>
    </template>
  </AppModal>
</template>

<style scoped>
.pv__list {
  display: grid;
  grid-template-columns: 140px 1fr;
  gap: var(--sp-2) var(--sp-3);
  margin: 0;
  font-size: var(--fs-sm);
}
.pv__list dt {
  color: var(--text-3);
}
.pv__list dd {
  margin: 0;
}
.pv__empty {
  margin: 0;
  color: var(--text-3);
}
.pv__grow {
  flex: 1;
}
</style>
