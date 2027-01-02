<template>
  <div class="ask-error" :class="{ 'is-compact': compact }" role="alert">
    <span class="ask-error__icon" aria-hidden="true">!</span>
    <div class="ask-error__body">
      <div class="ask-error__message">
        <span v-if="code" class="ask-error__code">{{ code }}</span>
        <span>{{ shown.message || t('生成失败') }}</span>
      </div>
      <div v-if="shown.hint" class="ask-error__hint">{{ shown.hint }}</div>
    </div>
    <button v-if="retryable" type="button" class="ask-error__retry" @click="emit('retry')">
      {{ t('重试') }}
    </button>
  </div>
</template>

<script setup>
/**
 * 单轮错误条（错误码 + 人话 + 排障提示）。
 *
 * 为什么错误不并进正文：用户会把正文复制出去发给同事/贴进 8D 报告，
 * 里面混一句「503 模型不可用」就废了。所以错误单独一块，正文永远是干净的。
 */
import { useLocale } from '@/i18n';
import { computed } from 'vue';
import { brandError } from '@/chat/presentation';

const props = defineProps({
  error: { type: Object, required: true },
  compact: { type: Boolean, default: false },
  retryable: { type: Boolean, default: false },
});
const emit = defineEmits(['retry']);

const { t } = useLocale();
const shown = computed(() => brandError(props.error));
</script>

<style scoped>
.ask-error {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--c-danger);
  border-radius: var(--r-md);
  background: var(--c-danger-bg);
}
.ask-error.is-compact {
  margin-top: 8px;
  padding: 8px 10px;
}
.ask-error__icon {
  flex: 0 0 18px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--c-danger);
  color: #fff;
  font-family: var(--font-num);
  font-size: var(--fs-sm);
  font-weight: 700;
  line-height: 18px;
  text-align: center;
}
.ask-error__body {
  flex: 1;
  min-width: 0;
}
.ask-error__message {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: var(--fs-sm);
  line-height: 1.6;
  color: var(--c-danger);
  word-break: break-word;
}
.ask-error__code {
  flex: 0 0 auto;
  padding: 0 6px;
  border-radius: var(--r-sm);
  background: rgba(204, 0, 12, 0.1);
  font-family: var(--font-num);
  font-size: var(--fs-xs);
}
.ask-error__hint {
  margin-top: 4px;
  font-size: var(--fs-sm);
  line-height: 1.6;
  color: var(--c-text-2);
  word-break: break-word;
}
.ask-error__retry {
  flex: 0 0 auto;
  min-height: 24px;
  padding: 0 10px;
  border: 1px solid var(--c-danger);
  border-radius: 12px;
  background: transparent;
  color: var(--c-danger);
  font: inherit;
  font-size: var(--fs-sm);
  cursor: pointer;
}
.ask-error__retry:hover {
  background: rgba(204, 0, 12, 0.08);
}
</style>
