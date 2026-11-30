<template>
  <div class="ask-user">
    <div class="ask-user__bubble">
      <div v-if="items.length" class="ask-user__files">
        <button
          v-for="f in items"
          :key="f.ref || f.name"
          class="ask-user__file"
          :class="{ 'is-image': f.kind === 'image', 'is-parse-failed': f.parseStatus === 'failed' }"
          type="button"
          :title="f.error || f.summaryLine || t('点开原文件')"
          @click="$emit('open-file', f)"
        >
          <img
            v-if="f.kind === 'image' && f.previewUrl"
            class="ask-user__thumb"
            :src="fileUrl(f.previewUrl)"
            :alt="f.name"
          />
          <el-icon v-else><Document /></el-icon>
          <span class="ask-user__fname">{{ f.name }}</span>
          <span v-if="f.parseStatus === 'failed'" class="ask-user__badge">{{ t('未解析') }}</span>
        </button>
      </div>
      <p v-if="text" class="ask-user__text">{{ text }}</p>
    </div>
  </div>
</template>

<script setup>
/**
 * 用户提问气泡：右对齐、浅灰底，附件在气泡内以文件名 chip 呈现。
 *
 * 附件只做展示（不在这里下载/预览），点击交给父组件处理 —— 气泡组件保持纯展示，
 * 历史会话回放时也走同一条路径。`files` 同时兼容旧会话的字符串数组与新的
 * 附件 DTO 对象数组，避免旧记录渲染成 `[object Object]`。
 */
import { computed } from 'vue';
import { API_BASE } from '@/api/http';
import { Document } from '@/components/ui/icons';
import { normalizeAttachment } from '@/utils/attachment';
import { useLocale } from '@/i18n';

const props = defineProps({
  text: { type: String, default: '' },
  /** 附件：旧版 stored_name 字符串，或新 DTO 对象 */
  files: { type: Array, default: () => [] },
});

defineEmits(['open-file']);

const { t } = useLocale();

const items = computed(() =>
  (props.files || []).map(normalizeAttachment).filter(Boolean),
);

/** 后端返回的是同源相对路径；VITE_API_BASE 指向别的 host 时要补上前缀 */
function fileUrl(url) {
  const value = String(url || '');
  if (!value || /^https?:\/\//i.test(value)) return value;
  return `${API_BASE}${value}`;
}
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask-user {
  display: flex;
  justify-content: flex-end;
  margin: 16px 0 8px;

  &__bubble {
    max-width: min(680px, 86%);
    padding: 10px 14px;
    border-radius: var(--r-lg) var(--r-sm) var(--r-lg) var(--r-lg);
    background: var(--c-bg-fill);
    border: 1px solid var(--c-line);
  }

  &__files {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 6px;
  }

  &__file {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    max-width: 240px;
    padding: 2px 8px;
    border: 1px solid var(--c-line-strong);
    border-radius: var(--r-sm);
    background: var(--c-bg);
    color: var(--c-text-2);
    font-size: var(--fs-xs);
    cursor: pointer;
    @include focus-ring;

    &:hover { border-color: var(--c-primary); color: var(--c-primary); }
    &.is-parse-failed { border-color: var(--c-warning, #e6a23c); }
    &.is-image { padding-left: 4px; }
  }

  &__thumb {
    width: 20px;
    height: 20px;
    border-radius: 3px;
    object-fit: cover;
  }

  &__fname { @include ellipsis; }

  &__badge {
    color: var(--c-warning, #e6a23c);
    font-size: 10px;
    white-space: nowrap;
  }

  &__text {
    margin: 0;
    color: var(--c-text-1);
    font-size: var(--fs-md);
    line-height: 1.7;
    white-space: pre-wrap;
    word-break: break-word;
  }
}
</style>
