<script setup lang="ts">
/**
 * AI 今日简报（首页首屏第一屏）。
 *
 * 设计纪律（与后端 `ai_briefing_service` 一一对应）：
 * 1. **数字只显示，不计算** —— 组件里没有任何汇总/加减/百分比推导，
 *    所有数值与等级都来自 `briefing.facts`；
 * 2. **降级不白屏** —— `degraded=true` 时后端已经用规则模板写好了可展示的
 *    文案，这里只加一行说明，绝不隐藏内容；
 * 3. **可点击的地方一定有真实深链** —— `link` 为空的动作渲染为纯文本，
 *    避免出现点了没反应的「假按钮」。
 */
import { computed } from 'vue'
import AppButton from '@/components/ui/AppButton.vue'
import type { AiBriefing, AiBriefingRisk } from '@/services/aiApi'

const props = withDefaults(
  defineProps<{
    briefing: AiBriefing | null
    loading?: boolean
    /** 正在调用大模型重算（区别于普通左刷）。 */
    generating?: boolean
    /** 后端返回的错误文案；为空表示没有错误。 */
    error?: string
  }>(),
  { loading: false, generating: false, error: '' },
)

const emit = defineEmits<{
  (event: 'refresh'): void
  (event: 'open', path: string): void
  (event: 'open-todos'): void
  (event: 'print'): void
}>()

const data = computed<AiBriefing | null>(() => props.briefing)
const hasContent = computed(() => Boolean(data.value?.headline || data.value?.narrative))

/** 风险条：按等级排序，high 在最前（后端已排过一次，这里防御性重排）。 */
const ORDER: Record<string, number> = { high: 0, medium: 1, low: 2 }
const risks = computed<AiBriefingRisk[]>(() =>
  [...(data.value?.risks ?? [])].sort(
    (a, b) => (ORDER[a.level] ?? 9) - (ORDER[b.level] ?? 9),
  ),
)

const actions = computed(() => data.value?.actions ?? [])

const levelText: Record<string, string> = {
  high: '高风险',
  medium: '需关注',
  low: '平稳',
}

function levelLabel(level: string): string {
  return levelText[level] ?? '关注'
}

/** 值 + 单位，空值不渲染成 "null"。 */
function valueText(value: unknown, unit?: string): string {
  if (value === null || value === undefined || value === '') return '—'
  const text = typeof value === 'number' ? String(Math.round(value * 100) / 100) : String(value)
  return unit ? `${text} ${unit}` : text
}

const badgeText = computed(() => {
  const item = data.value
  if (!item) return ''
  if (item.degraded) return '规则摘要'
  if (item.cached) return '今日快照'
  return item.model ? `AI · ${item.model}` : 'AI 生成'
})

/**
 * 降级原因给人看的话术。
 *
 * 后端在 `degradeReason` 里塞的是排障用的技术串（`llm:40307`、
 * `llm: 输出不是合法 JSON（...）`），直接展示给厂长没有意义，
 * 所以这里只翻译**已知错误码**，其余原样保留（原文放 `title` 里备查）。
 */
const ERROR_TEXT: Record<string, string> = {
  '40307': '大模型未开启或未配置',
  '42901': '大模型调用过于频繁',
  '50003': '大模型服务连接失败',
}

const noticeText = computed(() => {
  const reason = (data.value?.degradeReason ?? '').trim()
  if (!reason) return 'AI 暂不可用，以下为系统规则摘要'
  const code = /^llm:?(\d{5})$/.exec(reason.replace(/\s+/g, ''))
  if (code) return `AI 暂不可用（${ERROR_TEXT[code[1] ?? ''] ?? `错误码 ${code[1]}`}），以下为系统规则摘要`
  if (reason.includes('输出不是合法 JSON')) return 'AI 输出解析失败，以下为系统规则摘要'
  if (reason.includes('没有返回内容')) return 'AI 本次没有给出结论，以下为系统规则摘要'
  return 'AI 暂不可用，以下为系统规则摘要'
})

const statsLine = computed(() => {
  const stats = data.value?.stats
  if (!stats) return ''
  return [
    `高风险 ${stats.high}`,
    `需关注 ${stats.medium}`,
    `平稳 ${stats.low}`,
    `待办 ${stats.todoKinds} 类 / ${stats.todoTotal} 条`,
  ].join(' · ')
})

function go(path: string): void {
  if (path) emit('open', path)
}
</script>

<template>
  <section class="aib" :class="{ 'is-degraded': data?.degraded }" aria-live="polite">
    <header class="aib__head">
      <div class="aib__title-wrap">
        <span class="aib__spark" aria-hidden="true">◆</span>
        <h2 class="aib__title">今日生产简报</h2>
        <span v-if="badgeText" class="aib__badge" :class="{ 'is-degraded': data?.degraded }">
          {{ badgeText }}
        </span>
      </div>
      <div class="aib__ops">
        <span v-if="data?.generatedAt" class="aib__stamp">{{ data.generatedAt }}</span>
        <AppButton
          size="sm"
          variant="text"
          :loading="generating"
          :disabled="loading"
          @click="emit('refresh')"
        >
          重新生成
        </AppButton>
      </div>
    </header>

    <p v-if="data?.degraded" class="aib__notice" :title="data?.degradeReason || ''">
      {{ noticeText }}
    </p>

    <div v-if="error" class="aib__error">
      <span>{{ error }}</span>
      <AppButton size="sm" variant="text" @click="emit('refresh')">重试</AppButton>
    </div>

    <div v-else-if="!hasContent && (loading || generating)" class="aib__skeleton">
      <i class="aib__skeleton-line" style="width: 62%" />
      <i class="aib__skeleton-line" style="width: 88%" />
      <i class="aib__skeleton-line" style="width: 44%" />
    </div>

    <div v-else-if="!hasContent" class="aib__empty">
      <p>今天的简报还没生成。</p>
      <AppButton size="sm" :loading="generating" @click="emit('refresh')">生成简报</AppButton>
    </div>

    <template v-else>
      <h3 class="aib__headline">{{ data?.headline }}</h3>
      <p v-if="data?.narrative" class="aib__narrative">{{ data.narrative }}</p>

      <ul v-if="risks.length" class="aib__risks">
        <li
          v-for="risk in risks"
          :key="risk.key"
          class="aib__risk"
          :class="[`is-${risk.level}`, { 'is-link': Boolean(risk.link) }]"
          :role="risk.link ? 'button' : undefined"
          :tabindex="risk.link ? 0 : undefined"
          @click="go(risk.link)"
          @keyup.enter="go(risk.link)"
        >
          <span class="aib__risk-level">{{ levelLabel(risk.level) }}</span>
          <span class="aib__risk-label">{{ risk.label }}</span>
          <span class="aib__risk-value">{{ valueText(risk.value, risk.unit) }}</span>
          <span v-if="risk.reason" class="aib__risk-reason">{{ risk.reason }}</span>
        </li>
      </ul>

      <ol v-if="actions.length" class="aib__actions">
        <li
          v-for="(action, index) in actions"
          :key="`${action.key}-${index}`"
          class="aib__action"
          :class="{ 'is-link': Boolean(action.link) }"
          :role="action.link ? 'button' : undefined"
          :tabindex="action.link ? 0 : undefined"
          @click="go(action.link)"
          @keyup.enter="go(action.link)"
        >
          <span class="aib__action-index">{{ index + 1 }}</span>
          <span class="aib__action-text">{{ action.text }}</span>
          <span v-if="action.link" class="aib__action-go" aria-hidden="true">去处理 ›</span>
        </li>
      </ol>

      <footer class="aib__foot">
        <span class="aib__stats">{{ statsLine }}</span>
        <span class="aib__foot-ops">
          <AppButton size="sm" variant="text" @click="emit('open-todos')">全部待办</AppButton>
          <AppButton size="sm" variant="text" @click="emit('print')">打印简报</AppButton>
        </span>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.aib {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-5);
  border: 1px solid var(--line);
  border-radius: 8px;
  background:
    radial-gradient(720px 160px at 92% -30%, rgba(242, 104, 31, 0.18), transparent 72%),
    var(--surface);
}

.aib.is-degraded {
  background:
    radial-gradient(720px 160px at 92% -30%, rgba(224, 161, 0, 0.16), transparent 72%),
    var(--surface);
}

/* ------------------------------------------------------------------ 头部 */
.aib__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
}

.aib__title-wrap {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}

.aib__spark {
  color: var(--brand-500);
  font-size: var(--fs-12);
}

.aib__title {
  margin: 0;
  color: var(--text-1);
  font-size: var(--fs-14);
  font-weight: 600;
  letter-spacing: 0.02em;
}

.aib__badge {
  padding: 1px var(--sp-2);
  border: 1px solid var(--brand-100);
  border-radius: 999px;
  background: var(--brand-50);
  color: var(--brand-ink);
  font-size: var(--fs-10);
  white-space: nowrap;
}

.aib__badge.is-degraded {
  border-color: var(--warn);
  background: var(--warn-soft);
  color: var(--warn);
}

.aib__ops {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-3);
  flex: none;
}

.aib__stamp {
  color: var(--text-3);
  font-size: var(--fs-10);
}

/* ---------------------------------------------------------------- 主体 */
.aib__notice {
  margin: 0;
  padding: var(--sp-2) var(--sp-3);
  border-left: 2px solid var(--warn);
  border-radius: 4px;
  background: var(--warn-soft);
  color: var(--text-2);
  font-size: var(--fs-12);
}

.aib__error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  border-left: 2px solid var(--danger);
  border-radius: 4px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--fs-12);
}

.aib__headline {
  margin: 0;
  color: var(--text-1);
  font-size: var(--fs-20);
  font-weight: 600;
  line-height: 1.35;
}

.aib__narrative {
  margin: 0;
  max-width: 68ch;
  color: var(--text-2);
  font-size: var(--fs-13);
  line-height: 1.7;
}

/* ---------------------------------------------------------------- 风险 */
.aib__risks {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.aib__risk {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--fill-1, rgba(0, 0, 0, 0.02));
  font-size: var(--fs-12);
  transition: border-color var(--dur-fast) var(--ease-standard);
}

.aib__risk.is-link {
  cursor: pointer;
}

.aib__risk.is-link:hover {
  border-color: var(--brand-400);
}

.aib__risk-level {
  padding: 0 var(--sp-1);
  border-radius: 3px;
  font-size: var(--fs-10);
  white-space: nowrap;
}

.aib__risk.is-high .aib__risk-level {
  background: var(--danger-soft);
  color: var(--danger);
}

.aib__risk.is-medium .aib__risk-level {
  background: var(--warn-soft);
  color: var(--warn);
}

.aib__risk.is-low .aib__risk-level {
  background: var(--info-soft);
  color: var(--info);
}

.aib__risk-label {
  color: var(--text-1);
}

.aib__risk-value {
  color: var(--text-1);
  font-family: var(--font-mono);
  font-size: var(--fs-12);
}

.aib__risk-reason {
  color: var(--text-3);
  font-size: var(--fs-10);
  max-width: 34ch;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------------------------------------------------------------- 动作 */
.aib__actions {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.aib__action {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  border-radius: 6px;
  background: var(--brand-soft);
  font-size: var(--fs-13);
}

.aib__action.is-link {
  cursor: pointer;
}

.aib__action.is-link:hover {
  background: var(--brand-100);
}

.aib__action-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  flex: none;
  border-radius: 50%;
  background: var(--brand-500);
  color: var(--text-on-brand);
  font-size: var(--fs-10);
}

.aib__action-text {
  color: var(--text-1);
}

.aib__action-go {
  margin-left: auto;
  flex: none;
  color: var(--link-action);
  font-size: var(--fs-12);
}

/* ---------------------------------------------------------------- 底部 */
.aib__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding-top: var(--sp-2);
  border-top: 1px dashed var(--line);
}

.aib__stats {
  color: var(--text-3);
  font-size: var(--fs-10);
}

.aib__foot-ops {
  display: inline-flex;
  gap: var(--sp-2);
  flex: none;
}

/* -------------------------------------------------------------- 状态 */
.aib__skeleton {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.aib__skeleton-line {
  display: block;
  height: 14px;
  border-radius: 4px;
  background: linear-gradient(
    90deg,
    var(--line) 25%,
    var(--line-strong) 37%,
    var(--line) 63%
  );
  background-size: 400% 100%;
  animation: aib-shimmer var(--dur-skeleton, 1200ms) ease-in-out infinite;
}

@keyframes aib-shimmer {
  0% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0 50%;
  }
}

.aib__empty {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  color: var(--text-3);
  font-size: var(--fs-12);
}

.aib__empty p {
  margin: 0;
}

@media (prefers-reduced-motion: reduce) {
  .aib__skeleton-line {
    animation: none;
  }
}
</style>
