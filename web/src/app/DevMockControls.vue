<script setup lang="ts">
import { storeToRefs } from 'pinia'
import AppInput from '@/components/ui/AppInput.vue'
import AppSelect from '@/components/ui/AppSelect.vue'
import { useAppStore } from './store'
import type { MockScenario } from './store'
import type { SelectValue } from '@/types/ui'

const store = useAppStore()
const { mockScenario, mockDelay } = storeToRefs(store)
const scenarioOptions: Array<{ label: string; value: MockScenario }> = [
  { label: '正常数据', value: 'normal' },
  { label: '空态数据', value: 'empty' },
  { label: '异常数据', value: 'error' },
]

function changeScenario(value: SelectValue): void {
  store.setMockScenario(value as MockScenario)
}

function changeDelay(value: string): void {
  store.setMockDelay(Number(value) || 0)
}

const isDev = import.meta.env.DEV
</script>

<template>
  <div v-if="isDev" class="dev-mock" aria-label="Mock 开发辅助">
    <AppSelect size="sm" :model-value="mockScenario" :options="scenarioOptions" aria-label="Mock 场景" @update:model-value="changeScenario" />
    <AppInput size="sm" type="number" :model-value="mockDelay" unit="ms" aria-label="Mock 延迟" @update:model-value="changeDelay" />
  </div>
</template>

<style scoped>
.dev-mock {
  display: grid;
  grid-template-columns: 112px 112px;
  gap: var(--sp-2);
}
</style>
