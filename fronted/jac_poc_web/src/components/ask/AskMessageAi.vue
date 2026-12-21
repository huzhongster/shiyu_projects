<template>
  <div class="ask-ai" :class="`is-${msg.status || 'idle'}`">
    <div class="ask-ai__head">
      <span class="ask-ai__avatar" aria-hidden="true">AI</span>
      <span class="ask-ai__name">{{ t('智能问答') }}</span>
      <span v-if="msg.model" class="ask-ai__model">{{ msg.model }}</span>
      <span v-if="streaming" class="ask-ai__status">
        <i class="ask-ai__dot" aria-hidden="true"></i>{{ t('生成中…') }}
      </span>
    </div>

    <!-- 骨架屏：模型还在思考（无任何 token）时占位，避免一大片空白 -->
    <div v-if="!text && streaming" class="ask-ai__body ask-ai__body--skeleton" aria-hidden="true">
      <span class="ask-skeleton"></span>
      <span class="ask-skeleton is-short"></span>
    </div>

    <div v-if="text" class="ask-ai__body" :class="{ 'is-streaming': streaming }">
      <MarkdownView :text="text" :streaming="streaming" />
    </div>

    <AskChartCard v-for="c in (msg.charts || [])" :key="c.id" :chart="c" />

    <AskReportCard :artifacts="msg.artifacts || []" :warning="msg.reportWarning || ''" />

    <AskTrace
      :steps="msg.steps || []"
      :status="msg.status || 'idle'"
      :usage="msg.usage || null"
      :elapsed-ms="msg.elapsedMs || 0"
      :chars="msg.chars || 0"
    />

    <AskErrorState v-if="msg.error" :error="msg.error" compact retryable @retry="emit('retry')" />

    <div v-if="msg.status === 'aborted'" class="ask-ai__note">{{ t('已停止生成。') }}</div>
    <div v-if="msg.status === 'timeout'" class="ask-ai__note is-timeout">
      {{ t('生成超时，以上为已产出的内容。') }}
    </div>

    <div v-if="showActions" class="ask-ai__actions">
      <AskCopyButton :text="text" :label="t('复制回答')" :title="t('复制回答（Markdown 原文）')" />
      <button type="button" class="ask-ai__act" @click="emit('retry')">
        <svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true">
          <path d="M13 8a5 5 0 1 1-1.6-3.7M13 3v3.3h-3.3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        {{ t('重新生成') }}
      </button>
      <span class="ask-ai__spacer"></span>
      <span v-if="statsLine" class="ask-ai__stats">{{ statsLine }}</span>
    </div>
  </div>
</template>

<script setup>
/**
 * 助手气泡：头像行 → 骨架屏 → Markdown 正文 → 报告卡 → 执行过程 → 错误 → 操作行。
 *
 * 顺序是刻意排的：结论先给（正文），附件次之（报告），过程最后（默认收起）。
 * 「复制原文」放在操作行而不是悬浮在正文上：悬浮按钮在触屏/截图时容易挡字。
 */
import { computed } from 'vue';

import MarkdownView from '@/components/MarkdownView.vue';
import AskCopyButton from './AskCopyButton.vue';
import AskErrorState from './AskErrorState.vue';
import AskChartCard from './AskChartCard.vue';
import AskReportCard from './AskReportCard.vue';
import AskTrace from './AskTrace.vue';
import { useLocale } from '@/i18n';

const props = defineProps({
  msg: { type: Object, required: true },
});
const emit = defineEmits(['retry']);

const { t } = useLocale();

const text = computed(() => props.msg.answer || props.msg.draft || '');
const streaming = computed(() => props.msg.status === 'streaming' || props.msg.status === 'idle');
const showActions = computed(() => !streaming.value && (!!text.value || !!props.msg.error));

/** 「12.4s · 328 字」——用户判断「这次问得值不值得」最直观的两个数 */
const statsLine = computed(() => {
  const parts = [];
  const ms = Number(props.msg.elapsedMs) || 0;
  if (ms) parts.push(ms < 10000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms / 1000)}s`);
  const chars = Number(props.msg.chars) || (text.value ? text.value.length : 0);
  if (chars) parts.push(t('{n} 字', { n: chars }));
  return parts.join(' · ');
});
</script>

<style scoped>
.ask-ai {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  width: 100%;
}
.ask-ai__head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.ask-ai__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: var(--r-sm);
  background: var(--c-brand);
  color: #fff;
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  font-weight: 700;
}
.ask-ai__name {
  font-size: var(--fs-sm);
  font-weight: 700;
  color: var(--c-text-1);
}
.ask-ai__model {
  padding: 0 6px;
  border: 1px solid var(--c-line-strong);
  border-radius: 8px;
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-ai__status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--fs-xs);
  color: var(--c-primary);
}
.ask-ai__dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--c-primary);
  animation: ask-pulse 1.1s ease-in-out infinite;
}
@keyframes ask-pulse {
  0%, 100% { opacity: 0.25; transform: scale(0.85); }
  50% { opacity: 1; transform: scale(1); }
}

/* ---------- 正文 ---------- */
.ask-ai__body {
  width: 100%;
  padding: 14px 18px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-lg);
  background: var(--c-bg);
}
.ask-ai__body--skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
/* 流式光标：挂在最后一个块元素末尾，避免多出一个块把光标挤到下一行 */
.ask-ai__body.is-streaming :deep(.md) > :last-child::after,
.ask-ai__body.is-streaming :deep(.md):empty::after {
  content: '▌';
  margin-left: 1px;
  opacity: 0.75;
  font-weight: 400;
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

.ask-ai__note {
  margin-top: 8px;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}

.ask-ai__note.is-timeout {
  color: var(--c-warning);
}

/* ---------- 操作行 ---------- */
.ask-ai__actions {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--c-line);
}
.ask-ai__act {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 24px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--c-text-3);
  font: inherit;
  font-size: var(--fs-sm);
  cursor: pointer;
}
.ask-ai__act:hover {
  color: var(--c-primary);
  border-color: var(--c-primary-light);
  background: var(--c-primary-050);
}
.ask-ai__spacer {
  flex: 1;
}
.ask-ai__stats {
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
</style>
