<script setup lang="ts">
/**
 * MOB-05 任务详情。
 *
 * 工人点进任务，只可能想干三件事：开工、报工、完工。
 * 所以底部固定一条动作栏，按后端下发的 `allowedEvents` / `canStart` / `canFinish` 决定按钮，
 * 前端不猜状态机——猜错会让工人点了报错。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useAppStore } from '@/app/store'
import { mobileApi, type MobileTask } from '@/services/mobileApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const route = useRoute()
const router = useRouter()
const store = useAppStore()

const loading = ref(false)
const busy = ref('')
const error = ref('')
const task = ref<MobileTask | null>(null)

const taskId = computed(() => Number(route.query.taskId ?? 0))
const events = computed(() => new Set(task.value?.allowedEvents ?? []))
const records = computed(() => task.value?.dispatchRecords ?? [])

function qty(value: number | string | undefined | null): string {
  const num = Number(value ?? 0)
  return Number.isInteger(num) ? String(num) : num.toFixed(2)
}

async function load(): Promise<void> {
  if (!taskId.value) {
    error.value = '缺少任务参数'
    return
  }
  loading.value = true
  try {
    task.value = await mobileApi.taskDetail(taskId.value)
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

async function act(action: 'claim' | 'start' | 'finish' | 'release'): Promise<void> {
  if (!taskId.value) return
  busy.value = action
  try {
    await mobileApi[action](taskId.value)
    store.notify(
      action === 'claim' ? '已领取' : action === 'start' ? '已开工' : action === 'finish' ? '已完工' : '已释放',
      'success',
    )
    await load()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busy.value = ''
  }
}

function report(): void {
  void router.push({ path: '/mobile/MOB-03', query: { taskId: String(taskId.value) } })
}

/** 后端时间是 `2026-11-06T12:51:34+08:00`，工人只需要「11-06 12:51」。 */
function when(value: unknown): string {
  const text = String(value ?? '')
  if (!text) return ''
  const [day = '', clock = ''] = text.replace(' ', 'T').split('T')
  return `${day.slice(5)} ${clock.slice(0, 5)}`.trim()
}

onMounted(() => void load())
</script>

<template>
  <div class="mob-detail" data-testid="mob-task-detail">
    <p v-if="error" class="mob-alert">{{ error }}</p>
    <p v-else-if="loading && !task" class="mob-hint">加载中…</p>

    <template v-if="task">
      <section class="mob-detail__hero">
        <span class="mob-detail__status">{{ task.statusLabel || task.status }}</span>
        <strong class="mob-detail__process">
          {{ task.processName || task.processNameSnapshot || '工序' }}
        </strong>
        <p class="mob-detail__no">{{ task.woNo }} · {{ task.productName }}</p>
        <div class="mob-detail__grid">
          <div>
            <span>计划</span>
            <b>{{ qty(task.planQty) }}</b>
          </div>
          <div>
            <span>已报</span>
            <b>{{ qty(task.goodQty) }}</b>
          </div>
          <div>
            <span>剩余</span>
            <b>{{ qty(task.remainingQty) }}</b>
          </div>
        </div>
      </section>

      <section class="mob-detail__card">
        <header>工单信息</header>
        <dl>
          <div><dt>工单号</dt><dd>{{ task.workOrder?.woNo || task.woNo }}</dd></div>
          <div><dt>产品</dt><dd>{{ task.workOrder?.productName || task.productName }}</dd></div>
          <div><dt>工单状态</dt><dd>{{ task.workOrder?.statusLabel || task.workOrder?.status || '—' }}</dd></div>
          <div><dt>指派人</dt><dd>{{ task.assigneeName || '未指派' }}</dd></div>
        </dl>
      </section>

      <section v-if="records.length" class="mob-detail__card">
        <header>派工记录</header>
        <ul class="mob-detail__records">
          <li v-for="(row, index) in records" :key="index">
            <span>{{ row.actionLabel || row.action }}</span>
            <span>{{ when(row.createdAt) }}</span>
          </li>
        </ul>
      </section>

      <div class="mob-detail__bar">
        <button
          v-if="events.has('CLAIM')"
          type="button"
          class="mob-btn mob-btn--ghost"
          :disabled="busy === 'claim'"
          @click="act('claim')"
        >
          领取
        </button>
        <button
          v-if="task.canStart"
          type="button"
          class="mob-btn mob-btn--ghost"
          :disabled="busy === 'start'"
          @click="act('start')"
        >
          开工
        </button>
        <button type="button" class="mob-btn mob-btn--primary" data-testid="mob-detail-report" @click="report">
          去报工
        </button>
        <button
          v-if="task.canFinish"
          type="button"
          class="mob-btn mob-btn--ghost"
          :disabled="busy === 'finish'"
          @click="act('finish')"
        >
          完工
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.mob-detail {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap);
  padding-bottom: 72px;
}

.mob-detail__hero {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--mob-pad);
  border-radius: 14px;
  background: linear-gradient(135deg, var(--brand-600), var(--brand-500));
  color: #fff;
}

.mob-detail__status {
  align-self: flex-start;
  padding: 1px 8px;
  border-radius: var(--r-full);
  background: rgba(255 255 255 / 22%);
  font-size: var(--mob-t-xs);
}

.mob-detail__process {
  font-size: var(--mob-t-xl);
  font-weight: 700;
}

.mob-detail__no {
  margin: 0;
  font-size: var(--mob-t-xs);
  opacity: 0.9;
}

.mob-detail__grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid rgba(255 255 255 / 24%);
}

.mob-detail__grid span {
  display: block;
  font-size: var(--mob-t-xs);
  opacity: 0.85;
}

.mob-detail__grid b {
  font-size: var(--mob-t-l);
}

.mob-detail__card {
  padding: 12px var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.mob-detail__card header {
  margin-bottom: 8px;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-detail__card dl {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
}

.mob-detail__card dl div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: var(--mob-t-s);
}

.mob-detail__card dt {
  color: var(--text-3);
}

.mob-detail__card dd {
  margin: 0;
  color: var(--text-1);
  text-align: right;
}

.mob-detail__records {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mob-detail__records li {
  display: flex;
  justify-content: space-between;
  color: var(--text-2);
  font-size: var(--mob-t-xs);
}

.mob-detail__bar {
  position: fixed;
  right: 0;
  bottom: 0;
  left: 0;
  display: flex;
  gap: 8px;
  padding: 10px var(--mob-pad) calc(10px + var(--mob-safe-bottom));
  border-top: 1px solid var(--line);
  background: var(--surface);
}

.mob-btn {
  flex: 1;
  min-height: var(--mob-btn-h);
  border-radius: 10px;
  font-size: var(--mob-t);
  font-weight: 600;
}

.mob-btn--primary {
  border: 0;
  background: var(--brand-500);
  color: #fff;
}

.mob-btn--ghost {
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
