<script setup lang="ts">
/**
 * 生产简报打印版。
 *
 * 原来「打印简报」直接 `window.print()`，打出来的是整个深色驾驶舱——侧栏、标签页、
 * 折叠按钮全在纸面上，而且深底大量耗墨。这里改成一张独立的 A4 版式：
 * 只保留简报正文（结论、风险、建议、稳定指标），白底黑字，页脚标注生成来源。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, watch } from 'vue'

import type { AiBriefing } from '@/services/aiApi'

const props = defineProps<{
  open: boolean
  briefing: AiBriefing | null
  scopeLabel?: string
  factoryName?: string
}>()

const emit = defineEmits<{ close: [] }>()

const factory = computed(() => props.factoryName || '草莓工业示范工厂')
const risks = computed(() => props.briefing?.risks ?? [])
const actions = computed(() => props.briefing?.actions ?? [])
const stable = computed(() => props.briefing?.stable ?? [])

/** 生成时间只显示到分钟，纸上不需要毫秒与毫秒级耗时。 */
const generated = computed(() => {
  const raw = props.briefing?.generatedAt ?? ''
  if (!raw) return ''
  const text = String(raw).replace(' ', 'T')
  const [day = '', clock = ''] = text.split('T')
  return `${day} ${clock.slice(0, 5)}`.trim()
})

const source = computed(() => {
  const data = props.briefing
  if (!data) return ''
  if (data.degraded) return `规则模板${data.degradeReason ? `（${data.degradeReason}）` : ''}`
  return data.model || '大模型'
})

function close(): void {
  emit('close')
}

function doPrint(): void {
  window.print()
}

function onAfterPrint(): void {
  close()
}

watch(
  () => props.open,
  async (open) => {
    if (!open) return
    // 等版式渲染完再唤起打印，否则 Chrome 会打出空白页
    await nextTick()
    window.setTimeout(doPrint, 60)
  },
)

onMounted(() => window.addEventListener('afterprint', onAfterPrint))
onBeforeUnmount(() => window.removeEventListener('afterprint', onAfterPrint))
</script>

<template>
  <div v-if="open" class="briefing-print" data-testid="briefing-print">
    <div class="briefing-print__ops">
      <button type="button" @click="doPrint">打印</button>
      <button type="button" @click="close">关闭</button>
    </div>

    <article class="bp">
      <header class="bp__head">
        <div>
          <h1>{{ factory }} · 生产简报</h1>
          <p class="bp__sub">
            {{ briefing?.date || '—' }}
            <template v-if="scopeLabel"> · 统计口径：{{ scopeLabel }}</template>
          </p>
        </div>
        <div class="bp__stamp">
          <span v-if="briefing?.degraded">降级生成</span>
          <span v-else>AI 生成</span>
        </div>
      </header>

      <section v-if="briefing" class="bp__lead">
        <h2>{{ briefing.headline }}</h2>
        <p>{{ briefing.narrative }}</p>
      </section>
      <p v-else class="bp__empty">今日简报尚未生成，无法打印。</p>

      <section v-if="risks.length" class="bp__block">
        <h3>需要关注</h3>
        <ol>
          <li v-for="risk in risks" :key="risk.key">
            <strong>{{ risk.label }}</strong>
            <span class="bp__val">
              {{ risk.value ?? '—' }}<template v-if="risk.unit">{{ risk.unit }}</template>
            </span>
            <em class="bp__lv" :class="`is-${risk.level}`">{{ risk.level === 'high' ? '高' : risk.level === 'medium' ? '中' : '低' }}</em>
            <p>{{ risk.reason }}</p>
          </li>
        </ol>
      </section>

      <section v-if="actions.length" class="bp__block">
        <h3>建议动作</h3>
        <ul>
          <li v-for="(action, index) in actions" :key="index">{{ action.text }}</li>
        </ul>
      </section>

      <section v-if="stable.length" class="bp__block">
        <h3>运行平稳</h3>
        <ul class="bp__stable">
          <li v-for="item in stable" :key="item.key">
            {{ item.label }}
            <b>{{ item.value ?? '—' }}</b>
            <template v-if="item.unit">{{ item.unit }}</template>
          </li>
        </ul>
      </section>

      <footer class="bp__foot">
        <span>生成于 {{ generated || '—' }}</span>
        <span>来源：{{ source || '—' }}</span>
        <span v-if="briefing?.cached">（当日快照复用）</span>
      </footer>
    </article>
  </div>
</template>

<style scoped>
.briefing-print {
  position: fixed;
  z-index: 90;
  inset: 0;
  overflow: auto;
  padding: 24px 16px 48px;
  background: var(--surface, #fff);
}

.briefing-print__ops {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  max-width: 820px;
  margin: 0 auto 16px;
}

.briefing-print__ops button {
  min-height: 34px;
  padding: 0 16px;
  border: 1px solid var(--line-strong, #d8d2cd);
  border-radius: 8px;
  background: var(--surface, #fff);
  color: var(--text-1, #211c19);
  font-size: 13px;
  cursor: pointer;
}

.bp {
  max-width: 820px;
  margin: 0 auto;
  color: #211c19;
  font-size: 13px;
  line-height: 1.7;
}

.bp__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 12px;
  border-bottom: 2px solid #211c19;
}

.bp__head h1 {
  margin: 0;
  font-size: 20px;
}

.bp__sub {
  margin: 4px 0 0;
  color: #5b5551;
  font-size: 12px;
}

.bp__stamp {
  padding: 2px 10px;
  border: 1px solid #d9540f;
  border-radius: 999px;
  color: #a33c08;
  font-size: 12px;
  white-space: nowrap;
}

.bp__lead {
  margin-top: 16px;
}

.bp__lead h2 {
  margin: 0 0 6px;
  font-size: 16px;
  line-height: 1.5;
}

.bp__lead p {
  margin: 0;
  white-space: pre-line;
}

.bp__block {
  margin-top: 18px;
  break-inside: avoid;
}

.bp__block h3 {
  margin: 0 0 8px;
  padding-left: 8px;
  border-left: 3px solid #f2681f;
  font-size: 14px;
}

.bp__block ol,
.bp__block ul {
  margin: 0;
  padding-left: 18px;
}

.bp__block li {
  margin-bottom: 8px;
}

.bp__block li p {
  margin: 2px 0 0;
  color: #5b5551;
  font-size: 12px;
}

.bp__val {
  margin-left: 8px;
  font-weight: 700;
}

.bp__lv {
  margin-left: 8px;
  padding: 0 6px;
  border-radius: 4px;
  font-size: 11px;
  font-style: normal;
}

.bp__lv.is-high {
  background: #fdeceb;
  color: #b42318;
}

.bp__lv.is-medium {
  background: #fef3e2;
  color: #a15c07;
}

.bp__lv.is-low {
  background: #eef2f6;
  color: #475467;
}

.bp__stable {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 4px 24px;
  padding-left: 0;
  list-style: none;
}

.bp__stable b {
  margin-left: 6px;
}

.bp__empty {
  margin-top: 16px;
  color: #5b5551;
}

.bp__foot {
  display: flex;
  gap: 16px;
  margin-top: 24px;
  padding-top: 8px;
  border-top: 1px solid #d8d2cd;
  color: #5b5551;
  font-size: 11px;
}
</style>

<style>
/* 打印时只留简报正文：`visibility` 方案保留布局，避免纸面重排错位 */
@media print {
  @page {
    size: A4;
    margin: 14mm;
  }

  body * {
    visibility: hidden !important;
    background: transparent !important;
  }

  .briefing-print,
  .briefing-print * {
    visibility: visible !important;
  }

  .briefing-print {
    position: absolute !important;
    inset: 0 !important;
    padding: 0 !important;
    overflow: visible !important;
    background: #fff !important;
  }

  .briefing-print__ops {
    display: none !important;
  }

  .briefing-print .bp,
  .briefing-print .bp * {
    color: #211c19 !important;
  }
}
</style>
