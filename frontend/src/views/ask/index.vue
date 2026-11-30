<template>
  <div class="ask">
    <section class="ask__main">
      <header class="ask__bar">
        <span class="ask__title">{{ currentTitle }}</span>
        <span v-if="chat.sending" class="ask__live">
          <span class="hx-dot is-ok"></span>{{ t('生成中') }}
        </span>
        <button v-if="!atBottom" class="ask__jump" type="button" @click="scrollToBottom(true)">
          <el-icon><ArrowDown /></el-icon>{{ t('回到最新') }}
        </button>
      </header>

      <div ref="listEl" class="ask__list" @scroll.passive="onScroll">
        <div class="ask__inner">
          <AskWelcome v-if="!chat.msgs.length && !chat.loading" @pick="onPick" />

          <template v-else>
            <div v-if="chat.loading" class="ask__loading">
              <span class="hx-skeleton"></span>
              <span class="hx-skeleton"></span>
            </div>

            <template v-for="m in chat.msgs" :key="m.id">
              <AskMessageUser
                v-if="m.role === 'user'"
                :text="m.text"
                :files="m.files || []"
                @open-file="openAttachment"
              />
              <AskMessageAi v-else :msg="m" @retry="onRetry(m)" />
            </template>

            <HxErrorState
              v-if="chat.error"
              :error="chat.error"
              :title="t('会话加载失败')"
              retryable
              @retry="openThread(chat.threadId)"
            />

            <div v-if="stalled" class="ask__stalled">
              <el-icon><Loading /></el-icon>{{ t('连接保持中，模型还在推理…') }}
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
  </div>
</template>

<script setup>
/**
 * 智能问答页。
 *
 * 三条交互原则（与长城项目的问答页一致）：
 * 1. **一面墙一条流**。提问、回答、执行过程都在同一条可滚动时间线上，不做
 *    左右分栏对话，长答案读起来才连贯。
 * 2. **粘底**。流式输出时自动跟随到底部；用户一旦往上翻就停住，并给一个
 *    「回到最新」，不抢滚动条。
 * 3. **不丢现场**。停止生成保留已产出的内容；出错只加独立错误块，不清空答案；
 *    切会话前先 abort 旧流，避免旧 token 串到新会话。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ArrowDown, Loading } from '@/components/ui/icons';
import { API_BASE } from '@/api/http';
import { attachmentUrl } from '@/api/portal';
import { attachmentRef, normalizeAttachment } from '@/utils/attachment';
import { useLocale } from '@/i18n';
import { bus } from '@/utils/bus';
import { chat, newThread, openThread as loadThread, refreshSessions, send, stop } from '@/store/chat';
import AskComposer from './components/AskComposer.vue';
import AskMessageAi from './components/AskMessageAi.vue';
import AskMessageUser from './components/AskMessageUser.vue';
import AskWelcome from './components/AskWelcome.vue';
import HxErrorState from '@/components/ui/HxErrorState.vue';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const listEl = ref(null);
const composerEl = ref(null);
const atBottom = ref(true);
const preset = ref('');
/** 超过这个时间没有收到任何帧，提示「连接保持中」而不是让用户以为卡死 */
const STALL_MS = 20000;
const nowTick = ref(Date.now());

const currentTitle = computed(() => {
  const row = chat.sessions.find((s) => s.thread_id === chat.threadId);
  if (row?.title) return row.title;
  const first = chat.msgs.find((m) => m.role === 'user');
  if (first?.text) return String(first.text).slice(0, 40);
  const file = (first?.files || []).map(normalizeAttachment).find(Boolean);
  return file?.name ? String(file.name).slice(0, 40) : t('新对话');
});

const stalled = computed(
  () => chat.sending && nowTick.value - chat.lastFrameAt > STALL_MS,
);

let tickTimer = null;
let lastScroll = 0;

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
  const size = last ? (last.answer || last.draft || '').length + (last.steps?.length || 0) * 7 : 0;
  return `${chat.msgs.length}:${size}`;
});

watch(heightSignal, () => scrollToBottom(), { flush: 'post' });

/* ── 路由联动 ─────────────────────────────────────────────── */

async function startNew(force = false) {
  // 「添加」/「新对话」按钮既会让路由跳到 /ask/index（触发 watcher），也会发一个
  // new-ask 事件（触发本函数）—— 同一件事会被叫两遍。已经停在一个空会话上时
  // 就不再新造 id：白换一个服务端查不到的号，还会多打一次 404。
  // 用户**主动**点按钮时带 `force`：哪怕当前就是空会话，也要换一个新 id，
  // 让点击有可见反馈（URL / 输入框重新挂载），否则按钮看起来没反应。
  if (!force && !chat.msgs.length && !chat.sending && chat.threadId) {
    preset.value = '';
    if (route.params.threadId !== chat.threadId) router.replace(`/ask/${chat.threadId}`);
    composerEl.value?.focus();
    return;
  }
  const id = newThread();
  preset.value = '';
  await refreshSessions();
  router.replace(`/ask/${id}`);
  composerEl.value?.focus();
}

function openThread(id) {
  if (!id) return;
  if (id === chat.threadId && chat.msgs.length) return;
  openThreadImpl(id);
}

/**
 * URL 是会话的唯一真相：`#/ask/<id>` 能直达、能分享、刷新不丢。
 *
 * 下面两种变化以前是漏的，造成「点了添加，会话还在」「浏览器后退，页面不动」：
 * - `/ask/<id>` → `/ask/index`（点倒栏「添加」、点菜单「智能问答」）：组件被复用，
 *   `onMounted` 不会重跑 → 需主动开新会话。
 * - `/ask/<a>` ↔ `/ask/<b>`（前进/后退、粘链接）：必须重新拉历史。
 * 同 id 变化必须忽略：`startNew` / `openThreadImpl` 自己会 `router.replace`，
 * 不拦就是一个 replace → watcher → 再 replace 的回路。
 */
function syncFromRoute(id) {
  if (!id) {
    startNew();
    return;
  }
  if (id === chat.threadId) return;
  openThreadImpl(id);
}

async function openThreadImpl(id) {
  preset.value = '';
  router.replace(`/ask/${id}`);
  await loadThread(id);
  atBottom.value = true;
  scrollToBottom(true);
}

// 只跟 `threadId` 一个参数，不跟整个 route：query/hash 变化不该触发重拉历史。
watch(() => route.params.threadId, (id) => syncFromRoute(id));

function onPick(prompt) {
  if (!prompt) return;
  // 连点同一张卡：值的引用没变，composer 的 watcher 不会触发，输入框不会回填。
  // 先清空再下一轮赋回，才能保证「点一张卡 = 一定看得到这句话」。
  if (preset.value === prompt) {
    preset.value = '';
    nextTick(() => { preset.value = prompt; });
    return;
  }
  preset.value = prompt;
}

/* ── 提问 ─────────────────────────────────────────────────── */

async function onSend(text, { attachments, files } = {}) {
  preset.value = '';
  await refreshSessions();
  atBottom.value = true;
  scrollToBottom(true);
  await send(text, { attachments, files });
  if (chat.threadId) router.replace(`/ask/${chat.threadId}`);
}

function onRetry(msg) {
  // 找到这条答复前面的那句提问，原样重发
  const idx = chat.msgs.indexOf(msg);
  const prev = chat.msgs.slice(0, idx).reverse().find((m) => m.role === 'user');
  if (!prev) return;
  const files = (prev.files || []).map(normalizeAttachment).filter(Boolean);
  send(prev.text, { attachments: files.map(attachmentRef).filter(Boolean), files });
}

/** 历史会话里点附件：走直链下载/预览，失败不弹错误框（附件可能已被清理） */
function openAttachment(file) {
  const item = normalizeAttachment(file);
  if (!item) return;
  const preview = String(item.previewUrl || '');
  const url = preview
    ? (/^https?:\/\//i.test(preview) ? preview : `${API_BASE}${preview}`)
    : attachmentUrl(chat.threadId, item.stored_name || item.name);
  if (!url) return;
  window.open(url, '_blank', 'noopener');
}

/** 「添加」/「新对话」按钮的事件回调（要能 off，必须是稳定引用） */
function onNewAsk(payload) {
  startNew(payload === true || payload?.force === true);
}

onMounted(async () => {
  tickTimer = setInterval(() => { nowTick.value = Date.now(); }, 2000);
  // 倒栏「添加」/「新对话」按钮只发一个事件，不会重新挂载本页
  bus.on('new-ask', onNewAsk);

  const id = route.params.threadId;
  if (id) {
    chat.threadId = id;
    await loadThread(id);
  } else if (!chat.msgs.length) {
    newThread();
    router.replace(`/ask/${chat.threadId}`);
  } else {
    router.replace(`/ask/${chat.threadId}`);
  }
  await refreshSessions();
  atBottom.value = true;
  scrollToBottom(true);
  composerEl.value?.focus();
});

onBeforeUnmount(() => {
  if (tickTimer) clearInterval(tickTimer);
  bus.off('new-ask', onNewAsk);
  // 离开页面不打断生成：后端会继续落库，回到会话里还能看到完整答案。
  // 需要真正中断请点「停止」（那里会 abort）。
});
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask {
  display: flex;
  flex-direction: column;
  height: 100%;
  /* 父级 `.content-body` 已经限定了高度，这里只要不越界：完整高度单元里
     `.ask__main` 才能把「列表 flex:1 + 输入区 flex:0 0 auto」算对。 */
  max-height: 100%;
  min-height: 0;
}

.ask__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.ask__bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 2px 8px 8px;
  border-bottom: 1px solid var(--c-line);
}

.ask__title {
  color: var(--c-text-1);
  font-size: var(--fs-sm);
  @include ellipsis;
  max-width: 60%;
}

.ask__live {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--c-primary);
  font-size: var(--fs-xs);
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
  font-size: var(--fs-xs);
  cursor: pointer;
  @include focus-ring;

  &:hover { border-color: var(--c-primary); color: var(--c-primary); }
}

.ask__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 6px 8px 0;
  @include scroll-thin(8px);
}

.ask__inner {
  /* 回答区加宽：960 → 1180，长表格/多列分析不用频繁横向滚动 */
  max-width: 1180px;
  margin: 0 auto;
  padding: 0 12px;
}

.ask__loading { display: grid; gap: 10px; padding: 24px 0; }

.ask__stalled {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 4px 0 16px;
  padding: 4px 10px;
  border-radius: var(--r-md);
  background: var(--c-primary-050);
  color: var(--c-primary);
  font-size: var(--fs-xs);
}

.ask__bottom {
  flex: 0 0 auto;
  /* 输入区整体下压：把高度还给上面的回答列表 */
  padding: 4px 8px 8px;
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
  color: var(--c-text-3);
  font-size: var(--fs-xs);

  @include down($bp-sm) { display: none; }
}
</style>
