<template>
  <div class="ask-hist">
    <div class="ask-hist__head">
      <span class="ask-hist__title">{{ t('历史会话') }}</span>
      <button type="button" class="ask-hist__new" @click="onNew">
        <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
          <path d="M8 3v10M3 8h10" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
        </svg>
        {{ t('新对话') }}
      </button>
      <button
        type="button"
        class="ask-hist__collapse"
        :class="{ 'is-collapsed': collapsed }"
        :aria-expanded="!collapsed"
        aria-controls="ask-hist-list"
        :aria-label="collapsed ? t('展开') : t('收起')"
        :title="collapsed ? t('展开') : t('收起')"
        @click="emit('toggle')"
      >
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
          <path d="M3 6l5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <div class="ask-hist__search">
      <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
        <circle cx="7" cy="7" r="4.2" fill="none" stroke="currentColor" stroke-width="1.4" />
        <path d="M10.2 10.2 14 14" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" />
      </svg>
      <input v-model="kw" type="search" :placeholder="t('搜索历史会话')" />
      <button v-if="kw" type="button" class="ask-hist__clear" :title="t('清空')" @click="kw = ''">✕</button>
    </div>

    <div id="ask-hist-list" class="ask-hist__list">
      <div
        v-for="s in shown"
        :key="s.threadId"
        class="ask-hist__row"
        :class="{ 'is-active': s.threadId === chat.threadId }"
      >
        <input
          v-if="editingId === s.threadId"
          ref="renameInput"
          v-model="draftTitle"
          class="ask-hist__rename"
          type="text"
          maxlength="60"
          @keydown.enter.prevent="commitRename"
          @keydown.esc.prevent="cancelRename"
          @blur="commitRename"
        />
        <template v-else>
          <button type="button" class="ask-hist__main" @click="open(s.threadId)">
            <span class="ask-hist__name">{{ brandText(s.title) || t('未命名会话') }}</span>
            <span class="ask-hist__meta">
              {{ fmtTime(s.updatedAt) }}
              <em v-if="s.turnCount">{{ t('{n} 轮', { n: s.turnCount }) }}</em>
            </span>
          </button>
          <span class="ask-hist__ops">
            <button type="button" :title="t('重命名')" @click.stop="startRename(s)">✎</button>
            <template v-if="confirmId === s.threadId">
              <button type="button" class="is-danger" :title="t('删除')" @click.stop="doRemove(s.threadId)">
                {{ t('确认') }}
              </button>
              <button type="button" @click.stop="confirmId = ''">{{ t('取消') }}</button>
            </template>
            <button v-else type="button" :title="t('删除')" @click.stop="confirmId = s.threadId">🗑</button>
          </span>
        </template>
      </div>

      <p v-if="!shown.length" class="ask-hist__empty">
        {{ kw ? t('没有匹配的会话') : t('暂无历史会话，提问后自动归档') }}
      </p>
    </div>
  </div>
</template>

<script setup>
/**
 * 侧栏历史会话（挂在问答页右侧 aside 里，顶层 /qa 与 /maintenance/qa 共用）。
 *
 * 交互全部内联：重命名是行内输入框，删除是行内二段确认——这里刻意不引
 * Element Plus 的 MessageBox，一是项目没接这个库，二是抽屉式侧栏里弹模态很割裂。
 */
import { computed, nextTick, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { brandText } from '@/chat/presentation';

import { chat, newThread, openThread, refreshSessions, remove, rename } from '@/store/chat';
import { useLocale } from '@/i18n';

const props = defineProps({
  collapsed: { type: Boolean, default: false },
  basePath: { type: String, default: '/maintenance/qa' },
});
const emit = defineEmits(['toggle', 'navigate']);

const { t } = useLocale();
const router = useRouter();

const kw = ref('');
const editingId = ref('');
const draftTitle = ref('');
const confirmId = ref('');
const renameInput = ref(null);

const shown = computed(() => {
  const q = kw.value.trim().toLowerCase();
  const rows = chat.sessions || [];
  if (!q) return rows;
  return rows.filter((s) => {
    const hay = `${s.title || ''} ${s.threadId || ''} ${s.lastStatus || ''}`.toLowerCase();
    return hay.includes(q);
  });
});

onMounted(() => {
  refreshSessions().catch(() => {});
});

async function open(threadId) {
  if (threadId === chat.threadId && chat.msgs.length && !chat.error) {
    emit('navigate');
    return;
  }
  await openThread(threadId);
  router.push(`${props.basePath}/${encodeURIComponent(threadId)}`);
  emit('navigate');
}

function onNew() {
  newThread();
  router.push(props.basePath);
  emit('navigate');
}

function startRename(s) {
  editingId.value = s.threadId;
  draftTitle.value = s.title || '';
  confirmId.value = '';
  nextTick(() => {
    const el = Array.isArray(renameInput.value) ? renameInput.value[0] : renameInput.value;
    if (el && el.focus) el.focus();
  });
}

function cancelRename() {
  editingId.value = '';
  draftTitle.value = '';
}

async function commitRename() {
  const tid = editingId.value;
  const text = draftTitle.value.trim();
  if (!tid) return;
  editingId.value = '';
  if (!text) return;
  await rename(tid, text);
}

async function doRemove(threadId) {
  confirmId.value = '';
  const ok = await remove(threadId);
  if (ok && threadId === chat.threadId) router.push(props.basePath);
}

/**
 * 今天 HH:mm / 昨天 HH:mm / N 天前 / YYYY-MM-DD
 * 后端时间形如 `2026-11-12 08:41:22`；带 `T`/`Z` 的 ISO 串也吃。
 */
function fmtTime(text) {
  if (!text) return '';
  const raw = String(text).trim();
  const d = new Date(raw.includes('T') ? raw : raw.replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return raw.slice(0, 10);
  const pad = (n) => String(n).padStart(2, '0');
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const today = new Date();
  const dayStart = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diffDays = Math.round((dayStart(today) - dayStart(d)) / 86400000);
  if (diffDays <= 0) return hm;
  if (diffDays === 1) return `${t('昨天')} ${hm}`;
  if (diffDays < 7) return t('{n} 天前', { n: diffDays });
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

defineExpose({ shown, kw });
</script>

<style scoped>
.ask-hist {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  padding: 4px 10px 10px;
  border-top: 0;
}
.ask-hist__head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 4px 8px;
}
.ask-hist__title {
  flex: 1;
  font-size: var(--fs-sm);
  font-weight: 700;
  color: var(--c-text-2);
  letter-spacing: 0.02em;
}
.ask-hist__new {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 26px;
  padding: 0 10px;
  border: 1px solid var(--c-primary);
  border-radius: 13px;
  background: var(--c-primary-050);
  color: var(--c-primary);
  font: inherit;
  font-size: var(--fs-sm);
  cursor: pointer;
}
.ask-hist__new:hover:not(:disabled) {
  background: var(--c-primary-light);
}
.ask-hist__new:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.ask-hist__collapse {
  width: 26px;
  height: 26px;
  padding: 0;
  border: 1px solid var(--c-line-strong);
  border-radius: 50%;
  background: var(--c-bg);
  color: var(--c-text-3);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.ask-hist__collapse:hover {
  border-color: var(--c-primary-light);
  background: var(--c-primary-050);
  color: var(--c-primary);
}
.ask-hist__collapse svg { transition: transform 0.18s ease; }
.ask-hist__collapse.is-collapsed svg { transform: rotate(180deg); }

.ask-hist__search {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-md);
  background: var(--c-bg);
  color: var(--c-text-3);
}
.ask-hist__search:focus-within {
  border-color: var(--c-primary);
}
.ask-hist__search input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  font: inherit;
  font-size: var(--fs-sm);
  color: var(--c-text-1);
}
.ask-hist__search input::-webkit-search-cancel-button {
  display: none;
}
.ask-hist__clear {
  border: 0;
  background: transparent;
  color: var(--c-text-3);
  font-size: var(--fs-xs);
  cursor: pointer;
}

.ask-hist__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  margin-top: 6px;
}
.ask-hist__row {
  display: flex;
  align-items: center;
  gap: 4px;
  border-radius: var(--r-md);
  padding: 0 2px;
}
.ask-hist__row:hover {
  background: var(--c-bg-fill);
}
.ask-hist__row.is-active {
  background: var(--c-primary-050);
  box-shadow: inset -2px 0 0 var(--c-primary);
}
.ask-hist__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 6px 8px;
  border: 0;
  background: transparent;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.ask-hist__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-sm);
  color: var(--c-text-1);
}
.ask-hist__row.is-active .ask-hist__name {
  color: var(--c-primary);
  font-weight: 700;
}
.ask-hist__meta {
  display: flex;
  gap: 6px;
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-hist__meta em {
  font-style: normal;
}
.ask-hist__ops {
  display: flex;
  gap: 2px;
  opacity: 0;
}
.ask-hist__row:hover .ask-hist__ops,
.ask-hist__row.is-active .ask-hist__ops {
  opacity: 1;
}
.ask-hist__ops button {
  min-width: 22px;
  height: 22px;
  padding: 0 4px;
  border: 0;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--c-text-3);
  font: inherit;
  font-size: var(--fs-xs);
  cursor: pointer;
}
.ask-hist__ops button:hover {
  background: var(--c-primary-light);
  color: var(--c-primary);
}
.ask-hist__ops button.is-danger {
  color: var(--c-danger);
}
.ask-hist__ops button.is-danger:hover {
  background: var(--c-danger-bg);
}
.ask-hist__rename {
  flex: 1;
  min-width: 0;
  height: 30px;
  margin: 2px;
  padding: 0 8px;
  border: 1px solid var(--c-primary);
  border-radius: var(--r-md);
  font: inherit;
  font-size: var(--fs-sm);
  color: var(--c-text-1);
  outline: none;
}
.ask-hist__empty {
  padding: 14px 8px;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
  text-align: center;
}
</style>
