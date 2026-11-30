<template>
  <!--
    执行过程面板。

    折叠策略（这是「智能问答」好不好用的关键）：
    - 生成中：自动展开，用户能看到正在调哪个工具、跑到第几步；
    - 成功结束：自动收起，把版面让给答案；
    - 出错 / 被停止：保持展开，否则用户不知道崩在哪；
    - 用户手动点过一次之后，就完全听用户的，不再自动开合。
  -->
  <section v-if="rows.length" class="ask-trace" :class="{ 'is-live': isLive }">
    <button class="ask-trace__head" type="button" :aria-expanded="open" @click="toggle">
      <span class="ask-trace__pulse" v-if="isLive" aria-hidden="true"></span>
      <el-icon class="ask-trace__ico"><Loading v-if="isLive" /><Tickets v-else /></el-icon>
      <span class="ask-trace__title">{{ isLive ? t('执行过程') : summaryTitle }}</span>
      <span class="ask-trace__meta">{{ metaLine }}</span>
      <span class="ask-trace__action">{{ open ? t('收起') : t('展开') }}</span>
    </button>

    <ol v-show="open" class="ask-trace__list">
      <li v-for="(step, i) in rows" :key="step.id || i" class="ask-trace__item" :class="[`is-${step.kind}`, `is-${step.state}`]">
        <span class="ask-trace__dot" aria-hidden="true"></span>
        <div class="ask-trace__body">
          <div class="ask-trace__row">
            <span class="ask-trace__kind">{{ kindLabel(step.kind) }}</span>
            <span class="ask-trace__name">{{ step.label || step.name || t('处理中') }}</span>
            <span v-if="step.durationMs != null" class="ask-trace__dur">{{ fmtMs(step.durationMs) }}</span>
            <span v-else-if="step.state === 'running'" class="ask-trace__dur is-live">{{ t('进行中') }}</span>
            <span v-if="step.state === 'error'" class="ask-trace__tag">{{ t('失败') }}</span>
          </div>

          <button
            v-if="hasDetail(step)"
            class="ask-trace__more"
            type="button"
            @click="expand(step)"
          >{{ expanded.has(step.id) ? t('收起细节') : t('查看细节') }}</button>

          <div v-if="expanded.has(step.id)" class="ask-trace__detail">
            <div v-if="step.args" class="ask-trace__field">
              <span class="ask-trace__k">{{ t('入参') }}</span>
              <pre class="hx-code">{{ step.args }}</pre>
            </div>
            <div v-if="step.preview" class="ask-trace__field">
              <span class="ask-trace__k">{{ t('返回') }}</span>
              <pre class="hx-code">{{ step.preview }}</pre>
            </div>
          </div>
        </div>
      </li>
    </ol>

    <div v-if="open && footLine" class="ask-trace__foot">{{ footLine }}</div>
  </section>
</template>

<script setup>
/**
 * 执行过程（trace）面板 —— 纯展示，不做任何请求。
 *
 * 数据来自 `src/chat/stream.js` 的 steps：流式期间由 `applyEvent` 增量维护，
 * 打开历史会话时由 `pairTrace` 从持久化轨迹还原，两种来源字段一致，
 * 所以这个组件不需要知道数据从哪来。
 */
import { computed, ref, watch } from 'vue';
import { Loading, Tickets } from '@/components/ui/icons';
import { useLocale } from '@/i18n';

const props = defineProps({
  /** `[{id, kind, name, label, state, args, preview, durationMs}]` */
  steps: { type: Array, default: () => [] },
  /** running | done | error | aborted */
  status: { type: String, default: 'done' },
  usage: { type: Object, default: null },
  elapsedMs: { type: Number, default: 0 },
  chars: { type: Number, default: 0 },
});

const { t } = useLocale();

const open = ref(false);
/** 用户手动点过就锁死，不再自动开合 */
let userTouched = false;
const expanded = ref(new Set());

const isLive = computed(() => props.status === 'streaming' || props.status === 'idle');

/**
 * 后端给推理步骤的 label 是「第 N 次推理」，N 统计的是**包含子代理内部**的全部
 * 模型轮次。子代理内部的步骤不在主面板展示，直接照搬就会出现 1、3、5 这种跳号，
 * 看起来像丢了步骤。这里按「实际展示出来的推理」重新连续编号。
 */
const REASON_RE = /^第\s*\d+\s*次推理$/;
const rows = computed(() => {
  let n = 0;
  return props.steps.map((step) => {
    if (step.kind !== 'llm') return step;
    n += 1;
    const label = REASON_RE.test(step.label || '') ? t('第 {n} 次推理', { n }) : (step.label || t('第 {n} 次推理', { n }));
    return { ...step, label };
  });
});

const kindLabel = (kind) => ({
  llm: t('推理'),
  tool: t('工具'),
  skill: t('技能'),
  subagent: t('子代理'),
}[kind] || t('步骤'));

const fmtMs = (ms) => {
  const n = Number(ms) || 0;
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}s` : `${Math.round(n)}ms`;
};

const metaLine = computed(() => {
  const n = rows.value.length;
  const parts = [t('{n} 步', { n })];
  if (props.elapsedMs) parts.push(fmtMs(props.elapsedMs));
  return parts.join(' · ');
});

const summaryTitle = computed(() => {
  const failed = rows.value.filter((s) => s.state === 'error').length;
  if (failed) return t('执行过程（{n} 步失败）', { n: failed });
  return t('执行过程');
});

/** 出错时把错误原因直接摆在面板底部，不用另开一块 */
const footLine = computed(() => {
  if (props.status === 'aborted') return t('已停止生成，以上为已产出的内容。');
  if (props.usage?.totalTokens) return t('本次消耗 {n} tokens', { n: props.usage.totalTokens });
  return '';
});

const hasDetail = (step) => !!(step.args || step.preview);

function expand(step) {
  const next = new Set(expanded.value);
  if (next.has(step.id)) next.delete(step.id);
  else next.add(step.id);
  expanded.value = next;
}

function toggle() {
  userTouched = true;
  open.value = !open.value;
}

watch(
  () => props.status,
  (status, prev) => {
    if (userTouched) return;
    if (status === 'streaming' || status === 'idle') open.value = true;
    else if (status === 'error' || status === 'aborted') open.value = true;   // 失败要看现场
    else if (status === 'done' && prev) open.value = false;                    // 成功就收起来
  },
  { immediate: true },
);
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask-trace {
  margin: 8px 0 12px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-md);
  background: var(--c-primary-050);
  overflow: hidden;

  &__head {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border: 0;
    background: transparent;
    color: var(--c-text-2);
    font-size: var(--fs-sm);
    cursor: pointer;
    text-align: left;
    @include focus-ring;

    &:hover { background: var(--c-primary-100); }
  }

  &__ico { font-size: 14px; color: var(--c-primary); }
  &__title { color: var(--c-text-1); font-weight: 500; }
  &__meta { color: var(--c-text-3); }
  &__action {
    margin-left: auto;
    color: var(--c-primary);
    font-size: var(--fs-xs);
  }

  &__pulse {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--c-primary);
    animation: hx-trace-pulse 1.2s ease-in-out infinite;
  }

  &__list {
    list-style: none;
    margin: 0;
    padding: 4px 12px 8px;
    max-height: 320px;
    overflow-y: auto;
    @include scroll-thin(6px);
  }

  &__item {
    display: flex;
    gap: 8px;
    padding: 6px 0;
    border-top: 1px dashed var(--c-line-strong);

    &:first-child { border-top: 0; }
  }

  &__dot {
    flex-shrink: 0;
    width: 6px;
    height: 6px;
    margin-top: 7px;
    border-radius: 50%;
    background: var(--c-success);

    .is-running & { background: var(--c-primary); animation: hx-trace-pulse 1.2s ease-in-out infinite; }
    .is-error & { background: var(--c-danger); }
    .is-subagent & { background: var(--c-warning); }
    .is-llm & { background: var(--c-text-3); }
  }

  &__body { flex: 1; min-width: 0; }

  &__row {
    display: flex;
    align-items: baseline;
    gap: 6px;
    flex-wrap: wrap;
    font-size: var(--fs-sm);
  }

  &__kind {
    flex-shrink: 0;
    padding: 0 4px;
    border-radius: var(--r-sm);
    background: var(--c-bg);
    border: 1px solid var(--c-line-strong);
    color: var(--c-text-3);
    font-size: var(--fs-xs);
  }

  &__name {
    color: var(--c-text-1);
    font-family: var(--ff-mono);
    word-break: break-all;
  }

  &__dur {
    color: var(--c-text-3);
    font-family: var(--ff-mono);
    font-size: var(--fs-xs);

    &.is-live { color: var(--c-primary); }
  }

  &__tag {
    padding: 0 4px;
    border-radius: var(--r-sm);
    background: var(--c-danger-bg);
    color: var(--c-danger);
    font-size: var(--fs-xs);
  }

  &__more {
    margin-top: 2px;
    padding: 0;
    border: 0;
    background: none;
    color: var(--c-accent);
    font-size: var(--fs-xs);
    cursor: pointer;

    &:hover { text-decoration: underline; }
  }

  &__detail { margin-top: 4px; }
  &__field { display: flex; gap: 6px; align-items: flex-start; margin-top: 4px; }
  &__k { flex-shrink: 0; color: var(--c-text-3); font-size: var(--fs-xs); padding-top: 4px; }

  &__foot {
    padding: 6px 12px;
    border-top: 1px solid var(--c-line-strong);
    color: var(--c-text-3);
    font-size: var(--fs-xs);
  }
}

@keyframes hx-trace-pulse {
  0%, 100% { opacity: 0.35; }
  50% { opacity: 1; }
}
</style>
