<script setup lang="ts">
/**
 * SCR-02 安灯看板（车间大屏）。
 *
 * 与 SCR-01 不同，安灯看板不含用户自定义布局，直接用 `/andon/board` 的
 * 卡片 + 未闭环列表 + 分组统计，30s 轮询。全程无交互弹窗，
 * 只保留「刷新 / 全屏 / 返回」三个离线也能点的控制。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { andonApi, type AndonBoard, type AndonCall } from '@/services/mfgApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import { formatDateTime } from '@/services/qualityApi'

const REFRESH_SECONDS = 30

const board = ref<AndonBoard | null>(null)
const loading = ref(false)
const error = ref('')
const clock = ref(new Date())
const lastUpdated = ref<Date | null>(null)
const fullscreen = ref(false)

let pollTimer: number | null = null
let clockTimer: number | null = null

const calls = computed<AndonCall[]>(() => board.value?.calls ?? [])
const cards = computed(() => board.value?.cards ?? [])
const byType = computed(() => chartRows(board.value?.byType ?? []))
const byLevel = computed(() => chartRows(board.value?.byLevel ?? []))
const byDept = computed(() =>
  chartRows((board.value?.byDept ?? []).map((row) => ({ label: row.deptName, value: row.total }))),
)
const recentClosed = computed(() => board.value?.recentClosed ?? [])

/** 把任意分组统计归一成「标签 + 数值 + 占比」，条宽直接绑 percent。 */
function chartRows(
  rows: Array<{ label?: string; value?: number }>,
): Array<{ label: string; value: number; percent: number }> {
  const normalized = rows.map((row) => ({
    label: String(row.label ?? ''),
    value: Number(row.value ?? 0),
  }))
  const max = Math.max(1, ...normalized.map((row) => row.value))
  return normalized.map((row) => ({ ...row, percent: Math.round((row.value / max) * 100) }))
}

function toneOf(card: { tone?: string | null }): string {
  return card.tone ? `is-${card.tone}` : ''
}

function callClass(call: AndonCall): string {
  const parts: string[] = []
  if (call.overdue) parts.push('is-overdue')
  if (call.escalated) parts.push('is-escalated')
  if (call.isLineStop) parts.push('is-linestop')
  return parts.join(' ')
}

function clockText(): string {
  return clock.value.toLocaleTimeString('zh-CN', { hour12: false })
}

function dateText(): string {
  return clock.value.toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    weekday: 'long',
  })
}

async function reload(): Promise<void> {
  loading.value = true
  try {
    board.value = await andonApi.board()
    lastUpdated.value = new Date()
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

async function toggleFullscreen(): Promise<void> {
  try {
    if (document.fullscreenElement) {
      await document.exitFullscreen()
      fullscreen.value = false
    } else {
      await document.documentElement.requestFullscreen()
      fullscreen.value = true
    }
  } catch {
    fullscreen.value = Boolean(document.fullscreenElement)
  }
}

onMounted(async () => {
  await reload()
  pollTimer = window.setInterval(reload, REFRESH_SECONDS * 1000)
  clockTimer = window.setInterval(() => {
    clock.value = new Date()
  }, 1000)
})

onBeforeUnmount(() => {
  if (pollTimer !== null) window.clearInterval(pollTimer)
  if (clockTimer !== null) window.clearInterval(clockTimer)
})
</script>

<template>
  <div class="scr-andon">
    <header class="scr-andon__head">
      <div class="scr-andon__brand">
        <span class="scr-andon__dot" />
        <span class="scr-andon__title">安灯异常看板</span>
        <span class="scr-andon__sub">未闭环 {{ board?.calls?.length ?? 0 }} 条</span>
      </div>
      <div class="scr-andon__meta">
        <span class="scr-andon__clock">{{ clockText() }}</span>
        <span class="scr-andon__date">{{ dateText() }}</span>
        <span class="scr-andon__updated">
          更新 {{ lastUpdated ? lastUpdated.toLocaleTimeString('zh-CN', { hour12: false }) : '—' }}
        </span>
        <button type="button" class="scr-andon__btn" :disabled="loading" @click="reload">
          {{ loading ? '刷新中…' : '刷新' }}
        </button>
        <button type="button" class="scr-andon__btn" @click="toggleFullscreen">
          {{ fullscreen ? '退出全屏' : '全屏' }}
        </button>
      </div>
    </header>

    <div v-if="error" class="scr-andon__alert">{{ error }}</div>

    <section class="scr-andon__cards">
      <div v-for="card in cards" :key="card.key" class="scr-andon__card" :class="toneOf(card)">
        <span class="scr-andon__card-value">{{ card.value }}</span>
        <span class="scr-andon__card-label">{{ card.label }}</span>
      </div>
    </section>

    <section class="scr-andon__body">
      <div class="scr-andon__panel scr-andon__panel--main">
        <div class="scr-andon__panel-head">
          <span>未闭环安灯</span>
          <span class="scr-andon__panel-hint">按超时 → 停线 → 级别排序</span>
        </div>
        <div class="scr-andon__calls">
          <div v-if="!calls.length" class="scr-andon__empty">当前没有未闭环安灯</div>
          <article v-for="call in calls" :key="call.id" class="scr-andon__call" :class="callClass(call)">
            <div class="scr-andon__call-head">
              <span class="scr-andon__call-no">{{ call.andonNo }}</span>
              <span class="scr-andon__call-level">{{ call.levelLabel ?? call.level }}</span>
              <span class="scr-andon__call-status">{{ call.statusLabel ?? call.status }}</span>
            </div>
            <div class="scr-andon__call-title">{{ call.title }}</div>
            <div class="scr-andon__call-meta">
              <span>{{ call.typeLabel ?? call.type }}</span>
              <span v-if="call.woNo">工单 {{ call.woNo }}</span>
              <span v-if="call.deptName">{{ call.deptName }}</span>
              <span>{{ formatDateTime(call.reportedAt) }}</span>
              <span v-if="call.handlerName">处理人 {{ call.handlerName }}</span>
              <span v-if="call.pendingMinutes">已挂起 {{ call.pendingMinutes }} 分</span>
            </div>
            <div v-if="call.overdue || call.isLineStop || call.escalated" class="scr-andon__call-flags">
              <span v-if="call.overdue" class="scr-andon__flag">超时</span>
              <span v-if="call.isLineStop" class="scr-andon__flag">停线</span>
              <span v-if="call.escalated" class="scr-andon__flag">已升级</span>
            </div>
          </article>
        </div>
      </div>

      <div class="scr-andon__side">
        <div class="scr-andon__panel">
          <div class="scr-andon__panel-head"><span>按类型</span></div>
          <div class="scr-andon__bars">
            <div v-for="row in byType" :key="row.label" class="scr-andon__bar">
              <span class="scr-andon__bar-label">{{ row.label }}</span>
              <span class="scr-andon__bar-track">
                <span class="scr-andon__bar-fill" :style="{ width: `${row.percent}%` }" />
              </span>
              <span class="scr-andon__bar-value">{{ row.value }}</span>
            </div>
          </div>
        </div>

        <div class="scr-andon__panel">
          <div class="scr-andon__panel-head"><span>按级别</span></div>
          <div class="scr-andon__bars">
            <div v-for="row in byLevel" :key="row.label" class="scr-andon__bar">
              <span class="scr-andon__bar-label">{{ row.label }}</span>
              <span class="scr-andon__bar-track">
                <span class="scr-andon__bar-fill" :style="{ width: `${row.percent}%` }" />
              </span>
              <span class="scr-andon__bar-value">{{ row.value }}</span>
            </div>
          </div>
        </div>

        <div class="scr-andon__panel">
          <div class="scr-andon__panel-head"><span>按部门</span></div>
          <div class="scr-andon__bars">
            <div v-if="!byDept.length" class="scr-andon__empty">暂无数据</div>
            <div v-for="row in byDept" :key="row.label" class="scr-andon__bar">
              <span class="scr-andon__bar-label">{{ row.label }}</span>
              <span class="scr-andon__bar-track">
                <span class="scr-andon__bar-fill" :style="{ width: `${row.percent}%` }" />
              </span>
              <span class="scr-andon__bar-value">{{ row.value }}</span>
            </div>
          </div>
        </div>

        <div class="scr-andon__panel">
          <div class="scr-andon__panel-head"><span>最近闭环</span></div>
          <div class="scr-andon__recent">
            <div v-if="!recentClosed.length" class="scr-andon__empty">暂无记录</div>
            <div v-for="call in recentClosed" :key="call.id" class="scr-andon__recent-row">
              <span class="scr-andon__recent-no">{{ call.andonNo }}</span>
              <span class="scr-andon__recent-title">{{ call.title }}</span>
              <span class="scr-andon__recent-time">{{ formatDateTime(call.closedAt) }}</span>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.scr-andon {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100vh;
  padding: 20px 24px 28px;
  background:
    radial-gradient(1200px 600px at 12% -10%, rgba(242, 104, 31, 0.16), transparent 60%),
    radial-gradient(900px 500px at 92% 0%, rgba(224, 161, 0, 0.12), transparent 55%),
    #120d08;
  color: #F3EDE8;
  font-feature-settings: 'tnum';
}

.scr-andon__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid rgba(242, 104, 31, 0.24);
}

.scr-andon__brand {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.scr-andon__dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #F2681F;
  box-shadow: 0 0 12px #F2681F;
}

.scr-andon__title {
  font-size: 26px;
  font-weight: 600;
  letter-spacing: 2px;
}

.scr-andon__sub {
  font-size: 14px;
  color: rgba(243, 237, 232, 0.6);
}

.scr-andon__meta {
  display: flex;
  align-items: center;
  gap: 14px;
  font-size: 14px;
  color: rgba(243, 237, 232, 0.68);
}

.scr-andon__clock {
  font-size: 22px;
  color: #F3EDE8;
  letter-spacing: 1px;
}

.scr-andon__btn {
  padding: 6px 14px;
  border: 1px solid rgba(242, 104, 31, 0.4);
  border-radius: 999px;
  background: transparent;
  color: #FBBF94;
  font-size: 13px;
  cursor: pointer;
}

.scr-andon__btn:disabled {
  opacity: 0.5;
  cursor: default;
}

.scr-andon__alert {
  padding: 10px 14px;
  border: 1px solid rgba(255, 67, 58, 0.5);
  border-radius: 8px;
  background: rgba(255, 67, 58, 0.12);
  color: #ffb3ae;
  font-size: 14px;
}

.scr-andon__cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}

.scr-andon__card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 16px 18px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.04);
}

.scr-andon__card.is-delay {
  border-color: rgba(255, 67, 58, 0.45);
  background: rgba(255, 67, 58, 0.1);
}

.scr-andon__card.is-warning {
  border-color: rgba(250, 140, 22, 0.45);
  background: rgba(250, 140, 22, 0.1);
}

.scr-andon__card.is-done {
  border-color: rgba(242, 104, 31, 0.45);
  background: rgba(242, 104, 31, 0.12);
}

.scr-andon__card-value {
  font-size: 34px;
  font-weight: 600;
  line-height: 1.1;
}

.scr-andon__card-label {
  font-size: 13px;
  color: rgba(243, 237, 232, 0.62);
}

.scr-andon__body {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 16px;
  flex: 1;
  min-height: 0;
}

.scr-andon__panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 14px 16px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.03);
}

.scr-andon__panel--main {
  min-height: 0;
}

.scr-andon__panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 10px;
  font-size: 16px;
  font-weight: 600;
  color: #FBE3D2;
}

.scr-andon__panel-hint {
  font-size: 12px;
  font-weight: 400;
  color: rgba(243, 237, 232, 0.45);
}

.scr-andon__empty {
  padding: 18px 4px;
  font-size: 13px;
  color: rgba(243, 237, 232, 0.45);
}

.scr-andon__calls {
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow-y: auto;
}

.scr-andon__call {
  padding: 12px 14px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-left: 4px solid rgba(242, 104, 31, 0.6);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.04);
}

.scr-andon__call.is-linestop {
  border-left-color: #ff433a;
  background: rgba(255, 67, 58, 0.1);
}

.scr-andon__call.is-overdue {
  border-left-color: #e0a100;
}

.scr-andon__call.is-escalated {
  box-shadow: inset 0 0 0 1px rgba(224, 161, 0, 0.4);
}

.scr-andon__call-head {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: rgba(230, 242, 244, 0.6);
}

.scr-andon__call-no {
  font-family: 'JetBrains Mono', 'SFMono-Regular', monospace;
  color: #FBBF94;
}

.scr-andon__call-level,
.scr-andon__call-status {
  padding: 1px 8px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
}

.scr-andon__call-title {
  margin: 6px 0 4px;
  font-size: 17px;
  font-weight: 600;
}

.scr-andon__call-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: rgba(243, 237, 232, 0.55);
}

.scr-andon__call-flags {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}

.scr-andon__flag {
  padding: 1px 8px;
  border-radius: 4px;
  background: rgba(255, 67, 58, 0.22);
  color: #ffb3ae;
  font-size: 11px;
}

.scr-andon__side {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 0;
  overflow-y: auto;
}

.scr-andon__bars {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.scr-andon__bar {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr) 36px;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: rgba(243, 237, 232, 0.62);
}

.scr-andon__bar-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.scr-andon__bar-track {
  height: 8px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
  overflow: hidden;
}

.scr-andon__bar-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #F2681F, #FBBF94);
}

.scr-andon__bar-value {
  text-align: right;
  color: #F3EDE8;
}

.scr-andon__recent {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

.scr-andon__recent-row {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr) 110px;
  gap: 8px;
  color: rgba(243, 237, 232, 0.6);
}

.scr-andon__recent-no {
  font-family: 'JetBrains Mono', 'SFMono-Regular', monospace;
  color: #FBBF94;
}

.scr-andon__recent-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 1200px) {
  .scr-andon__body {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
