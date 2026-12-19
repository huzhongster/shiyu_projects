<template>
  <div v-if="steps.length" class="ask-trace">
    <button type="button" class="ask-trace__head" @click="toggle">
      <span class="ask-trace__caret" aria-hidden="true">{{ open ? '▾' : '▸' }}</span>
      <span class="ask-trace__title">{{ summaryTitle }}</span>
      <span class="ask-trace__meta">{{ metaLine }}</span>
      <span class="ask-trace__spacer"></span>
      <span class="ask-trace__toggle">{{ open ? t('收起') : t('展开') }}</span>
    </button>

    <div v-show="open" class="ask-trace__panel">
      <div class="ask-trace__list">
        <div
          v-for="s in rows"
          :key="s.id"
          class="ask-trace__item"
          :class="[`is-${s.state}`, `k-${s.kind}`]"
        >
          <button
            type="button"
            class="ask-trace__row"
            :title="s.hasDetail ? t('点击查看入参/返回') : ''"
            @click="expand(s.id)"
          >
            <span class="ask-trace__kind">{{ s.kindLabel }}</span>
            <span class="ask-trace__body">
              <span class="ask-trace__label">{{ s.displayLabel }}</span>
              <span class="ask-trace__hint" v-if="s.argsHint || s.previewHint">{{ s.argsHint || s.previewHint }}</span>
            </span>
            <span class="ask-trace__dur">{{ s.durationMs == null ? '…' : fmtMs(s.durationMs) }}</span>
            <span class="ask-trace__more" v-if="s.hasDetail">{{ expanded.has(s.id) ? t('收起') : t('查看详情') }}</span>
          </button>
          <div v-if="expanded.has(s.id)" class="ask-trace__detail">
            <div v-if="s.args" class="ask-trace__block">
              <em>{{ t('入参') }}</em>
              <pre>{{ s.args }}</pre>
            </div>
            <div v-if="s.preview" class="ask-trace__block">
              <em>{{ t('返回结果') }}</em>
              <pre>{{ s.preview }}</pre>
            </div>
            <div v-if="!s.args && !s.preview" class="ask-trace__empty">{{ t('这一步没有可展开的详情') }}</div>
          </div>
        </div>
      </div>
      <div v-if="footLine" class="ask-trace__foot">{{ footLine }}</div>
    </div>
  </div>
</template>

<script setup>
/**
 * 「执行过程」时间线（可折叠）。
 *
 * 默认行为：流式中自动展开，答完自动收起；用户手动点过之后就不再自动干预
 * （`userTouched`）——否则用户刚展开看细节，一个 `done` 就给它关掉了。
 *
 * `第 N 次推理` 会按出现顺序重新编号：后端按全局序号命名，中间插了工具调用
 * 之后序号是跳的（第 1、3、7 次），跳号看着像丢帧，重编号后连续可读。
 */
import { computed, ref, watch } from 'vue';

import { useLocale } from '@/i18n';

const props = defineProps({
  steps: { type: Array, default: () => [] },
  status: { type: String, default: 'idle' },
  usage: { type: Object, default: null },
  elapsedMs: { type: Number, default: 0 },
  chars: { type: Number, default: 0 },
});

const { t } = useLocale();

const open = ref(false);
const expanded = ref(new Set());
let userTouched = false;

/** 后端对模型回合的命名形如「第 3 次推理」 */
const REASON_RE = /^第\s*\d+\s*次推理$/;

const KIND_LABEL = {
  llm: () => t('推理'),
  tool: () => t('工具'),
  skill: () => t('技能'),
  subagent: () => t('子代理'),
};

/** 工具入参/返回的单行摘要，让用户不用展开也能知道这一步在干什么 */
function shortText(value, max = 110) {
  if (!value) return '';
  let text = String(value);
  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
      if (obj.skill) {
        const argv = Array.isArray(obj.argv) ? obj.argv.join(' ') : '';
        return `skill=${obj.skill}${argv ? ' · ' + argv : ''}`.slice(0, max);
      }
      const sql = obj.sql || obj.query;
      if (sql) return `SQL: ${String(sql).replace(/\s+/g, ' ')}`.slice(0, max);
      if (obj.file_path) return `file: ${obj.file_path}`.slice(0, max);
      const keys = Object.keys(obj).slice(0, 3);
      if (keys.length) {
        return keys.map((k) => `${k}=${JSON.stringify(obj[k])}`).join(' ').slice(0, max);
      }
    }
  } catch {
    /* 不是 JSON，按原文压缩 */
  }
  return text.replace(/\s+/g, ' ').slice(0, max);
}

const rows = computed(() => {
  let reasonNo = 0;
  return props.steps.map((s) => {
    let label = s.label || s.name || '';
    if (s.kind === 'llm' && REASON_RE.test(label)) {
      reasonNo += 1;
      label = t('第 {n} 次推理', { n: reasonNo });
    }
    const fn = KIND_LABEL[s.kind] || KIND_LABEL.tool;
    const name = s.name || '';
    const displayLabel = name && name !== label ? `${name} · ${label}` : label;
    return {
      ...s,
      label,
      displayLabel,
      kindLabel: fn(),
      argsHint: shortText(s.args),
      previewHint: shortText(s.preview, 80),
      hasDetail: !!(s.args || s.preview),
    };
  });
});

const failedCount = computed(() => props.steps.filter((s) => s.state === 'error').length);

const summaryTitle = computed(() => {
  if (!failedCount.value) return t('执行过程');
  return t('执行过程（{n} 步失败）', { n: failedCount.value });
});

/** `123ms` / `1.2s` / `12s` */
function fmtMs(ms) {
  const n = Number(ms) || 0;
  if (n < 1000) return `${Math.round(n)}ms`;
  if (n < 10000) return `${(n / 1000).toFixed(1)}s`;
  return `${Math.round(n / 1000)}s`;
}

const metaLine = computed(() => {
  const parts = [t('{n} 步', { n: props.steps.length })];
  if (props.elapsedMs) parts.push(fmtMs(props.elapsedMs));
  return parts.join(' · ');
});

const footLine = computed(() => {
  if (props.status === 'timeout') return t('生成超时，以上为已产出的内容。');
  if (props.status === 'aborted') return t('已停止生成，以上为已产出的内容。');
  const total = props.usage && props.usage.totalTokens;
  if (total) return t('本次消耗 {n} tokens', { n: total });
  return '';
});

function toggle() {
  userTouched = true;
  open.value = !open.value;
}

/** 集合做 copy-on-write，避免 Set 原地改不触发渲染 */
function expand(id) {
  if (!id) return;
  const next = new Set(expanded.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  expanded.value = next;
}

watch(
  () => props.status,
  (now, prev) => {
    if (userTouched) return;
    if (now === 'streaming' || now === 'idle') {
      open.value = true; // 跑着的时候让人看见 Agent 在干活
      return;
    }
    if (now === 'error' || now === 'aborted' || now === 'timeout') {
      open.value = true; // 出问题时要能看到卡在哪一步
      return;
    }
    if (now === 'done' && prev && prev !== 'done') open.value = false;
  },
  { immediate: true },
);

defineExpose({ open, expanded });
</script>

<style scoped>
.ask-trace {
  margin-top: 10px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-md);
  background: var(--c-primary-050);
  overflow: hidden;
}
.ask-trace__head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 32px;
  padding: 0 10px;
  border: 0;
  background: transparent;
  font: inherit;
  font-size: var(--fs-sm);
  color: var(--c-text-2);
  cursor: pointer;
  text-align: left;
}
.ask-trace__head:hover {
  color: var(--c-primary);
}
.ask-trace__caret {
  width: 10px;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-trace__title {
  font-weight: 700;
  color: var(--c-text-1);
}
.ask-trace__meta {
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-trace__spacer {
  flex: 1;
}
.ask-trace__toggle {
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}

.ask-trace__panel {
  border-top: 1px solid var(--c-line);
}
.ask-trace__list {
  max-height: 320px;
  overflow-y: auto;
  padding: 4px 6px;
}
.ask-trace__item + .ask-trace__item {
  border-top: 1px dashed var(--c-line-strong);
}
.ask-trace__row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 36px;
  padding: 4px 6px;
  border: 0;
  background: transparent;
  font: inherit;
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
}
.ask-trace__body {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
}
.ask-trace__row:hover {
  background: rgba(82, 119, 158, 0.06);
}
.ask-trace__kind {
  flex: 0 0 auto;
  min-width: 38px;
  padding: 0 6px;
  border-radius: var(--r-sm);
  background: var(--c-primary-100);
  color: var(--c-primary);
  font-size: var(--fs-xs);
  line-height: 18px;
  text-align: center;
}
.k-llm .ask-trace__kind {
  background: var(--c-primary-light);
  color: var(--c-primary-dark);
}
.k-subagent .ask-trace__kind {
  background: var(--c-warning-bg);
  color: var(--c-warning);
}
.ask-trace__label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--c-text-1);
}
.ask-trace__hint {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--ff-mono);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-trace__more {
  flex: 0 0 auto;
  font-size: var(--fs-xs);
  color: var(--c-primary);
}
.is-error .ask-trace__label {
  color: var(--c-danger);
}
.ask-trace__dur {
  flex: 0 0 auto;
  font-family: var(--font-num);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-trace__detail {
  padding: 6px 8px 10px 46px;
}
.ask-trace__block + .ask-trace__block {
  margin-top: 6px;
}
.ask-trace__block em {
  display: block;
  font-style: normal;
  font-size: var(--fs-xs);
  color: var(--c-text-3);
  margin-bottom: 2px;
}
.ask-trace__block pre {
  max-height: 160px;
  overflow: auto;
  padding: 6px 8px;
  border-radius: var(--r-sm);
  background: var(--c-bg);
  color: var(--c-text-2);
  font-family: var(--ff-mono);
  font-size: var(--fs-xs);
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.ask-trace__empty {
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
.ask-trace__foot {
  padding: 6px 10px;
  border-top: 1px dashed var(--c-line-strong);
  font-size: var(--fs-xs);
  color: var(--c-text-3);
}
</style>
