<template>
  <aside class="ask-hist">
    <div class="ask-hist__head">
      <span class="ask-hist__title">{{ t('对话历史') }}</span>
      <div class="ask-hist__actions">
        <button class="ask-hist__new" type="button" :title="t('新对话')" @click="$emit('new')">
          <el-icon><Plus /></el-icon>{{ t('新对话') }}
        </button>
        <button class="ask-hist__refresh" type="button" :title="t('刷新')" @click="$emit('refresh')">
          <el-icon :class="{ 'is-spin': loading }"><RefreshRight /></el-icon>
        </button>
      </div>
    </div>

    <div class="ask-hist__search">
      <el-icon class="ask-hist__search-ico"><Search /></el-icon>
      <input v-model="keyword" class="ask-hist__input" :placeholder="t('搜索会话')" />
      <button v-if="keyword" class="ask-hist__clear" type="button" @click="keyword = ''">×</button>
    </div>

    <div class="ask-hist__list">
      <div v-if="!filtered.length" class="ask-hist__empty">
        {{ keyword ? t('没有匹配的会话') : t('还没有历史会话') }}
      </div>

      <div
        v-for="s in filtered"
        :key="s.thread_id"
        class="ask-hist__item"
        :class="{ active: s.thread_id === activeId }"
        role="button"
        tabindex="0"
        @click="$emit('open', s.thread_id)"
        @keyup.enter="$emit('open', s.thread_id)"
      >
        <div class="ask-hist__title">{{ s.title || s.thread_id }}</div>
        <div class="ask-hist__meta">
          <span>{{ fmtTime(s.updated_at) }}</span>
          <span v-if="s.turns">{{ t('{n} 轮', { n: s.turns }) }}</span>
        </div>
        <div class="ask-hist__ops">
          <button type="button" :title="t('重命名')" @click.stop="rename(s)">
            <el-icon><Edit /></el-icon>
          </button>
          <button type="button" :title="t('删除')" @click.stop="remove(s)">
            <el-icon><Delete /></el-icon>
          </button>
        </div>
      </div>
    </div>
  </aside>
</template>

<script setup>
/**
 * 会话历史（挂在左侧栏菜单下方，不再占用对话区宽度）。
 *
 * 搜索是**前端过滤**（后端 `/conversations` 暂时没有 keyword 参数）。会话数量
 * 在内网实测是几十到几百条，一次拉 50 条再过滤足够；真到需要全库搜索时，
 * 再加后端的 `keyword` 参数，而不是把 `limit` 调到 500 假装能搜。
 */
import { computed, ref } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import { Delete, Edit, Plus, RefreshRight, Search } from '@/components/ui/icons';
import { useLocale } from '@/i18n';

const props = defineProps({
  sessions: { type: Array, default: () => [] },
  activeId: { type: String, default: '' },
  loading: { type: Boolean, default: false },
});

const emit = defineEmits(['new', 'open', 'refresh', 'rename', 'delete']);

const { t } = useLocale();
const keyword = ref('');

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  const list = props.sessions || [];
  if (!kw) return list;
  return list.filter((s) =>
    `${s.title || ''} ${s.preview || ''} ${s.thread_id || ''}`.toLowerCase().includes(kw),
  );
});

/** 时间显示成「今天 14:32 / 3 天前」这种能一眼判断新旧的样式 */
function fmtTime(value) {
  if (!value) return '';
  const d = new Date(String(value).replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return String(value);
  const now = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  const sameDay = d.toDateString() === now.toDateString();
  if (sameDay) return `${t('今天')} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const days = Math.floor((now - d) / 86400000);
  if (days === 1) return t('昨天');
  if (days > 1 && days < 30) return t('{n} 天前', { n: days });
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

async function rename(row) {
  try {
    const { value } = await ElMessageBox.prompt(t('给这个会话起个名字'), t('重命名会话'), {
      inputValue: row.title || '',
      inputPlaceholder: t('例如：电池包追溯口径'),
      confirmButtonText: t('保存'),
      cancelButtonText: t('取消'),
      inputValidator: (v) => (String(v || '').trim() ? true : t('名称不能为空')),
    });
    emit('rename', row.thread_id, String(value || '').trim());
  } catch {
    // 用户取消：什么都不做
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(
      t('删除后该会话的问答记录不再出现在列表里，附件需要单独清理。'),
      t('删除会话「{title}」？', { title: row.title || row.thread_id }),
      { confirmButtonText: t('删除'), cancelButtonText: t('取消'), type: 'warning' },
    );
  } catch {
    return;
  }
  emit('delete', row.thread_id);
  ElMessage.success(t('已删除'));
}
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask-hist {
  /* 左侧栏里的「对话历史」区：吃掉菜单下方的剩余高度，列表自己滚 */
  flex: 1 1 auto;
  width: 100%;
  /* 留一个下限，窗口很矮时也不会被压没，交给侧栏整体滚动 */
  min-height: 10rem;
  display: flex;
  flex-direction: column;
  margin-top: var(--spac-sm);
  padding-top: var(--spac-xs);
  border-top: 1px solid var(--border-color);
  overflow: hidden;

  &__head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 0 var(--spac-xs) var(--spac-2xs);
  }

  &__title {
    color: var(--text-grey);
    font-size: var(--text-xs);
    @include ellipsis;
  }

  &__actions {
    display: flex;
    align-items: center;
    gap: 4px;
    flex: 0 0 auto;
  }

  /* 「新对话」：侧栏里唯一常驻的新建入口，跟菜单上方的「添加」做同一件事 */
  &__new {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 2px;
    height: 22px;
    padding: 0 6px;
    border: 0;
    border-radius: var(--rounded-sm);
    background: transparent;
    color: var(--primary-color);
    font-family: var(--font-family);
    font-size: var(--text-xs);
    cursor: pointer;
    @include focus-ring;

    .el-icon { font-size: 12px; }
    &:hover { background: var(--primary-light); }
  }

  &__refresh {
    width: 22px;
    height: 22px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border: 0;
    border-radius: var(--rounded-sm);
    background: transparent;
    color: var(--text-secondary);
    cursor: pointer;
    @include focus-ring;

    &:hover { color: var(--primary-color); background: var(--primary-light); }
  }

  &__search {
    position: relative;
    display: flex;
    align-items: center;
    padding: 0 var(--spac-2xs) var(--spac-2xs);
  }

  &__search-ico {
    position: absolute;
    left: calc(var(--spac-2xs) + 8px);
    color: var(--text-secondary);
    font-size: 13px;
    pointer-events: none;
  }

  &__input {
    width: 100%;
    height: 28px;
    padding: 0 24px 0 26px;
    border: 1px solid var(--border-color);
    border-radius: var(--rounded-sm);
    background: var(--bg-white);
    color: var(--text-color);
    font-size: var(--text-xs);
    outline: none;

    &:focus { border-color: var(--primary-color); }
    &::placeholder { color: var(--text-grey); }
  }

  &__clear {
    position: absolute;
    right: calc(var(--spac-2xs) + 6px);
    border: 0;
    background: none;
    color: var(--text-grey);
    font-size: 14px;
    cursor: pointer;

    &:hover { color: var(--text-color); }
  }

  &__list {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 0 2px var(--spac-xs);
    @include scroll-thin;
  }

  &__empty {
    padding: 16px 8px;
    text-align: center;
    color: var(--text-grey);
    font-size: var(--text-xs);
  }

  &__item {
    position: relative;
    padding: 6px 8px;
    border-radius: var(--rounded-sm);
    cursor: pointer;
    transition: background 0.12s;

    &:hover { background: var(--primary-light); }
    &.active { background: var(--primary-light); }
    &.active .ask-hist__title { color: var(--primary-color); font-weight: 600; }

    &:hover .ask-hist__ops { opacity: 1; }
  }

  &__title {
    color: var(--text-color);
    font-size: var(--text-xs);
    line-height: 18px;
    @include ellipsis;
    padding-right: 36px;
  }

  &__meta {
    display: flex;
    gap: 8px;
    margin-top: 2px;
    color: var(--text-grey);
    font-size: var(--text-xs);
    line-height: 16px;
  }

  &__ops {
    position: absolute;
    top: 5px;
    right: 4px;
    display: flex;
    gap: 2px;
    opacity: 0;
    transition: opacity 0.12s;

    button {
      width: 20px;
      height: 20px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      border: 0;
      border-radius: var(--rounded-sm);
      background: transparent;
      color: var(--text-secondary);
      font-size: 12px;
      cursor: pointer;

      &:hover { background: var(--bg-white); color: var(--primary-color); }
      &:last-child:hover { color: var(--danger-color, #d93a2b); }
    }
  }
}

.is-spin { animation: hx-spin 1s linear infinite; }
</style>
