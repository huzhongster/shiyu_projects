<template>
  <el-tooltip :content="copied ? t('已复制') : tip" placement="top" :show-after="300" :disabled="!tip">
    <button
      class="hx-copy"
      type="button"
      :class="[`hx-copy--${variant}`, { 'is-done': copied }]"
      :aria-label="copied ? t('已复制') : label"
      @click.stop="doCopy"
    >
      <el-icon><component :is="copied ? CircleCheck : CopyDocument" /></el-icon>
      <span v-if="showText" class="hx-copy__text">{{ copied ? t('已复制') : label }}</span>
    </button>
  </el-tooltip>
</template>

<script setup>
/**
 * 复制按钮：成功/失败都有**可见**反馈，绝不静默。
 *
 * 反馈只在按钮内部做（图标变成对勾 + 文案变「已复制」），不用 ElMessage 弹窗 ——
 * 一个回答里可能并排三个复制按钮，全局浮层会互相顶掉。
 */
import { ref, onBeforeUnmount } from 'vue';
import { CircleCheck, CopyDocument } from '@/components/ui/icons';
import { copyText } from '@/utils/clipboard';
import { useLocale } from '@/i18n';

const props = defineProps({
  /** 要复制的文本（Markdown 原文 / SQL / 单行命令） */
  text: { type: String, default: '' },
  /** 按钮文字，也用作 tooltip 的兜底 */
  label: { type: String, default: '复制' },
  tip: { type: String, default: '' },
  /** text = 图标 + 文字；icon = 只有图标 */
  variant: { type: String, default: 'text' },
  showText: { type: Boolean, default: true },
});

const { t } = useLocale();
const copied = ref(false);
let timer = 0;

async function doCopy() {
  const ok = await copyText(props.text);
  if (!ok) return;
  copied.value = true;
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => {
    copied.value = false;
    timer = 0;
  }, 1600);
}

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer);
});
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.hx-copy {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border: 0;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--c-text-3);
  font-size: var(--fs-xs);
  line-height: 18px;
  cursor: pointer;
  transition: color 0.15s, background-color 0.15s;

  @include focus-ring;

  &:hover {
    background: var(--c-primary-050);
    color: var(--c-primary);
  }

  &.is-done {
    color: var(--c-success);
  }

  &--icon {
    padding: 3px;
  }
}
</style>
