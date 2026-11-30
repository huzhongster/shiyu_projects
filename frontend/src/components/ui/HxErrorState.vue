<template>
  <div class="hx-error-state" :class="`hx-error-state--${size}`" role="alert">
    <el-icon class="hx-error-state__icon"><CircleCloseFilled /></el-icon>
    <div class="hx-error-state__body">
      <div class="hx-error-state__title">
        <span>{{ title || t('请求失败') }}</span>
        <span v-if="info.code" class="hx-error-state__code">· {{ info.code }}</span>
      </div>
      <div class="hx-error-state__msg">{{ info.message }}</div>
      <div v-if="info.hint" class="hx-error-state__hint">{{ info.hint }}</div>
      <details v-if="info.detail" class="hx-error-state__detail">
        <summary>{{ t('技术细节') }}</summary>
        <pre class="hx-code">{{ info.detail }}</pre>
      </details>
      <div v-if="retryable" class="hx-error-state__ops">
        <el-button size="small" type="primary" plain @click="$emit('retry')">
          <el-icon><RefreshRight /></el-icon>{{ t('重试') }}
        </el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 统一的错误态。
 *
 * 存在的理由很具体：旧 `Qa.vue` 把 `catch (e) { text += '错误：' + e.message }` 直接
 * 拼进回答正文，用户看到的是「AI 回答里混着 TypeError」。错误必须是**独立组件**：
 * 有位置、有 code、有可操作的 hint、有重试按钮，且不污染内容流。
 */
import { computed } from 'vue';
import { describeError } from '@/utils/apiError';
import { useLocale } from '@/i18n';

const props = defineProps({
  /** ApiError / string / SSE error 事件 / 任意 Error */
  error: { type: [Object, String], default: null },
  /** 覆盖标题（默认「请求失败」） */
  title: { type: String, default: '' },
  /** 是否显示「重试」按钮（同时需要监听 retry 事件） */
  retryable: { type: Boolean, default: false },
  /** normal = 块级；compact = 嵌在气泡里 */
  size: { type: String, default: 'normal' },
});

defineEmits(['retry']);

const { t } = useLocale();
const info = computed(() => describeError(props.error));
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.hx-error-state {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 12px 14px;
  border: 1px solid var(--c-danger-bg);
  border-left: 3px solid var(--c-danger);
  border-radius: var(--r-md);
  background: var(--c-danger-bg);

  &--compact {
    padding: 8px 10px;
    border-radius: var(--r-sm);
  }
}

.hx-error-state__icon {
  flex-shrink: 0;
  margin-top: 1px;
  color: var(--c-danger);
  font-size: 16px;
}

.hx-error-state__body {
  min-width: 0;
  flex: 1;
}

.hx-error-state__title {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--c-text-1);
  font-size: var(--fs-body);
  font-weight: 600;
}

.hx-error-state__code {
  color: var(--c-danger);
  font-family: var(--ff-mono);
  font-size: var(--fs-xs);
  font-weight: 400;
}

.hx-error-state__msg {
  margin-top: 2px;
  color: var(--c-text-1);
  font-size: var(--fs-sm);
  line-height: 20px;
  word-break: break-word;
}

.hx-error-state__hint {
  margin-top: 4px;
  color: var(--c-text-2);
  font-size: var(--fs-sm);
  line-height: 20px;
}

.hx-error-state__detail {
  margin-top: 6px;

  summary {
    cursor: pointer;
    color: var(--c-text-3);
    font-size: var(--fs-xs);

    @include focus-ring;
  }

  .hx-code {
    margin-top: 6px;
    max-height: 160px;
  }
}

.hx-error-state__ops {
  margin-top: 8px;
}
</style>
