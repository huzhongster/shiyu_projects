<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppInput from '@/components/ui/AppInput.vue'
import { useToast } from '@/composables/useToast'
import { currentQuery, reloadWithQuery } from '@/services/routerBridge'
import { useActionUiStore } from '@/stores/actionUi'

/**
 * 筛选方案（ui-spec A02 / A03）。
 * 当前条件整体存取；「应用」需要整页重载，因为 `SchemaPage` 不监听 `route.query`。
 */
interface FilterScheme {
  id: string
  name: string
  query: Record<string, string>
}

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: [] }>()

const store = useActionUiStore()
const toast = useToast()

const pageId = computed(() => String(store.payload.pageId ?? ''))
const label = computed(() => String(store.payload.label ?? '列表'))
const schemes = ref<FilterScheme[]>([])
const draftName = ref('')

function storageKey(): string {
  return `ui.filterSchemes.${pageId.value}`
}

function load(): void {
  try {
    const raw = window.localStorage.getItem(storageKey())
    const parsed: unknown = raw ? JSON.parse(raw) : []
    schemes.value = Array.isArray(parsed) ? (parsed as FilterScheme[]) : []
  } catch {
    schemes.value = []
  }
}

function persist(): void {
  window.localStorage.setItem(storageKey(), JSON.stringify(schemes.value))
}

watch(
  () => [props.open, pageId.value] as const,
  () => {
    if (!props.open) return
    load()
    draftName.value = ''
  },
  { immediate: true },
)

function currentConditionCount(): number {
  return Object.keys(currentQuery()).length
}

function saveCurrent(): void {
  const name = draftName.value.trim() || `方案 ${schemes.value.length + 1}`
  const query = currentQuery()
  if (Object.keys(query).length === 0) {
    toast.warning('当前没有任何筛选条件，请先在筛选栏设置')
    return
  }
  schemes.value = [...schemes.value, { id: `fs-${Date.now()}`, name, query }]
  persist()
  draftName.value = ''
  toast.success(`已保存筛选方案「${name}」`)
}

function apply(scheme: FilterScheme): void {
  emit('close')
  reloadWithQuery(scheme.query)
}

function remove(scheme: FilterScheme): void {
  schemes.value = schemes.value.filter((item) => item.id !== scheme.id)
  persist()
  toast.success('已删除筛选方案')
}
</script>

<template>
  <AppDrawer :open="open" :title="`筛选方案 · ${label}`" :width="480" show-footer @close="emit('close')">
    <section class="fs">
      <div class="fs__save">
        <AppInput v-model="draftName" placeholder="给当前筛选条件命名" testid="filter-scheme-name" />
        <AppButton variant="primary" data-testid="filter-scheme-save" @click="saveCurrent">保存当前条件</AppButton>
      </div>
      <p class="fs__hint">当前筛选条件数：{{ currentConditionCount() }}</p>

      <ul v-if="schemes.length" class="fs__list">
        <li v-for="scheme in schemes" :key="scheme.id" class="fs__item">
          <div class="fs__meta">
            <strong>{{ scheme.name }}</strong>
            <span>{{ Object.keys(scheme.query).length }} 个条件</span>
          </div>
          <div class="fs__ops">
            <AppButton size="sm" :data-testid="`filter-apply-${scheme.id}`" @click="apply(scheme)">应用</AppButton>
            <AppButton size="sm" variant="text" @click="remove(scheme)">删除</AppButton>
          </div>
        </li>
      </ul>
      <p v-else class="fs__empty">还没有保存的方案，设置好筛选条件后点「保存当前条件」。</p>
    </section>
    <template #footer>
      <div class="fs__grow" />
      <AppButton @click="emit('close')">关闭</AppButton>
    </template>
  </AppDrawer>
</template>

<style scoped>
.fs {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.fs__save {
  display: flex;
  gap: var(--sp-2);
}
.fs__save > :first-child {
  flex: 1;
}
.fs__hint,
.fs__empty {
  margin: 0;
  color: var(--text-3);
  font-size: var(--fs-xs);
}
.fs__list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  margin: 0;
  padding: 0;
  list-style: none;
}
.fs__item {
  display: flex;
  gap: var(--sp-3);
  align-items: center;
  justify-content: space-between;
  padding: var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
}
.fs__meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.fs__meta span {
  color: var(--text-3);
  font-size: var(--fs-xs);
}
.fs__ops {
  display: flex;
  gap: var(--sp-2);
}
.fs__grow {
  flex: 1;
}
</style>
