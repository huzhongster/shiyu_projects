<script setup lang="ts">
/**
 * 悬浮式 AI 问数窗口（右下角头像 + 面板）。
 *
 * 挂在 `AppShell` 里，全局只有一个实例，切页面不丢对话。
 * 数据链路：`POST /api/v1/ai/ask`（SSE）→ 逐字上屏；明细表跟着 `rows` 帧来。
 *
 * 首页（车间看板）是入口的「主场」：头像放大、常驻标题牌、首次进入再弹一个引导气泡，
 * 其余页面保持小巧，不挡图表和表格。
 *
 * 可用性由 `GET /api/v1/ai/status` 决定：
 * - 接口不可达（离线演示）→ 整个入口不渲染，避免出现一个点不开的气泡；
 * - 有权限但大模型没配 → 气泡置灰，点开给出配置指引（这是最常见的现场问题）。
 */

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { AI_ASSISTANT_NAME, AI_ASSISTANT_SHORT } from '@/app/brand'
import type { AiColumn } from '@/services/aiAskApi'
import AiAgentAvatar from './AiAgentAvatar.vue'
import { aiDockOpen, closeAiDock, openAiDock, toggleAiDock } from './aiDock'
import type { AiMessage } from './useAiAsk'
import { useAiAsk } from './useAiAsk'

const router = useRouter()
const route = useRoute()
const {
  messages,
  busy,
  status,
  suggestions,
  available,
  allowed,
  unavailableReason,
  loadStatus,
  loadSuggestions,
  ask,
  retry,
  abort,
  clear,
} = useAiAsk()

const open = aiDockOpen
const draft = ref('')
const scroller = ref<HTMLElement | null>(null)
const input = ref<HTMLTextAreaElement | null>(null)

/** `status` 为 null = 接口没响应（离线演示），此时不渲染任何入口。 */
const mounted = computed(() => status.value !== null)
const showDock = computed(() => mounted.value && allowed.value)
/** 已经站在大模型配置页时，别再把人往同一页「去配置」 */
const onConfigPage = computed(() => route.path === '/sys/SYS-12')

/** 首页 = 车间看板（导航里「主页」指向它）；在这个页上把入口做得更显眼 */
const HOME_ROUTE = 'RS-10'
const isHome = computed(() => route.name === HOME_ROUTE)
const fabSize = computed(() => (isHome.value ? 72 : 56))

/* ------------------------------------------------------- 首页引导气泡 */
const TEASER_KEY = 'cfg.ai.teaser.closed'
const teaser = ref(false)
let teaserTimer: number | undefined

function teaserClosed(): boolean {
  try {
    return sessionStorage.getItem(TEASER_KEY) === '1'
  } catch {
    // 隐私模式下 sessionStorage 会抡异常，当作没关过
    return false
  }
}

function dismissTeaser(): void {
  teaser.value = false
  try {
    sessionStorage.setItem(TEASER_KEY, '1')
  } catch {
    /* 存不了就算了，只是会重复弹 */
  }
}

function startFromTeaser(): void {
  dismissTeaser()
  openAiDock()
}

/** 只有「首页 + 大模型可用 + 本次会话没关过」才弹，不骚扰 */
function scheduleTeaser(): void {
  window.clearTimeout(teaserTimer)
  if (!isHome.value || !available.value || teaserClosed()) return
  teaserTimer = window.setTimeout(() => {
    teaser.value = true
  }, 1200)
}

const subtitle = computed(() => {
  const current = status.value
  if (!current) return '正在连接…'
  if (!current.available) return '大模型未配置'
  const model = current.model || current.provider || '默认模型'
  return `${current.tableCount} 张可用表 · ${model}`
})

const placeholder = computed(() => {
  if (!available.value) return '请先在「系统设置 → 大模型」完成配置'
  if (busy.value) return '正在回答，可以先想下一个问题…'
  return '例如：本月产量是多少？最近的良率怎么样？'
})

/* ------------------------------------------------------------------ 交互 */
/**
 * 每次展开都重新拉一次可用性：用户往往是大模型配置页刚点完「保存并启用」
 * 就过来试问，不刷新的话这里还停在「未配置」。
 */
async function refresh(): Promise<void> {
  await loadStatus()
  if (available.value) void loadSuggestions()
  scrollToEnd(true)
}

watch(open, (value) => {
  if (value) {
    teaser.value = false
    // 展开就等人打字：从引导气泡进来时不用再点一下输入框
    if (available.value) void nextTick(() => input.value?.focus())
    void refresh()
  }
})

/** 切到首页且大模型可用时，补一次引导 */
watch([isHome, available], () => {
  if (!isHome.value) teaser.value = false
  scheduleTeaser()
})

async function send(preset?: string): Promise<void> {
  const value = (preset ?? draft.value).trim()
  if (!value || busy.value || !available.value) return
  draft.value = ''
  scrollToEnd(true)
  await ask(value)
  scrollToEnd(true)
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  void send()
}

function stop(): void {
  abort()
}

function goConfig(): void {
  closeAiDock()
  void router.push('/sys/SYS-12')
}

function clearChat(): void {
  clear()
}

/* -------------------------------------------------------------- 滚动到底 */
function scrollToEnd(force = false): void {
  const element = scroller.value
  if (!element) return
  void nextTick(() => {
    const nearBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 96
    if (force || nearBottom) element.scrollTop = element.scrollHeight
  })
}

watch(
  () => {
    const tail = messages.value[messages.value.length - 1]
    return `${messages.value.length}:${tail?.text.length ?? 0}:${tail?.rows.length ?? 0}`
  },
  () => scrollToEnd(),
)

/* ---------------------------------------------------------------- 渲染辅助 */
const NUMERIC_TYPES = new Set(['number', 'money', 'percent', 'progress'])

function cellClass(column: AiColumn): string {
  return column.align === 'right' || NUMERIC_TYPES.has(column.type) ? 'is-num' : ''
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return '—'
    return Number.isInteger(value)
      ? value.toLocaleString('zh-CN')
      : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  return String(value)
}

function cellText(row: Record<string, unknown>, column: AiColumn): string {
  return formatCell(row[column.key])
}

const TOOL_LABELS: Record<string, string> = {
  report: '固定报表',
  sql: '自由查询',
}

function planLabel(item: AiMessage): string {
  const plan = item.plan
  if (!plan) return ''
  const tool = TOOL_LABELS[plan.tool] ?? plan.tool
  return plan.code ? `${tool} · ${plan.code}` : tool
}

function tableFoot(item: AiMessage): string {
  const shown = item.rows.length
  if (item.truncated) return `共 ${item.rowCount} 行，表格里先显示前 ${shown} 行`
  return `共 ${item.rowCount} 行`
}

function footLine(item: AiMessage): string {
  const parts: string[] = []
  if (item.rowCount > 0) parts.push(`${item.rowCount} 行`)
  if (item.elapsedMs > 0) parts.push(`${(item.elapsedMs / 1000).toFixed(1)} 秒`)
  if (item.model) parts.push(item.model)
  return parts.join(' · ')
}

onMounted(() => {
  void loadStatus().then(() => {
    if (available.value) void loadSuggestions()
    scheduleTeaser()
  })
})

onBeforeUnmount(() => {
  window.clearTimeout(teaserTimer)
})
</script>

<template>
  <div v-if="showDock" class="ai-dock" :class="{ 'ai-dock--home': isHome }">
    <Transition name="ai-panel">
      <section
        v-if="open"
        class="ai-panel"
        role="dialog"
        :aria-label="AI_ASSISTANT_NAME"
      >
        <header class="ai-panel__head">
          <AiAgentAvatar :size="30" :muted="!available" />
          <div class="ai-panel__titles">
            <strong>{{ AI_ASSISTANT_NAME }}</strong>
            <span class="ai-panel__sub">{{ subtitle }}</span>
          </div>
          <button
            class="ai-ghost-btn"
            type="button"
            :disabled="messages.length === 0"
            @click="clearChat"
          >
            清空
          </button>
          <button class="ai-ghost-btn" type="button" aria-label="收起窗口" @click="closeAiDock()">
            ✕
          </button>
        </header>

        <div ref="scroller" class="ai-panel__body">
          <div v-if="!available" class="ai-notice">
            <p class="ai-notice__title">智能问数还没配好</p>
            <p class="ai-notice__text">{{ unavailableReason }}</p>
            <p v-if="onConfigPage" class="ai-notice__text">
              就在这一页填好接口地址、模型名和 API Key，保存并打开「启用大模型能力」，回来问我就能答了。
            </p>
            <p v-else class="ai-notice__text">
              到「系统设置 → 大模型」填好接口地址、模型名和 API Key 并启用，这里就能直接问数了。
            </p>
            <button v-if="!onConfigPage" class="ai-primary-btn" type="button" @click="goConfig">
              去配置
            </button>
          </div>

          <template v-else>
            <div v-if="messages.length === 0" class="ai-welcome">
              <p class="ai-welcome__title">产量、良率、计件工资、库存，都可以直接问我</p>
              <ul class="ai-welcome__list">
                <li v-for="item in suggestions" :key="item">
                  <button class="ai-chip" type="button" @click="send(item)">{{ item }}</button>
                </li>
              </ul>
            </div>

            <article
              v-for="item in messages"
              :key="item.id"
              class="ai-msg"
              :class="`ai-msg--${item.role}`"
            >
              <p v-if="item.role === 'user'" class="ai-bubble ai-bubble--user">{{ item.question }}</p>

              <div v-else class="ai-bubble ai-bubble--ai">
                <div v-if="item.plan" class="ai-plan">
                  <span class="ai-plan__tag">数据来源</span>
                  <span class="ai-plan__code">{{ planLabel(item) }}</span>
                  <span v-if="item.plan.why" class="ai-plan__why">{{ item.plan.why }}</span>
                </div>

                <p v-if="item.text" class="ai-text">{{ item.text }}</p>
                <p v-else-if="item.state === 'waiting'" class="ai-text ai-text--muted">
                  <span class="ai-dots" aria-hidden="true"><i /><i /><i /></span>
                  正在理解你的问题…
                </p>

                <div v-if="item.columns.length" class="ai-table-wrap">
                  <table class="ai-table">
                    <thead>
                      <tr>
                        <th v-for="column in item.columns" :key="column.key" :class="cellClass(column)">
                          {{ column.label }}<span v-if="column.unit" class="ai-table__unit">（{{ column.unit }}）</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(row, rowIndex) in item.rows" :key="rowIndex">
                        <td v-for="column in item.columns" :key="column.key" :class="cellClass(column)">
                          {{ cellText(row, column) }}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                  <p class="ai-table__foot">{{ tableFoot(item) }}</p>
                </div>

                <div v-if="item.errorText" class="ai-error">
                  <p class="ai-error__text">{{ item.errorText }}</p>
                  <p v-if="item.hint" class="ai-error__hint">{{ item.hint }}</p>
                  <button class="ai-link-btn" type="button" @click="retry">再试一次</button>
                </div>
                <p v-else-if="item.state === 'unsupported'" class="ai-text ai-text--muted">
                  这个问题暂时答不了，可以换个问法，或直接打开「报表」菜单看明细。
                </p>
                <p v-else-if="item.state === 'empty'" class="ai-text ai-text--muted">
                  这个条件下一行数据都没有，要不要放宽一下时间范围？
                </p>

                <p v-if="item.state === 'done' && footLine(item)" class="ai-foot">{{ footLine(item) }}</p>
              </div>
            </article>
          </template>
        </div>

        <footer class="ai-panel__foot">
          <textarea
            ref="input"
            v-model="draft"
            class="ai-input"
            rows="2"
            :placeholder="placeholder"
            :disabled="busy || !available"
            @keydown="onKeydown"
          />
          <button v-if="busy" class="ai-send ai-send--stop" type="button" @click="stop">停止</button>
          <button
            v-else
            class="ai-send"
            type="button"
            :disabled="!draft.trim() || !available"
            @click="send()"
          >
            发送
          </button>
        </footer>
      </section>
    </Transition>

    <Transition name="ai-teaser">
      <div v-if="teaser && !open" class="ai-teaser" role="status">
        <button class="ai-teaser__close" type="button" aria-label="关闭提示" @click="dismissTeaser">
          ✕
        </button>
        <p class="ai-teaser__title">嗨，我是{{ AI_ASSISTANT_SHORT }}</p>
        <p class="ai-teaser__text">产量、良率、计件工资、库存，一句话就能查。</p>
        <button class="ai-primary-btn ai-teaser__cta" type="button" @click="startFromTeaser">
          现在问一句
        </button>
      </div>
    </Transition>

    <button
      class="ai-fab"
      :class="{ 'ai-fab--muted': !available, 'ai-fab--open': open }"
      type="button"
      data-testid="ai-fab"
      :aria-label="open ? `收起${AI_ASSISTANT_NAME}` : `打开${AI_ASSISTANT_NAME}`"
      :title="available ? AI_ASSISTANT_NAME : `${AI_ASSISTANT_NAME}不可用：${unavailableReason}`"
      @click="toggleAiDock"
    >
      <span v-if="available && !open" class="ai-fab__ring" aria-hidden="true" />
      <span class="ai-fab__float"><AiAgentAvatar :size="fabSize" :muted="!available" /></span>
      <span v-if="!available" class="ai-fab__badge" aria-hidden="true">!</span>
      <span v-if="isHome && !teaser && !open" class="ai-fab__pill" aria-hidden="true">
        <strong>{{ AI_ASSISTANT_NAME }}</strong>
        <em>{{ available ? '产量 · 良率 · 工资 · 库存' : '去系统设置配置大模型' }}</em>
      </span>
      <span v-else class="ai-fab__label" aria-hidden="true">
        {{ available ? '问问小助手' : '助手待配置' }}
      </span>
    </button>
  </div>
</template>

<style scoped>
.ai-dock {
  /* 头像尺寸只在这里定义：面板高度、标题牌位置都跟着它算，不会跑到头上去 */
  --ai-fab-size: 56px;
  position: fixed;
  right: var(--sp-6);
  bottom: var(--sp-6);
  z-index: var(--z-dropdown);
}

/* 首页：入口是主角，头像放大一号 */
.ai-dock--home {
  --ai-fab-size: 72px;
}

/* ------------------------------------------------------------------ 气泡 */
.ai-fab {
  position: relative;
  display: grid;
  place-items: center;
  width: var(--ai-fab-size);
  height: var(--ai-fab-size);
  padding: 0;
  border: none;
  border-radius: 50%;
  background: transparent;
  cursor: pointer;
  filter: drop-shadow(0 8px 20px rgba(242, 104, 31, 0.34));
  transition: transform 0.16s ease, filter 0.16s ease;
}

.ai-fab:hover,
.ai-fab:focus-visible {
  transform: translateY(-2px);
  filter: drop-shadow(0 12px 26px rgba(242, 104, 31, 0.42));
  outline: none;
}

.ai-fab--muted {
  filter: drop-shadow(0 6px 16px rgba(0, 0, 0, 0.14));
}

/* 缓慢上下浮动，像个在线的人，不是块图标 */
.ai-fab__float {
  display: block;
  line-height: 0;
  animation: ai-fab-float 5.4s ease-in-out infinite;
}

.ai-fab:hover .ai-fab__float,
.ai-fab:focus-visible .ai-fab__float {
  animation-play-state: paused;
}

@keyframes ai-fab-float {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-4px);
  }
}

/* 呼叫涟漪：有且只有「可用且未展开」时呼吸一下，避免一直闪 */
.ai-fab__ring {
  position: absolute;
  inset: 0;
  border-radius: 50%;
  border: 2px solid rgba(242, 104, 31, 0.5);
  animation: ai-fab-ring 2.8s ease-out infinite;
  pointer-events: none;
}

@keyframes ai-fab-ring {
  0% {
    transform: scale(1);
    opacity: 0.7;
  }
  70%,
  100% {
    transform: scale(1.45);
    opacity: 0;
  }
}

.ai-fab__badge {
  position: absolute;
  right: -2px;
  bottom: -2px;
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 2px solid var(--surface);
  background: #f5a524;
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  line-height: 1;
}

.ai-fab__label {
  position: absolute;
  right: calc(var(--ai-fab-size) + 12px);
  top: 50%;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--text-1);
  font-size: var(--fs-12);
  font-weight: 600;
  white-space: nowrap;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.1);
  opacity: 0;
  pointer-events: none;
  transform: translateY(-50%) translateX(6px);
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.ai-fab:hover .ai-fab__label,
.ai-fab:focus-visible .ai-fab__label {
  opacity: 1;
  transform: translateY(-50%) translateX(0);
}

@media (max-width: 560px) {
  .ai-fab__label {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .ai-fab__float,
  .ai-fab__ring {
    animation: none;
  }
}

/* --------------------------------------------------- 首页常驻标题牌 */
.ai-fab__pill {
  position: absolute;
  right: calc(var(--ai-fab-size) + 2px);
  top: 50%;
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 8px 16px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  box-shadow: 0 10px 26px rgba(0, 0, 0, 0.14);
  white-space: nowrap;
  text-align: right;
  /* 牌子和头像是一个整体：点牌子等于点头像，交给父按钮的 click 处理 */
  pointer-events: auto;
  cursor: pointer;
  transform: translateY(-50%);
}

.ai-fab__pill strong {
  color: var(--text-1);
  font-size: var(--fs-13);
  font-weight: 700;
  line-height: 1.3;
}

.ai-fab__pill em {
  color: var(--text-3);
  font-size: var(--fs-12);
  font-style: normal;
  line-height: 1.3;
}

/* --------------------------------------------------- 首页引导气泡 */
.ai-teaser {
  position: absolute;
  right: 0;
  bottom: calc(var(--ai-fab-size) + 14px);
  width: 236px;
  padding: var(--sp-3) var(--sp-4) var(--sp-4);
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.16);
}

/* 小尖角，指着头像 */
.ai-teaser::after {
  content: '';
  position: absolute;
  right: 26px;
  bottom: -7px;
  width: 12px;
  height: 12px;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  background: var(--surface);
  transform: rotate(45deg);
}

.ai-teaser__close {
  position: absolute;
  top: 6px;
  right: 8px;
  padding: 2px 4px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--text-3);
  font-size: var(--fs-12);
  line-height: 1;
  cursor: pointer;
}

.ai-teaser__close:hover {
  background: var(--fill-2);
  color: var(--text-1);
}

.ai-teaser__title {
  margin: 0 0 4px;
  color: var(--text-1);
  font-size: var(--fs-13);
  font-weight: 700;
}

.ai-teaser__text {
  margin: 0 0 var(--sp-3);
  color: var(--text-2);
  font-size: var(--fs-12);
  line-height: 1.6;
}

.ai-teaser__cta {
  width: 100%;
  justify-content: center;
}

.ai-teaser-enter-active,
.ai-teaser-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}

.ai-teaser-enter-from,
.ai-teaser-leave-to {
  opacity: 0;
  transform: translateY(8px);
}

@media (max-width: 560px) {
  .ai-fab__pill {
    display: none;
  }

  .ai-teaser {
    width: 200px;
  }
}

/* ------------------------------------------------------------------ 面板 */
.ai-panel {
  position: absolute;
  right: 0;
  bottom: calc(var(--ai-fab-size) + 16px);
  display: flex;
  flex-direction: column;
  width: 400px;
  height: 600px;
  max-height: calc(100vh - 160px);
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: 16px;
  box-shadow: 0 20px 48px rgba(0, 0, 0, 0.16);
  overflow: hidden;
}

.ai-panel__head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-3) var(--sp-4);
  border-bottom: 1px solid var(--line);
  background: linear-gradient(180deg, var(--brand-50), var(--surface));
}

.ai-panel__titles {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
}

.ai-panel__titles strong {
  font-size: 14px;
  color: var(--text-1);
  /* 助手名较长（品牌全称），窄屏时省略而不是撑破头部 */
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ai-panel__sub {
  font-size: 11px;
  color: var(--text-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ai-ghost-btn {
  border: none;
  background: transparent;
  color: var(--text-3);
  font-size: 12px;
  padding: 2px 6px;
  border-radius: 6px;
  cursor: pointer;
}

.ai-ghost-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.ai-ghost-btn:not(:disabled):hover {
  background: var(--fill-2);
  color: var(--text-1);
}

/* ------------------------------------------------------------------ 消息区 */
.ai-panel__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--sp-4);
  background: var(--canvas);
}

.ai-welcome__title {
  margin: 0 0 var(--sp-3);
  font-size: 13px;
  color: var(--text-2);
}

.ai-welcome__list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.ai-chip {
  width: 100%;
  text-align: left;
  padding: 8px 12px;
  font-size: 12px;
  color: var(--text-1);
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.14s ease, color 0.14s ease;
}

.ai-chip:hover {
  border-color: var(--brand-500);
  color: var(--brand-ink);
}

.ai-msg {
  display: flex;
  margin-bottom: var(--sp-3);
}

.ai-msg--user {
  justify-content: flex-end;
}

.ai-msg--assistant {
  justify-content: flex-start;
}

.ai-bubble {
  max-width: 100%;
  font-size: 13px;
  line-height: 1.6;
  border-radius: 12px;
  word-break: break-word;
}

.ai-bubble--user {
  margin: 0;
  padding: 8px 12px;
  background: var(--brand-500);
  color: var(--text-on-brand);
  max-width: 82%;
}

.ai-bubble--ai {
  padding: 10px 12px;
  background: var(--surface);
  border: 1px solid var(--line);
  color: var(--text-1);
  width: 100%;
}

.ai-text {
  margin: 0;
  white-space: pre-wrap;
}

.ai-text--muted {
  color: var(--text-3);
  display: flex;
  align-items: center;
  gap: 6px;
}

.ai-dots {
  display: inline-flex;
  gap: 3px;
}

.ai-dots i {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--brand-500);
  animation: ai-blink 1.1s infinite ease-in-out;
}

.ai-dots i:nth-child(2) {
  animation-delay: 0.15s;
}

.ai-dots i:nth-child(3) {
  animation-delay: 0.3s;
}

@keyframes ai-blink {
  0%, 80%, 100% { opacity: 0.25; }
  40% { opacity: 1; }
}

/* --------------------------------------------------------------- 计划来源 */
.ai-plan {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  padding-bottom: 8px;
  border-bottom: 1px dashed var(--line);
}

.ai-plan__tag {
  padding: 0 6px;
  font-size: 11px;
  color: var(--brand-ink);
  background: var(--brand-50);
  border-radius: 4px;
}

.ai-plan__code {
  font-size: 11px;
  color: var(--text-2);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.ai-plan__why {
  flex-basis: 100%;
  font-size: 11px;
  color: var(--text-3);
}

/* ------------------------------------------------------------------ 表格 */
.ai-table-wrap {
  margin-top: 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  overflow: hidden;
}

.ai-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  display: block;
  max-height: 220px;
  overflow: auto;
}

.ai-table thead th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--fill-2);
  color: var(--text-2);
  font-weight: 500;
  text-align: left;
  white-space: nowrap;
  padding: 6px 8px;
  border-bottom: 1px solid var(--line-strong);
}

.ai-table tbody td {
  padding: 5px 8px;
  color: var(--text-1);
  border-bottom: 1px solid var(--line);
  white-space: nowrap;
}

.ai-table tbody tr:last-child td {
  border-bottom: none;
}

.ai-table .is-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.ai-table__unit {
  color: var(--text-3);
  font-weight: 400;
}

.ai-table__foot {
  margin: 0;
  padding: 5px 8px;
  font-size: 11px;
  color: var(--text-3);
  background: var(--fill-2);
  border-top: 1px solid var(--line);
}

/* ------------------------------------------------------------------ 提示 */
.ai-error {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 12px;
}

.ai-error__text {
  margin: 0;
}

.ai-error__hint {
  margin: 4px 0 0;
  color: var(--text-2);
  font-size: 11px;
}

.ai-link-btn {
  margin-top: 6px;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--brand-ink);
  font-size: 12px;
  cursor: pointer;
  text-decoration: underline;
}

.ai-foot {
  margin: 8px 0 0;
  font-size: 11px;
  color: var(--text-3);
}

.ai-notice {
  padding: var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 12px;
}

.ai-notice__title {
  margin: 0 0 var(--sp-2);
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
}

.ai-notice__text {
  margin: 0 0 6px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-2);
}

.ai-primary-btn {
  margin-top: var(--sp-2);
  padding: 6px 14px;
  border: none;
  border-radius: 8px;
  background: var(--brand-500);
  color: var(--text-on-brand);
  font-size: 12px;
  cursor: pointer;
}

.ai-primary-btn:hover {
  background: var(--brand-600);
}

/* ------------------------------------------------------------------ 输入区 */
.ai-panel__foot {
  display: flex;
  align-items: flex-end;
  gap: var(--sp-2);
  padding: var(--sp-3);
  border-top: 1px solid var(--line);
  background: var(--surface);
}

.ai-input {
  flex: 1;
  min-height: 44px;
  max-height: 96px;
  padding: 8px 10px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--text-1);
  background: var(--canvas);
  border: 1px solid var(--border-control);
  border-radius: 8px;
  resize: none;
  outline: none;
  font-family: inherit;
}

.ai-input:focus {
  border-color: var(--brand-500);
  background: var(--surface);
}

.ai-input:disabled {
  background: var(--fill-2);
  cursor: not-allowed;
}

.ai-send {
  height: 36px;
  padding: 0 16px;
  border: none;
  border-radius: 8px;
  background: var(--brand-500);
  color: var(--text-on-brand);
  font-size: 13px;
  cursor: pointer;
}

.ai-send:disabled {
  background: var(--fill-2);
  color: var(--text-3);
  cursor: not-allowed;
}

.ai-send:not(:disabled):hover {
  background: var(--brand-600);
}

.ai-send--stop {
  background: var(--danger);
}

.ai-send--stop:hover {
  background: var(--danger-hover);
}

/* ---------------------------------------------------------------- 过渡动画 */
.ai-panel-enter-active,
.ai-panel-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}

.ai-panel-enter-from,
.ai-panel-leave-to {
  opacity: 0;
  transform: translateY(12px) scale(0.98);
}

@media (max-width: 560px) {
  .ai-dock {
    right: var(--sp-4);
    bottom: var(--sp-4);
  }

  .ai-panel {
    position: fixed;
    right: var(--sp-3);
    left: var(--sp-3);
    bottom: 84px;
    width: auto;
    height: min(72vh, 560px);
  }
}
</style>
