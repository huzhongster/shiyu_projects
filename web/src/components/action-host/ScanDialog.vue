<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppInput from '@/components/ui/AppInput.vue'
import AppModal from '@/components/ui/AppModal.vue'
import { useToast } from '@/composables/useToast'
import { adapterOf } from '@/services/resourceAdapters'
import { useActionUiStore } from '@/stores/actionUi'

/** 扫码（移动端 / 终端）：无摄像头环境下降级为手动输入编码。 */
const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const toast = useToast()

const label = computed(() => String(store.payload.label ?? '记录'))
const resource = computed(() => String(store.payload.resource ?? ''))
const code = ref('')

watch(
  () => props.open,
  () => {
    if (props.open) code.value = ''
  },
  { immediate: true },
)

function submit(): void {
  const value = code.value.trim()
  if (!value) {
    toast.warning('请输入或扫描编号')
    return
  }
  const adapter = adapterOf(resource.value, label.value)
  const hit = adapter.list({ page: 1, pageSize: 100000, filters: {} }).find((row) => String(row.code) === value)
  if (hit) {
    toast.success(`已识别${label.value}：${value}`)
    emit('close')
    return
  }
  toast.warning(`未找到编号为 ${value} 的${label.value}`)
}
</script>

<template>
  <AppModal :open="open" :title="`扫码识别${label}`" :width="480" @close="emit('close')">
    <section class="scan">
      <div class="scan__frame">将条码 / 二维码置于取景框内</div>
      <AppInput v-model="code" label="或手动输入编号" placeholder="例如 WO-2024-0001" testid="scan-input" />
    </section>
    <template #footer>
      <div class="scan__grow" />
      <AppButton @click="emit('close')">取消</AppButton>
      <AppButton variant="primary" data-testid="scan-confirm" @click="submit">确认识别</AppButton>
    </template>
  </AppModal>
</template>

<style scoped>
.scan {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.scan__frame {
  display: grid;
  place-items: center;
  height: 160px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
  background: var(--surface-2);
  color: var(--text-3);
  font-size: var(--fs-sm);
}
.scan__grow {
  flex: 1;
}
</style>
