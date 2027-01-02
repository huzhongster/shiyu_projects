<template>
  <div class="ask">
    <section class="ask__main">
      <header class="ask__bar">
        <button
          type="button"
          class="ask__hist-toggle"
          :class="{ 'is-on': !histCollapsed }"
          :aria-expanded="!histCollapsed"
          :title="histCollapsed ? t('展开') : t('收起')"
          @click="toggleHistory"
        >
          <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
            <path d="M2.5 4h11M2.5 8h11M2.5 12h7" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
          </svg>
          {{ t('历史会话') }}
        </button>
        <span class="ask__title">{{ currentTitle }}</span>
        <span v-if="chat.sending" class="ask__live">
          <i class="ask__dot" aria-hidden="true"></i>{{ t('生成中') }}
        </span>
        <button v-if="!atBottom" type="button" class="ask__jump" @click="scrollToBottom(true)">
          <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
            <path d="M8 3v10M4 9l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
          {{ t('回到最新') }}
        </button>
      </header>

      <div ref="listEl" class="ask__list" @scroll.passive="onScroll">
        <div class="ask__inner">
          <AskWelcome
            v-if="!chat.msgs.length && !chat.loading && !pageError"
            :variant="variant"
            @pick="onPick"
          />

          <template v-else>
            <div v-if="chat.loading" class="ask__loading" aria-hidden="true">
              <span class="ask-skeleton"></span>
              <span class="ask-skeleton is-short"></span>
            </div>

            <template v-for="m in chat.msgs" :key="m.id">
              <AskMessageUser v-if="m.role === 'user'" :msg="m" />
              <AskMessageAi v-else :msg="m" @retry="onRetry(m)" />
            </template>

            <AskErrorState
              v-if="pageError"
              :error="pageError"
              retryable
              @retry="reload"
            />

            <div v-if="stalled" class="ask__stalled">
              <i class="ask__dot" aria-hidden="true"></i>{{ t('连接保持中，模型还在推理…') }}
            </div>
          </template>
        </div>
      </div>

      <div class="ask__bottom">
        <div class="ask__composer">
          <AskComposer
            ref="composerEl"
            :disabled="chat.loading"
            :sending="chat.sending"
            :thread-id="chat.threadId"
            :preset="preset"
            @send="onSend"
            @stop="stop"
          />
          <p class="ask__disclaimer">
            {{ t('回答由模型基于真实数据字典生成，涉及口径与数值请点开「执行过程」核对来源。') }}
          </p>
        </div>
      </div>
    </section>

    <aside class="ask__side" v-show="!histCollapsed">
      <AskHistory :collapsed="false" :base-path="basePath" @toggle="toggleHistory" />
    </aside>
  </div>
</template>

<script setup>
/**
 * 智能问答页（对齐生产运营的问答交互）。
 *
 * 三条交互原则：
 * 1. **一面墙一条流**：提问、回答、执行过程在同一条时间线上，不做左右分栏，
 *    长表格/长分析读起来才连贯。
 * 2. **粘底**：流式输出时自动跟随；用户往上翻就停住并给「回到最新」，不抢滚动条。
 * 3. **不丢现场**：停止生成保留已产出内容；出错只加独立错误块，不清空正文；
 *    切会话前先 abort 旧流，避免旧 token 串到新会话（`openThread` 内部处理）。
 *
 * URL 是会话的唯一真相：顶层 `#/qa/<threadId>` 与设备维护下
 * `#/maintenance/qa/<threadId>` 都可直达、可刷新、可分享，页面内跳转留在当前入口。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import AskComposer from '@/components/ask/AskComposer.vue';
import AskErrorState from '@/components/ask/AskErrorState.vue';
import AskHistory from '@/components/ask/AskHistory.vue';
import AskMessageAi from '@/components/ask/AskMessageAi.vue';
import AskMessageUser from '@/components/ask/AskMessageUser.vue';
import AskWelcome from '@/components/ask/AskWelcome.vue';
import { useLocale } from '@/i18n';
import { chat, newThread, openThread, refreshSessions, send, stop } from '@/store/chat';
import { brandText } from '@/chat/presentation';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

/** 顶层 /qa 与设备维护 /maintenance/qa 共用同一页面，仅基路径与欢迎区卡片不同 */
const isGlobalQa = computed(() => route.path.split('/')[1] === 'qa');
const basePath = computed(() => (isGlobalQa.value ? '/qa' : '/maintenance/qa'));
const variant = computed(() => (isGlobalQa.value ? 'global' : 'equipment'));

const listEl = ref(null);
const composerEl = ref(null);
const atBottom = ref(true);
const preset = ref(null);

const HISTORY_COLLAPSED_KEY = 'jac.qa.historyCollapsed';

function readHistoryCollapsed() {
  try {
    const saved = localStorage.getItem(HISTORY_COLLAPSED_KEY);
    if (saved === '1') return true;
    if (saved === '0') return false;
  } catch {
    /* 隐私模式下忽略 */
  }
  return typeof window !== 'undefined' && window.innerWidth <= 960;
}
const histCollapsed = ref(readHistoryCollapsed());

function toggleHistory() {
  histCollapsed.value = !histCollapsed.value;
  try {
    localStorage.setItem(HISTORY_COLLAPSED_KEY, histCollapsed.value ? '1' : '0');
  } catch {
    /* 隐私模式下忽略 */
  }
}

/** 超过这个时间没收到任何帧，提示「连接保持中」而不是让用户以为卡死 */
const STALL_MS = 20000;
const nowTick = ref(Date.now());

let tickTimer = null;
let lastScroll = 0;

const currentTitle = computed(() => {
  const row = (chat.sessions || []).find((s) => s.threadId === chat.threadId);
  if (row && row.title) return brandText(row.title);
  const first = chat.msgs.find((m) => m.role === 'user');
  if (first && first.text) return brandText(String(first.text).slice(0, 40));
  const file = first && (first.files || [])[0];
  if (file && file.name) return String(file.name).slice(0, 40);
  return t('新对话');
});

const stalled = computed(() => chat.sending && nowTick.value - chat.lastFrameAt > STALL_MS);

/** 会话级错误在 store 里可能是字符串，统一成错误条要的 `{code,message,hint}` */
const pageError = computed(() => {
  const e = chat.error;
  if (!e) return null;
  if (typeof e === 'string') return { code: null, message: e, hint: '' };
  return { code: e.code || null, message: e.message || t('会话加载失败'), hint: e.hint || '' };
});

/* ── 滚动 ─────────────────────────────────────────────────── */

function onScroll() {
  const el = listEl.value;
  if (!el) return;
  atBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 64;
}

function scrollToBottom(force = false) {
  const el = listEl.value;
  if (!el) return;
  if (!force && !atBottom.value) return;
  const now = Date.now();
  // token 帧可能几十毫秒一个，节流到 ~12fps，避免每帧都触发一次布局
  if (!force && now - lastScroll < 80) return;
  lastScroll = now;
  el.scrollTop = el.scrollHeight;
  atBottom.value = true;
}

/** 任何影响内容高度的事件（新消息、新步骤、正文变长）都触发跟随 */
const heightSignal = computed(() => {
  const last = chat.msgs[chat.msgs.length - 1];
  const size = last
    ? String(last.answer || last.draft || '').length
      + (last.steps ? last.steps.length : 0) * 7
      + (last.charts ? last.charts.length : 0) * 24
    : 0;
  return `${chat.msgs.length}:${size}`;
});

watch(heightSignal, () => scrollToBottom(), { flush: 'post' });

/* ── 路由联动 ─────────────────────────────────────────────── */

/** 停在空白新会话上：URL 归位到当前问答入口，输入框重新聚焦 */
function blankSession() {
  stop();
  newThread();
  preset.value = null;
  atBottom.value = true;
  nextTick(() => composerEl.value && composerEl.value.focus && composerEl.value.focus());
}

async function loadRoute(id) {
  preset.value = null;
  await openThread(id);
  atBottom.value = true;
  scrollToBottom(true);
}

/**
 * URL 变化时的三种情形：
 * - `#/qa` 或 `#/maintenance/qa`（点菜单或侧栏「新对话」）→ 空白新会话；
 * - `#/<base>/<id>` 且与当前会话不同 → 拉历史（前进/后退、粘链接）；
 * - 同 id → 直接忽略：`onSend` / `loadRoute` 自己会 replace，不拦就是
 *   replace → watcher → 再 replace 的死循环。
 */
watch(
  () => route.params.threadId,
  (id) => {
    const tid = String(id || '');
    if (!tid) {
      if (!chat.msgs.length && !chat.sending) return; // 已经是空白会话，别再清一遍
      blankSession();
      return;
    }
    if (tid === chat.threadId) {
      // 同一会话：正文已有消息 / 正在加载或生成 / 已显式报错时不重复拉取；
      // 空消息且无错误说明尚未加载成功，重走一次加载。
      if (chat.msgs.length || chat.loading || chat.sending || chat.error) return;
      loadRoute(tid);
      return;
    }
    loadRoute(tid);
  },
);

function reload() {
  if (chat.threadId) loadRoute(chat.threadId);
}

/* ── 提问 ─────────────────────────────────────────────────── */

function onPick(prompt) {
  if (!prompt) return;
  // 连点同一张卡要能看到输入框回填：靠 id 变化触发 composer 的 watcher
  preset.value = { text: prompt, id: Date.now() };
}

async function onSend(text, payload) {
  const opts = payload || {};
  preset.value = null;
  await refreshSessions();
  atBottom.value = true;
  scrollToBottom(true);
  await send(text, { attachments: opts.attachments || [], files: opts.files || [] });
  if (chat.threadId) router.replace(`${basePath.value}/${encodeURIComponent(chat.threadId)}`);
}

/** 重新生成：找到这条答复前面那句提问，原样重发（附件 id 一并带上） */
function onRetry(msg) {
  const idx = chat.msgs.indexOf(msg);
  const prev = chat.msgs.slice(0, idx).reverse().find((m) => m.role === 'user');
  if (!prev) return;
  const files = (prev.files || []).filter(Boolean);
  const attachments = files.map((f) => f.id).filter(Boolean);
  send(prev.text, { attachments, files });
}

/**
 * 流式生成中按 Esc = 点「停止」：鼠标不在按钮上也能中断。
 * 跳过输入法组合态，避免中文选词按 Esc 时误停。
 */
function onKeydown(e) {
  if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented) return;
  if (!chat.sending) return;
  e.preventDefault();
  stop();
}

onMounted(async () => {
  window.addEventListener('keydown', onKeydown);
  tickTimer = setInterval(() => {
    nowTick.value = Date.now();
  }, 2000);

  const id = route.params.threadId;
  if (id) {
    chat.threadId = String(id);
    await loadRoute(String(id));
  } else if (!chat.msgs.length) {
    newThread();
  } else if (chat.threadId) {
    // 刷新后回到当前问答入口：会话还在内存里，把 URL 补回带 id 的形态
    router.replace(`${basePath.value}/${encodeURIComponent(chat.threadId)}`);
  }
  await refreshSessions();
  atBottom.value = true;
  scrollToBottom(true);
  if (composerEl.value && composerEl.value.focus) composerEl.value.focus();
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown);
  if (tickTimer) clearInterval(tickTimer);
  // 离开页面不打断生成：后端继续落库，回到会话还能看到完整答案。
});
</script>

<style scoped>
.ask {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: row;
  max-height: 100%;
  position: relative;
}
.ask__main {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.ask__side {
  flex: 0 0 clamp(220px, 22vw, 300px);
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border-left: 1px solid var(--c-line);
  background: var(--c-bg);
  overflow: hidden;
}
.ask__bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 20px;
  border-bottom: 1px solid var(--c-line);
}
.ask__hist-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--c-line-strong);
  border-radius: 13px;
  background: var(--c-bg);
  color: var(--c-text-2);
  font: inherit;
  font-size: var(--fs-xs);
  cursor: pointer;
  flex-shrink: 0;
}
.ask__hist-toggle:hover,
.ask__hist-toggle.is-on {
  border-color: var(--c-primary);
  background: var(--c-primary-050);
  color: var(--c-primary);
}
.ask__title {
  max-width: 60%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-sm);
  color: var(--c-text-1);
}
.ask__live {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--fs-xs);
  color: var(--c-primary);
}
.ask__dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
  animation: ask-blink 1.1s ease-in-out infinite;
}
@keyframes ask-blink {
  0%, 100% { opacity: 0.25; }
  50% { opacity: 1; }
}
.ask__jump {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid var(--c-line-strong);
  border-radius: 13px;
  background: var(--c-bg);
  color: var(--c-text-2);
  font: inherit;
  font-size: var(--fs-xs);
  cursor: pointer;
}
.ask__jump:hover {
  border-color: var(--c-primary);
  color: var(--c-primary);
}

.ask__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 6px 8px 0;
  scrollbar-width: thin;
}
.ask__list::-webkit-scrollbar {
  width: 8px;
}
.ask__list::-webkit-scrollbar-thumb {
  background: var(--c-line-strong);
  border-radius: 4px;
}
.ask__inner {
  /* 回答区加宽到 1180：长表格/多列分析不用频繁横向滚动 */
  display: flex;
  flex-direction: column;
  gap: 18px;
  max-width: 1180px;
  margin: 0 auto;
  padding: 8px 12px 4px;
}
.ask__loading {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 24px 0;
}
.ask-skeleton {
  display: block;
  height: 12px;
  width: 100%;
  border-radius: 6px;
  background: linear-gradient(90deg, #F3F3F3 25%, #F3F3F3 37%, #F3F3F3 63%);
  background-size: 400% 100%;
  animation: ask-shimmer 1.3s ease-in-out infinite;
}
.ask-skeleton.is-short {
  width: 62%;
}
@keyframes ask-shimmer {
  0% { background-position: 100% 50%; }
  100% { background-position: 0 50%; }
}
.ask__stalled {
  display: inline-flex;
  align-items: center;
  align-self: flex-start;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--r-md);
  background: var(--c-primary-050);
  color: var(--c-primary);
  font-size: var(--fs-xs);
}

.ask__bottom {
  flex: 0 0 auto;
  padding: 4px 8px 8px;
  /* 渐变遮罩：内容滚到输入框正上方时自然淡出，而不是被一条硬边切断 */
  background: linear-gradient(to top, var(--c-bg) 70%, rgba(255, 255, 255, 0));
}
.ask__composer {
  max-width: 1180px;
  margin: 0 auto;
  padding: 0 12px;
}
.ask__disclaimer {
  margin: 2px 0 0;
  text-align: center;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
@media (max-width: 960px) {
  .ask__side {
    position: absolute;
    top: 0;
    right: 0;
    bottom: 0;
    width: min(300px, 86vw);
    flex: 0 0 auto;
    z-index: 8;
    box-shadow: -8px 0 24px rgba(17, 17, 17, 0.12);
  }
}
@media (max-width: 720px) {
  .ask__disclaimer {
    display: none;
  }
}
</style>
