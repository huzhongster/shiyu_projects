<script setup lang="ts">
/**
 * 待办中心抽屉（P3）。
 *
 * 三条纪律与首页简报一致：
 * 1. **排序权在后端**：`priority` 是确定性公式算出来的，前端只按它排，不自己发明分数；
 * 2. **处置必须留痕**：已阅 / 忽略都会写 `todo_action_log`，台账页签读的是同一张表，
 *    所以「谁在什么时候处理了哪条待办」可回溯；
 * 3. **去处理是真深链**：跳转地址来自后端 `link`，不在这里拼路由。
 */
import { computed, ref, watch } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import AppDrawer from '@/components/ui/AppDrawer.vue'
import AppTabs from '@/components/ui/AppTabs.vue'
import type { TabItem } from '@/types/ui'
import { aiApi } from '@/services/aiApi'
import type { TodoActionKey, TodoActionLog } from '@/services/aiApi'
import type { HomeTodoItem } from '@/services/homeApi'

const props = withDefaults(
  defineProps<{
    open: boolean
    todos: HomeTodoItem[]
    total?: number
    loading?: boolean
  }>(),
  { total: 0, loading: false },
)

const emit = defineEmits<{
  close: []
  navigate: [path: string]
  handled: []
}>()

const LEVEL_TEXT = { danger: '高风险', warn: '需关注', info: '提示' } as const
const LEVEL_RANK: Record<string, number> = { danger: 0, warn: 1, info: 2 }
const ACTION_TEXT: Record<TodoActionKey, string> = {
  ACK: '已阅',
  DISPATCH: '已派单',
  DONE: '已处理',
  IGNORE: '已忽略',
}

const tab = ref('list')
const levelFilter = ref<'' | 'danger' | 'warn' | 'info'>('')
const busyKey = ref('')
const errorText = ref('')
const logs = ref<TodoActionLog[]>([])
const logsLoading = ref(false)
const logsLoaded = ref(false)

const tabs = computed<TabItem[]>(() => [
  { key: 'list', label: '待办', count: props.todos.length },
  { key: 'logs', label: '处置台账' },
])

/** 等级筛选 + 后端优先级排序（priority 相同再看条数与等级）。 */
const items = computed(() => {
  const list = props.todos.filter((item) => !levelFilter.value || item.level === levelFilter.value)
  return [...list].sort((a, b) => {
    const byPriority = (b.priority ?? 0) - (a.priority ?? 0)
    if (byPriority) return byPriority
    const byLevel = (LEVEL_RANK[a.level] ?? 9) - (LEVEL_RANK[b.level] ?? 9)
    if (byLevel) return byLevel
    return b.count - a.count
  })
})

const counts = computed(() => ({
  all: props.todos.length,
  danger: props.todos.filter((item) => item.level === 'danger').length,
  warn: props.todos.filter((item) => item.level === 'warn').length,
  info: props.todos.filter((item) => item.level === 'info').length,
}))

function slaText(value?: string): string {
  if (!value) return ''
  return value.slice(5, 16).replace('T', ' ')
}

function hintText(item: HomeTodoItem): string {
  if (item.overdueDays && item.overdueDays > 0) return `已逾期 ${item.overdueDays} 天`
  if (item.slaDueAt) return `建议 ${slaText(item.slaDueAt)} 前处理`
  return item.hint
}

function go(item: HomeTodoItem): void {
  if (!item.link) return
  emit('navigate', item.link)
  emit('close')
}

async function record(item: HomeTodoItem, action: TodoActionKey): Promise<void> {
  if (busyKey.value) return
  busyKey.value = item.key
  errorText.value = ''
  try {
    await aiApi.recordTodoAction({
      todoKey: item.key,
      action,
      todoRef: item.link,
      note: item.label,
    })
    if (action !== 'ACK') logsLoaded.value = false
    emit('handled')
  } catch (error) {
    errorText.value = error instanceof Error ? error.message : '记录失败，请稍后重试'
  } finally {
    busyKey.value = ''
  }
}

async function loadLogs(): Promise<void> {
  logsLoading.value = true
  errorText.value = ''
  try {
    const result = await aiApi.todoLogs({ limit: 50 })
    logs.value = result.items ?? []
    logsLoaded.value = true
  } catch (error) {
    errorText.value = error instanceof Error ? error.message : '台账加载失败'
  } finally {
    logsLoading.value = false
  }
}

watch(
  () => [props.open, tab.value] as const,
  ([open, current]) => {
    if (open && current === 'logs' && !logsLoaded.value) void loadLogs()
  },
  { immediate: true },
)

watch(
  () => props.open,
  (open) => {
    if (open) {
      errorText.value = ''
      levelFilter.value = ''
    }
  },
)
</script>

<template>
  <AppDrawer :open="open" title="待办中心" :width="640" @close="emit('close')">
    <div class="todo-drawer">
      <p class="todo-drawer__intro">
        共 {{ total }} 条待办，按优先级从高到低排列；处理完记得回来点「已阅」，台账会记一笔。
      </p>

      <AppTabs v-model="tab" :items="tabs" aria-label="待办中心分区" />

      <p v-if="errorText" class="todo-drawer__error">
        {{ errorText }}
        <button type="button" class="todo-drawer__link" @click="loadLogs">重试</button>
      </p>

      <template v-if="tab === 'list'">
        <div class="todo-drawer__filters">
          <button
            v-for="option in [
              { key: '', label: `全部 ${counts.all}` },
              { key: 'danger', label: `高风险 ${counts.danger}` },
              { key: 'warn', label: `需关注 ${counts.warn}` },
              { key: 'info', label: `提示 ${counts.info}` },
            ]"
            :key="option.key"
            type="button"
            class="todo-drawer__chip"
            :class="{ 'is-active': levelFilter === option.key }"
            @click="levelFilter = option.key as '' | 'danger' | 'warn' | 'info'"
          >
            {{ option.label }}
          </button>
        </div>

        <p v-if="loading" class="todo-drawer__state">正在加载待办…</p>
        <p v-else-if="!items.length" class="todo-drawer__state">这个筛选下没有待办，可以放心了。</p>

        <ul v-else class="todo-drawer__list">
          <li v-for="item in items" :key="item.key" class="todo-drawer__item" :class="`is-${item.level}`">
            <div class="todo-drawer__row">
              <span class="todo-drawer__level">{{ LEVEL_TEXT[item.level] }}</span>
              <span class="todo-drawer__label">{{ item.label }}</span>
              <span class="todo-drawer__count num">{{ item.count }}</span>
              <span v-if="item.priority !== undefined" class="todo-drawer__priority num">
                P{{ item.priority }}
              </span>
            </div>
            <p class="todo-drawer__hint">
              {{ hintText(item) }}
              <template v-if="item.recommendAssignee">
                · 建议找 {{ item.recommendAssignee }}
                <span v-if="item.recommendReason" class="todo-drawer__muted">（{{ item.recommendReason }}）</span>
              </template>
            </p>
            <div class="todo-drawer__ops">
              <AppButton size="sm" variant="text" @click="go(item)">去处理 ›</AppButton>
              <AppButton
                size="sm"
                variant="text"
                :loading="busyKey === item.key"
                @click="record(item, 'ACK')"
              >
                已阅
              </AppButton>
              <AppButton
                size="sm"
                variant="text"
                :loading="busyKey === item.key"
                @click="record(item, 'IGNORE')"
              >
                忽略
              </AppButton>
            </div>
          </li>
        </ul>
      </template>

      <template v-else>
        <p v-if="logsLoading" class="todo-drawer__state">正在加载台账…</p>
        <p v-else-if="!logs.length" class="todo-drawer__state">还没有处置记录。</p>
        <ul v-else class="todo-drawer__logs">
          <li v-for="log in logs" :key="log.id" class="todo-drawer__log">
            <span class="todo-drawer__log-time num">{{ log.createdAt ?? '—' }}</span>
            <span class="todo-drawer__log-action">{{ ACTION_TEXT[log.action as TodoActionKey] ?? log.action }}</span>
            <span class="todo-drawer__log-note">{{ log.note || log.todoKey }}</span>
            <span class="todo-drawer__muted">{{ log.operatorName || `用户 ${log.operatorId}` }}</span>
          </li>
        </ul>
      </template>
    </div>
  </AppDrawer>
</template>

<style scoped>
.todo-drawer {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.todo-drawer__intro {
  margin: 0;
  font-size: var(--fs-12);
  color: var(--text-3);
}

.todo-drawer__error {
  margin: 0;
  padding: var(--sp-2) var(--sp-3);
  font-size: var(--fs-13);
  color: var(--danger);
  background: var(--danger-soft);
  border-radius: var(--r-sm);
}

.todo-drawer__link {
  margin-left: var(--sp-2);
  color: var(--link-action);
  text-decoration: underline;
  background: none;
  border: 0;
  cursor: pointer;
}

.todo-drawer__filters {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
}

.todo-drawer__chip {
  padding: 3px 10px;
  font-size: var(--fs-12);
  color: var(--text-2);
  background: var(--fill-1);
  border: 1px solid transparent;
  border-radius: var(--r-full);
  cursor: pointer;
}

.todo-drawer__chip.is-active {
  color: var(--brand-ink);
  background: var(--brand-soft);
  border-color: var(--brand-400);
}

.todo-drawer__state {
  margin: 0;
  padding: var(--sp-4) 0;
  font-size: var(--fs-13);
  color: var(--text-3);
  text-align: center;
}

.todo-drawer__list,
.todo-drawer__logs {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.todo-drawer__item {
  padding: var(--sp-3);
  background: var(--surface);
  border: 1px solid var(--line);
  border-left: 3px solid var(--line-strong);
  border-radius: var(--r-sm);
}

.todo-drawer__item.is-danger {
  border-left-color: var(--danger);
}

.todo-drawer__item.is-warn {
  border-left-color: var(--warn);
}

.todo-drawer__item.is-info {
  border-left-color: var(--info);
}

.todo-drawer__row {
  display: flex;
  gap: var(--sp-2);
  align-items: center;
}

.todo-drawer__level {
  flex: none;
  padding: 1px 6px;
  font-size: var(--fs-10);
  color: var(--text-2);
  background: var(--fill-2);
  border-radius: var(--r-sm);
}

.todo-drawer__label {
  font-size: var(--fs-14);
  color: var(--text-1);
}

.todo-drawer__count {
  font-family: var(--font-mono);
  font-size: var(--fs-16);
  color: var(--text-1);
}

.todo-drawer__priority {
  margin-left: auto;
  padding: 1px 6px;
  font-family: var(--font-mono);
  font-size: var(--fs-10);
  color: var(--brand-ink);
  background: var(--brand-soft);
  border-radius: var(--r-sm);
}

.todo-drawer__hint {
  margin: 4px 0 0;
  font-size: var(--fs-12);
  color: var(--text-2);
}

.todo-drawer__ops {
  display: flex;
  gap: var(--sp-1);
  margin-top: var(--sp-1);
}

.todo-drawer__log {
  display: flex;
  gap: var(--sp-2);
  align-items: baseline;
  padding: var(--sp-2) 0;
  font-size: var(--fs-12);
  border-bottom: 1px solid var(--line);
}

.todo-drawer__log-time {
  color: var(--text-3);
  font-family: var(--font-mono);
}

.todo-drawer__log-action {
  flex: none;
  padding: 0 6px;
  color: var(--text-on-brand);
  background: var(--brand-500);
  border-radius: var(--r-sm);
}

.todo-drawer__log-note {
  flex: 1;
  color: var(--text-1);
}

.todo-drawer__muted {
  font-size: var(--fs-12);
  color: var(--text-3);
}
</style>
