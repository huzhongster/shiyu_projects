<template>
  <div v-if="rows.length" class="ask-trace">
    <button type="button" class="ask-trace__head" @click="toggle">
      <span class="ask-trace__caret" aria-hidden="true">{{ open ? '▾' : '▸' }}</span>
      <span class="ask-trace__title">{{ t('处理过程') }}</span>
      <span class="ask-trace__meta">{{ metaText }}</span>
      <span class="ask-trace__spacer"></span>
      <span class="ask-trace__toggle">{{ open ? t('收起') : t('展开') }}</span>
    </button>

    <div v-show="open" class="ask-trace__panel">
      <div class="ask-trace__list">
        <div v-for="s in rows" :key="s.id" class="ask-trace__item" :class="`is-${s.state}`">
          <span class="ask-trace__dot" aria-hidden="true"></span>
          <span class="ask-trace__label">{{ s.label }}</span>
          <span class="ask-trace__state">{{ phaseStateText(s.state) }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
/**
 * 「处理过程」：只展示归并后的中文阶段与状态。
 *
 * 不渲染工具名、技能名、SQL、入参、返回结果、耗时、tokens；原始轨迹仍由
 * stream store 保留用于排障，这里只做展示层脱敏。历史轨迹也走同一组件，
 * 因此旧会话不会重新暴露底层执行细节。
 */
import { computed, ref, watch } from 'vue';
import { useLocale } from '@/i18n';
import { friendlyTrace, phaseStateText } from '@/chat/presentation';

const props = defineProps({
  steps: { type: Array, default: () => [] },
  status: { type: String, default: 'idle' },
});

const { t } = useLocale();

const open = ref(false);
let userTouched = false;

const rows = computed(() => friendlyTrace(props.steps));
const running = computed(() => rows.value.find((s) => s.state === 'running') || null);
const failed = computed(() => rows.value.some((s) => s.state === 'error'));

const metaText = computed(() => {
  if (failed.value) return t('部分处理未完成');
  if (props.status === 'aborted') return t('已停止');
  if (props.status === 'timeout') return t('处理超时');
  if (running.value) return t('正在{phase}…', { phase: running.value.label });
  if (props.status === 'done') return t('处理完成');
  return '';
});

function toggle() {
  userTouched = true;
  open.value = !open.value;
}

watch(
  () => props.status,
  (now, prev) => {
    if (userTouched) return;
    if (now === 'streaming' || now === 'idle') {
      open.value = true;
      return;
    }
    if (now === 'error' || now === 'aborted' || now === 'timeout') {
      open.value = true;
      return;
    }
    if (now === 'done' && prev && prev !== 'done') open.value = false;
  },
  { immediate: true },
);
</script>

<style scoped>
.ask-trace {
  width: 100%;
  margin-top: 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  background: var(--c-bg-fill);
  overflow: hidden;
}
.ask-trace__head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  border: 0;
  background: transparent;
  padding: 8px 10px;
  color: var(--c-text-2);
  font: inherit;
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
}
.ask-trace__head:hover { background: var(--c-primary-050); }
.ask-trace__caret { width: 12px; color: var(--c-text-3); }
.ask-trace__title { font-weight: 600; color: var(--c-text-1); }
.ask-trace__meta { color: var(--c-text-3); font-size: var(--fs-xs); }
.ask-trace__spacer { flex: 1; }
.ask-trace__toggle { color: var(--c-primary); font-size: var(--fs-xs); }
.ask-trace__panel { border-top: 1px solid var(--c-line); padding: 8px 10px 9px; }
.ask-trace__list { display: flex; flex-direction: column; gap: 6px; }
.ask-trace__item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--fs-sm);
  color: var(--c-text-2);
}
.ask-trace__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-success);
  flex: 0 0 auto;
}
.is-running .ask-trace__dot { background: var(--c-primary); animation: ask-trace-pulse 1.1s ease-in-out infinite; }
.is-error .ask-trace__dot { background: var(--c-danger); }
.ask-trace__label { color: var(--c-text-1); }
.ask-trace__state { margin-left: auto; color: var(--c-text-3); font-size: var(--fs-xs); }
.is-error .ask-trace__state { color: var(--c-danger); }
@keyframes ask-trace-pulse {
  0%, 100% { opacity: 0.25; transform: scale(0.85); }
  50% { opacity: 1; transform: scale(1); }
}
</style>
