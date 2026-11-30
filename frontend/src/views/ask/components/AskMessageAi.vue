<template>
  <div class="ask-ai">
    <div class="ask-ai__head">
      <span class="ask-ai__avatar">AI</span>
      <span class="ask-ai__who">{{ t('智能问答') }}</span>
      <span v-if="msg.model" class="ask-ai__model">{{ msg.model }}</span>
      <span v-if="msg.status === 'streaming'" class="ask-ai__live">{{ t('生成中…') }}</span>
    </div>

    <!-- 未产出任何内容且仍在跑：给个骨架，别让界面看起来卡住了 -->
    <div v-if="!text && msg.status === 'streaming'" class="ask-ai__skeleton">
      <span class="hx-skeleton"></span>
      <span class="hx-skeleton"></span>
    </div>

    <!-- 正文装进卡片：和用户气泡、执行过程、操作条在视觉上分三层，长答案不再和背景牍连 -->
    <div v-if="text" class="ask-ai__body">
      <MarkdownView :text="text" :streaming="msg.status === 'streaming'" />
    </div>

    <!-- 报告产物：回答结束后由后端生成 PDF/Markdown；执行过程收起后也必须可见 -->
    <AskReportCard :artifacts="msg.artifacts || []" :warning="msg.reportWarning || ''" />

    <!-- 执行过程放在正文下方：先看结论，想看过程再展开 -->
    <AskTrace
      :steps="msg.steps || []"
      :status="msg.status"
      :usage="msg.usage"
      :elapsed-ms="msg.elapsedMs"
      :chars="msg.chars"
    />

    <!--
      错误**不写进正文**。正文是答案，错误是运行状态，混在一起用户复制历史时
      会把「503 模型不可用」粘到报告里。
    -->
    <HxErrorState
      v-if="msg.error"
      class="ask-ai__error"
      :error="msg.error"
      :title="t('这一轮没有跑完')"
      size="compact"
    />

    <div v-if="msg.status === 'aborted'" class="ask-ai__note">{{ t('已停止生成。') }}</div>

    <div v-if="showActions" class="ask-ai__actions">
      <HxCopyButton :text="text" :label="t('复制答案')" />
      <button class="ask-ai__act" type="button" @click="$emit('retry', msg)">
        <el-icon><RefreshRight /></el-icon>{{ t('重新生成') }}
      </button>
      <span class="ask-ai__stat">
        <template v-if="msg.elapsedMs">{{ fmtSec(msg.elapsedMs) }}</template>
        <template v-if="msg.chars && msg.elapsedMs"> · </template>
        <template v-if="msg.chars">{{ t('{n} 字', { n: msg.chars }) }}</template>
      </span>
    </div>
  </div>
</template>

<script setup>
/**
 * 助手回答块：身份行 → 正文 → 执行过程 → 错误 → 操作条。
 *
 * 顺序是有意为之：正文永远在错误和执行过程**上面**，用户第一眼看到的是答案；
 * 出错时也不会出现「红色错误块顶在答案前面」的观感。
 */
import { computed } from 'vue';
import { RefreshRight } from '@/components/ui/icons';
import MarkdownView from '@/components/MarkdownView.vue';
import HxCopyButton from '@/components/ui/HxCopyButton.vue';
import HxErrorState from '@/components/ui/HxErrorState.vue';
import { useLocale } from '@/i18n';
import AskReportCard from './AskReportCard.vue';
import AskTrace from './AskTrace.vue';

const props = defineProps({
  /** `createTurn()` 产物（含 answer/steps/usage/error/status） */
  msg: { type: Object, required: true },
});

defineEmits(['retry']);

const { t } = useLocale();

const text = computed(() => props.msg.answer || props.msg.draft || '');

const showActions = computed(
  () => props.msg.status !== 'streaming' && (!!text.value || !!props.msg.error),
);

const fmtSec = (ms) => {
  const n = Number(ms) || 0;
  return n >= 1000 ? `${(n / 1000).toFixed(1)}s` : `${Math.round(n)}ms`;
};
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask-ai {
  margin: 8px 0 20px;

  &__head {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 6px;
  }

  &__avatar {
    width: 22px;
    height: 22px;
    border-radius: var(--r-sm);
    background: var(--c-primary);
    color: var(--c-on-primary);
    font-size: 10px;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  &__who { color: var(--c-text-1); font-size: var(--fs-sm); font-weight: 500; }
  &__model { color: var(--c-text-3); font-size: var(--fs-xs); font-family: var(--ff-mono); }

  &__live {
    margin-left: auto;
    color: var(--c-primary);
    font-size: var(--fs-xs);
  }

  &__skeleton { display: grid; gap: 8px; padding: 4px 0 8px; }

  &__body {
    padding: 14px 18px;
    background: var(--c-bg);
    border: 1px solid var(--c-line);
    border-radius: var(--r-lg);
  }

  &__error { margin: 8px 0; }
  &__note { color: var(--c-text-3); font-size: var(--fs-xs); }

  &__actions {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-top: 8px;
    padding-top: 8px;
    border-top: 1px dashed var(--c-line);
  }

  &__act {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 0;
    border: 0;
    background: none;
    color: var(--c-text-2);
    font-size: var(--fs-xs);
    cursor: pointer;
    @include focus-ring;

    &:hover { color: var(--c-primary); }
  }

  &__stat {
    margin-left: auto;
    color: var(--c-text-3);
    font-size: var(--fs-xs);
    font-family: var(--ff-mono);
  }
}
</style>
