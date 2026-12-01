<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import { useToast } from '@/composables/useToast'
import {
  DENSITY_OPTIONS,
  applyColumnVisibility,
  columnOptionsOf,
  currentDensity,
  setDensity,
} from '@/services/columns'
import type { ColumnOption, RowDensity } from '@/services/columns'
import { useActionUiStore } from '@/stores/actionUi'

/**
 * 列配置 + 行高（ui-spec A05 / A23 / A39）。
 * 保存时直接改写 `schema.table.columns` 指向的响应式数组，表格立即重排。
 */
const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const toast = useToast()

const pageId = computed(() => String(store.payload.pageId ?? ''))
const label = computed(() => String(store.payload.label ?? '列表'))
const options = ref<ColumnOption[]>([])
const density = ref<RowDensity>('standard')

watch(
  () => [props.open, pageId.value] as const,
  () => {
    if (!props.open) return
    options.value = columnOptionsOf(pageId.value).map((option) => ({ ...option }))
    density.value = currentDensity()
  },
  { immediate: true },
)

function toggle(option: ColumnOption): void {
  if (option.locked) return
  option.visible = !option.visible
}

function reset(): void {
  options.value = options.value.map((option) => ({ ...option, visible: true }))
}

function save(): void {
  applyColumnVisibility(
    pageId.value,
    options.value.filter((option) => !option.visible).map((option) => option.key),
  )
  setDensity(density.value)
  toast.success('列配置已保存')
  emit('close')
}
</script>

<template>
  <AppDrawer :open="open" :title="`列配置 · ${label}`" :width="400" show-footer @close="emit('close')">
    <section class="cfg">
      <h3 class="cfg__title">显示列</h3>
      <ul class="cfg__list">
        <li v-for="option in options" :key="option.key" class="cfg__item">
          <label class="cfg__check">
            <input
              type="checkbox"
              :checked="option.visible"
              :disabled="option.locked"
              :data-testid="`col-${option.key}`"
              @change="toggle(option)"
            />
            <span>{{ option.title }}</span>
            <span v-if="option.locked" class="cfg__lock">固定</span>
          </label>
        </li>
      </ul>

      <h3 class="cfg__title">行高</h3>
      <div class="cfg__density">
        <label v-for="item in DENSITY_OPTIONS" :key="item.value" class="cfg__radio">
          <input v-model="density" type="radio" name="row-density" :value="item.value" :data-testid="`density-${item.value}`" />
          <span>{{ item.label }}</span>
          <em>{{ item.height }}px</em>
        </label>
      </div>
    </section>
    <template #footer>
      <AppButton @click="reset">恢复默认</AppButton>
      <div class="cfg__grow" />
      <AppButton @click="emit('close')">取消</AppButton>
      <AppButton variant="primary" data-testid="columns-save" @click="save">保存</AppButton>
    </template>
  </AppDrawer>
</template>

<style scoped>
.cfg {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
}
.cfg__title {
  margin: 0;
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text-2);
}
.cfg__list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}
.cfg__item {
  border-bottom: 1px dashed var(--line);
}
.cfg__check {
  display: flex;
  gap: var(--sp-2);
  align-items: center;
  padding: var(--sp-2) 0;
  cursor: pointer;
}
.cfg__check input:disabled + span {
  color: var(--text-3);
}
.cfg__lock {
  margin-left: auto;
  padding: 0 var(--sp-2);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  color: var(--text-3);
  font-size: var(--fs-xs);
}
.cfg__density {
  display: flex;
  gap: var(--sp-2);
}
.cfg__radio {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: var(--sp-1);
  align-items: center;
  padding: var(--sp-2);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  cursor: pointer;
}
.cfg__radio em {
  color: var(--text-3);
  font-size: var(--fs-xs);
  font-style: normal;
}
.cfg__grow {
  flex: 1;
}
</style>
