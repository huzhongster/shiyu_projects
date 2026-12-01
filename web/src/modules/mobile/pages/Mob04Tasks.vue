<script setup lang="ts">
/**
 * MOB-04 我的任务。
 *
 * 两个页签：已经派给我的（开工 / 报工）、还没人领的（领取）。
 * 每张卡只显示工人真正要看的三件事：工序、产品、还剩多少。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { useAppStore } from '@/app/store'
import { mobileApi, type MobileTask } from '@/services/mobileApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const router = useRouter()
const store = useAppStore()

const tab = ref<'mine' | 'available'>('mine')
const loading = ref(false)
const error = ref('')
const mine = ref<MobileTask[]>([])
const available = ref<MobileTask[]>([])
const claiming = ref<number | null>(null)

const rows = computed(() => (tab.value === 'mine' ? mine.value : available.value))

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [myPage, freePage] = await Promise.all([
      mobileApi.tasks({ pageSize: 50 }),
      mobileApi.availableTasks({ pageSize: 50 }),
    ])
    mine.value = myPage.list ?? []
    available.value = freePage.list ?? []
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

function open(task: MobileTask): void {
  void router.push({ path: '/mobile/MOB-05', query: { taskId: String(task.id) } })
}

async function claim(task: MobileTask): Promise<void> {
  claiming.value = task.id
  try {
    await mobileApi.claim(task.id)
    store.notify('已领取，去开工吧', 'success')
    // 先切页签再拉数据，否则卡片会短暂留在「可领取」里，让人以为没领到
    tab.value = 'mine'
    await load()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    claiming.value = null
  }
}

function qty(value: number | string | undefined): string {
  const num = Number(value ?? 0)
  return Number.isInteger(num) ? String(num) : num.toFixed(2)
}

onMounted(() => void load())
</script>

<template>
  <div class="mob-tasks-page" data-testid="mob-tasks-page">
    <nav class="mob-seg">
      <button type="button" :class="{ 'is-on': tab === 'mine' }" @click="tab = 'mine'">
        我的任务<i>{{ mine.length }}</i>
      </button>
      <button type="button" :class="{ 'is-on': tab === 'available' }" @click="tab = 'available'">
        可领取<i>{{ available.length }}</i>
      </button>
    </nav>

    <p v-if="error" class="mob-alert">{{ error }}</p>
    <p v-else-if="loading" class="mob-hint">加载中…</p>
    <p v-else-if="!rows.length" class="mob-hint">
      {{ tab === 'mine' ? '目前没有派给你的任务' : '暂时没有可领取的任务' }}
    </p>

    <ul class="mob-task-list">
      <li v-for="task in rows" :key="task.id">
        <article class="mob-task" :data-testid="`mob-task-${task.id}`">
          <button type="button" class="mob-task__main" @click="open(task)">
            <div class="mob-task__head">
              <strong>{{ task.processName || task.processNameSnapshot || '工序' }}</strong>
              <span class="mob-task__status">{{ task.statusLabel || task.status }}</span>
            </div>
            <div class="mob-task__product">{{ task.woNo }} · {{ task.productName }}</div>
            <div class="mob-task__qty">
              剩余 <b>{{ qty(task.remainingQty) }}</b>
              <template v-if="task.planQty"> / 计划 {{ qty(task.planQty) }}</template>
            </div>
          </button>
          <div v-if="tab === 'available'" class="mob-task__foot">
            <button
              type="button"
              class="mob-task__claim"
              :disabled="claiming === task.id"
              @click="claim(task)"
            >
              {{ claiming === task.id ? '领取中…' : '领取' }}
            </button>
          </div>
          <div v-else class="mob-task__foot">
            <button type="button" class="mob-task__go" @click="router.push({ path: '/mobile/MOB-03', query: { taskId: String(task.id) } })">
              直接报工
            </button>
            <button type="button" class="mob-task__ghost" @click="open(task)">详情</button>
          </div>
        </article>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.mob-tasks-page {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap);
}

.mob-seg {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  padding: 4px;
  border-radius: 10px;
  background: var(--fill-1);
}

.mob-seg button {
  min-height: 38px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--text-2);
  font-size: var(--mob-t-s);
}

.mob-seg button.is-on {
  background: var(--surface);
  color: var(--text-1);
  font-weight: 600;
  box-shadow: 0 1px 3px rgb(0 0 0 / 8%);
}

.mob-seg i {
  margin-left: 4px;
  font-style: normal;
  font-size: var(--mob-t-xs);
  color: var(--text-3);
}

.mob-task-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mob-task {
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
  overflow: hidden;
}

.mob-task__main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 12px var(--mob-pad);
  border: 0;
  background: transparent;
  text-align: left;
  color: var(--text-1);
}

.mob-task__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.mob-task__head strong {
  font-size: var(--mob-t-l);
}

.mob-task__status {
  padding: 1px 8px;
  border-radius: var(--r-full);
  background: var(--brand-50);
  color: var(--brand-ink);
  font-size: var(--mob-t-xs);
}

.mob-task__product {
  color: var(--text-2);
  font-size: var(--mob-t-s);
}

.mob-task__qty {
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-task__qty b {
  color: var(--text-1);
  font-size: var(--mob-t);
}

.mob-task__foot {
  display: flex;
  gap: 8px;
  padding: 0 var(--mob-pad) 12px;
}

.mob-task__claim,
.mob-task__go,
.mob-task__ghost {
  flex: 1;
  min-height: var(--touch-min);
  border-radius: 8px;
  font-size: var(--mob-t-s);
}

.mob-task__claim,
.mob-task__go {
  border: 0;
  background: var(--brand-500);
  color: #fff;
  font-weight: 600;
}

.mob-task__ghost {
  border: 1px solid var(--line-strong);
  background: var(--surface);
  color: var(--text-1);
}

.mob-alert {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--mob-t-xs);
}

.mob-hint {
  margin: 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}
</style>
