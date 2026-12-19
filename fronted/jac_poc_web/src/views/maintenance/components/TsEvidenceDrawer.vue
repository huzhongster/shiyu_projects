<script setup>
import { computed } from 'vue';
import { useLocale } from '@/i18n';
import { fmtClock, levelClass } from '@/utils/tsEvents';
import { PARAM_META, sparkAreaPath, sparkPath } from '@/utils/tsChart';
import { fmtNum } from '@/utils/format';

const props = defineProps({
  open: { type: Boolean, default: false },
  event: { type: Object, default: null },
  evidence: { type: Object, default: null },
  rule: { type: Object, default: null },
  loading: { type: Boolean, default: false },
});
const emit = defineEmits(['close']);
const { t, lang } = useLocale();

const samples = computed(() => (props.evidence && props.evidence.samples) || []);
const values = computed(() => samples.value.map((s) => s.value));
const line = computed(() => sparkPath(values.value, 460, 96, 6));
const area = computed(() => sparkAreaPath(values.value, 460, 96, 6));
const span = computed(() => {
  const rows = samples.value;
  if (!rows.length) return { first: 0, last: 0 };
  return { first: Number(rows[0].tsMs), last: Number(rows[rows.length - 1].tsMs) };
});
const xOf = (ms) => {
  const { first, last } = span.value;
  if (!last || last <= first) return 0;
  return 6 + ((Math.min(Math.max(ms, first), last) - first) / (last - first)) * 448;
};
const band = computed(() => {
  if (!props.event || !samples.value.length) return null;
  const x1 = xOf(props.event.startMs);
  const x2 = xOf(props.event.endMs);
  return { x: x1, w: Math.max(3, x2 - x1) };
});

const advice = computed(() => {
  const e = props.event || {};
  const out = [];
  if (e.level === '红灯') out.push(t('立即降载或停机检查，核对现场工况与阈值，2 小时内复核。'));
  else if (e.level === '判异') out.push(t('通知工艺/设备工程师，联查同工段关联测点，安排点检。'));
  else out.push(t('纳入观察，关注该测点是否连续 3 个窗口持续异常。'));
  if (e.ruleCode === 'TS-DRIFT') out.push(t('漂移类事件优先检查润滑、负载与冷却状态，并复核基线窗口。'));
  if (e.ruleCode === 'TS-LIMIT-HIGH' || e.ruleCode === 'TS-LIMIT-LOW') out.push(t('越限需结合工艺参数确认是否为真实工况，避免误派工单。'));
  if (e.ruleCode === 'TS-OUTLIER') out.push(t('野值先排查传感器接线、采样抖动与通讯丢包。'));
  if (e.ruleCode === 'TS-JITTER' || e.ruleCode === 'TS-JITTER-ABN') out.push(t('抖动关注执行机构与轴承状态，必要时做振动频谱复核。'));
  return out;
});

const stats = computed(() => (props.evidence && props.evidence.stats) || {});

const paramLabel = (param) => (PARAM_META.find((m) => m.param === param) || {}).label || param;
const titleOf = computed(() => {
  const e = props.event || {};
  return [e.deviceCode || e.entity, t(paramLabel(e.param)), e.ruleName ? t(e.ruleName) : '']
    .filter(Boolean).join(' · ');
});
</script>

<template>
  <Teleport to="body">
    <div v-if="open && event" class="tsa-mask" @click.self="emit('close')">
      <aside class="tsa-drawer" role="dialog" aria-modal="true" aria-label="事件证据">
        <header class="tsa-drawer__head">
          <div>
            <div class="tsa-eyebrow">{{ t('事件证据') }} · {{ event.origin === 'slow' ? t('历史段') : t('实时事件') }}</div>
            <h3>{{ titleOf }}</h3>
          </div>
          <button type="button" class="tsa-icon-btn" :aria-label="t('关闭')" @click="emit('close')">✕</button>
        </header>

        <div class="tsa-drawer__tags">
          <span class="tsa-tag" :class="`is-${levelClass(event.level)}`">{{ t(event.level) }}</span>
          <span class="tsa-tag is-muted">{{ event.ruleName || event.ruleCode }}</span>
          <span class="tsa-tag is-muted">{{ event.status === 'ongoing' ? t('活跃') : t('已闭环') }}</span>
        </div>

        <dl class="tsa-detail-grid">
          <div><dt>{{ t('设备') }}</dt><dd>{{ event.deviceCode || event.entity }}</dd></div>
          <div><dt>{{ t('测点') }}</dt><dd>{{ event.param }}</dd></div>
          <div><dt>{{ t('峰值') }}</dt><dd>{{ fmtNum(event.peak) }} {{ event.unit || '' }}</dd></div>
          <div><dt>{{ t('阈值') }}</dt><dd>{{ event.threshold == null ? '—' : `${event.threshold} ${event.unit || ''}` }}</dd></div>
          <div><dt>{{ t('开始') }}</dt><dd>{{ fmtClock(event.startMs) }}</dd></div>
          <div><dt>{{ t('最近命中') }}</dt><dd>{{ fmtClock(event.endMs) }}</dd></div>
        </dl>

        <p v-if="lang === 'zh-CN' && event.detail" class="tsa-drawer__detail">{{ event.detail }}</p>

        <section class="tsa-drawer__section">
          <div class="tsa-drawer__label">
            <span>{{ t('事件区间读数') }}</span>
            <em v-if="loading">{{ t('加载中…') }}</em>
          </div>
          <div v-if="!samples.length" class="tsa-empty tsa-empty--sm">{{ t('暂无原始读数') }}</div>
          <svg v-else class="tsa-evidence" viewBox="0 0 460 110" preserveAspectRatio="none" role="img">
            <defs>
              <linearGradient id="tsaEvidenceFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="rgba(82,119,158,0.28)" />
                <stop offset="100%" stop-color="rgba(82,119,158,0.02)" />
              </linearGradient>
            </defs>
            <rect v-if="band" :x="band.x" y="6" :width="band.w" height="90" fill="rgba(204,0,12,0.10)" rx="2" />
            <path :d="area" fill="url(#tsaEvidenceFill)" />
            <path :d="line" fill="none" stroke="#52779E" stroke-width="1.6" />
          </svg>
          <div class="tsa-evidence__stats">
            <span>n {{ stats.n || samples.length }}</span>
            <span>min {{ fmtNum(stats.min) }}</span>
            <span>mean {{ fmtNum(stats.mean) }}</span>
            <span>max {{ fmtNum(stats.max) }}</span>
          </div>
        </section>

        <section class="tsa-drawer__section">
          <div class="tsa-drawer__label"><span>{{ t('规则') }}</span></div>
          <div class="tsa-rule-line">
            <b>{{ rule ? rule.name : event.ruleName || event.ruleCode }}</b>
            <span>{{ rule ? rule.detector : '—' }}</span>
            <span>{{ rule ? rule.algorithm : '—' }}</span>
          </div>
        </section>

        <section class="tsa-drawer__section">
          <div class="tsa-drawer__label"><span>{{ t('处置建议') }}</span><em>{{ t('规则建议，非自动工单') }}</em></div>
          <ul class="tsa-advice">
            <li v-for="(a, i) in advice" :key="i">{{ a }}</li>
          </ul>
        </section>
      </aside>
    </div>
  </Teleport>
</template>
