<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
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
  error: { type: String, default: '' },
});
const emit = defineEmits(['close', 'locate', 'retry']);
const { t, lang } = useLocale();

const panel = ref(null);
const copied = ref(false);
let previousFocus = null;
let bodyOverflow = '';
let copyTimer = 0;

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
const paramName = computed(() => {
  const e = props.event || {};
  return e.param ? t(paramLabel(e.param)) : '—';
});
const ruleName = computed(() => {
  const e = props.event || {};
  if (props.rule && props.rule.name) return t(props.rule.name);
  return e.ruleName ? t(e.ruleName) : (e.ruleCode || '—');
});
const titleOf = computed(() => {
  const e = props.event || {};
  return [e.deviceCode || e.entity, e.param ? t(paramLabel(e.param)) : '', e.ruleName ? t(e.ruleName) : '']
    .filter(Boolean).join(' · ');
});

function focusables() {
  if (!panel.value) return [];
  return Array.from(panel.value.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  )).filter((el) => el.getClientRects().length > 0);
}

function onPanelKeydown(event) {
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    emit('close');
    return;
  }
  if (event.key !== 'Tab') return;
  const nodes = focusables();
  if (!nodes.length) {
    event.preventDefault();
    panel.value && panel.value.focus();
    return;
  }
  const first = nodes[0];
  const last = nodes[nodes.length - 1];
  if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.value)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function restoreFocus() {
  if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
  previousFocus = null;
}

watch(() => props.open, async (open) => {
  if (open) {
    previousFocus = document.activeElement;
    bodyOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    copied.value = false;
    await nextTick();
    if (panel.value) panel.value.focus();
  } else {
    if (bodyOverflow !== '' || document.body.style.overflow === 'hidden') {
      document.body.style.overflow = bodyOverflow;
      bodyOverflow = '';
    }
    restoreFocus();
  }
});

onBeforeUnmount(() => {
  window.clearTimeout(copyTimer);
  if (props.open) {
    document.body.style.overflow = bodyOverflow;
    restoreFocus();
  }
});

async function copySummary() {
  const e = props.event || {};
  const lines = [
    titleOf.value,
    `${t('设备')}: ${e.deviceCode || e.entity || '—'}`,
    `${t('测点')}: ${paramName.value}`,
    `${t('峰值')}: ${fmtNum(e.peak)} ${e.unit || ''}`,
    `${t('阈值')}: ${e.threshold == null ? '—' : `${e.threshold} ${e.unit || ''}`}`,
    `${t('开始')}: ${fmtClock(e.startMs)}`,
    `${t('最近命中')}: ${fmtClock(e.endMs)}`,
  ];
  const text = lines.join('\n');
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      copied.value = true;
      window.clearTimeout(copyTimer);
      copyTimer = window.setTimeout(() => { copied.value = false; }, 1800);
    }
  } catch (err) {
    /* 剪贴板不可用时忽略 */
  }
}

function downloadSamples() {
  if (!samples.value.length) return;
  const rows = [['time', 'value']];
  for (const s of samples.value) rows.push([fmtClock(s.tsMs), s.value]);
  const csv = rows.map((r) => r.map((v) => `"${String(v == null ? '' : v).replace(/"/g, '""')}"`).join(',')).join('\n');
  try {
    const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const e = props.event || {};
    const a = document.createElement('a');
    a.href = url;
    a.download = `tsa-evidence-${e.deviceCode || e.entity || 'device'}-${e.param || 'param'}-${fmtClock(e.startMs).replace(/[^0-9]/g, '')}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } catch (err) {
    /* 下载失败忽略 */
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open && event" class="tsa-mask" @click.self="emit('close')">
      <aside
        ref="panel"
        class="tsa-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="tsa-drawer-title"
        tabindex="-1"
        @keydown="onPanelKeydown"
      >
        <header class="tsa-drawer__head">
          <div>
            <div class="tsa-eyebrow">{{ t('事件证据') }} · {{ event.origin === 'slow' ? t('历史段') : t('实时事件') }}</div>
            <h3 id="tsa-drawer-title">{{ titleOf }}</h3>
          </div>
          <button type="button" class="tsa-icon-btn" :aria-label="t('关闭')" @click="emit('close')">✕</button>
        </header>

        <div class="tsa-drawer__tags">
          <span class="tsa-tag" :class="`is-${levelClass(event.level)}`">{{ t(event.level) }}</span>
          <span class="tsa-tag is-muted">{{ ruleName }}</span>
          <span class="tsa-tag is-muted">{{ event.status === 'ongoing' ? t('活跃') : t('已闭环') }}</span>
        </div>

        <dl class="tsa-detail-grid">
          <div><dt>{{ t('设备') }}</dt><dd>{{ event.deviceCode || event.entity }}</dd></div>
          <div>
            <dt>{{ t('测点') }}</dt>
            <dd>{{ paramName }} <small class="tsa-param-code">{{ event.param }}</small></dd>
          </div>
          <div><dt>{{ t('峰值') }}</dt><dd>{{ fmtNum(event.peak) }} {{ event.unit || '' }}</dd></div>
          <div><dt>{{ t('阈值') }}</dt><dd>{{ event.threshold == null ? '—' : `${event.threshold} ${event.unit || ''}` }}</dd></div>
          <div><dt>{{ t('开始') }}</dt><dd>{{ fmtClock(event.startMs) }}</dd></div>
          <div><dt>{{ t('最近命中') }}</dt><dd>{{ fmtClock(event.endMs) }}</dd></div>
        </dl>

        <p v-if="event.detail" class="tsa-drawer__detail">{{ event.detail }}</p>

        <section class="tsa-drawer__section">
          <div class="tsa-drawer__label">
            <span>{{ t('事件区间读数') }}</span>
            <em v-if="loading">{{ t('加载中…') }}</em>
          </div>
          <div v-if="loading" class="tsa-drawer__skeleton" aria-hidden="true">
            <span v-for="n in 4" :key="n" />
          </div>
          <div v-else-if="error" class="tsa-drawer__error" role="alert">
            <span>{{ t('证据加载失败') }}：{{ error }}</span>
            <button type="button" class="btn btn-sm" @click="emit('retry')">{{ t('重试') }}</button>
          </div>
          <template v-else-if="samples.length">
            <svg class="tsa-evidence" viewBox="0 0 460 110" preserveAspectRatio="none" role="img" :aria-label="t('事件区间读数')">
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
              <span>{{ t('最小') }} {{ fmtNum(stats.min) }} {{ event.unit || '' }}</span>
              <span>{{ t('均值') }} {{ fmtNum(stats.mean) }} {{ event.unit || '' }}</span>
              <span>{{ t('最大') }} {{ fmtNum(stats.max) }} {{ event.unit || '' }}</span>
            </div>
          </template>
          <div v-else class="tsa-empty tsa-empty--sm">{{ t('暂无原始读数') }}</div>
        </section>

        <section class="tsa-drawer__section">
          <div class="tsa-drawer__label"><span>{{ t('规则') }}</span></div>
          <div class="tsa-rule-line">
            <b>{{ ruleName }}</b>
            <template v-if="lang === 'zh-CN'">
              <span>{{ rule ? rule.detector : '—' }}</span>
              <span>{{ rule ? rule.algorithm : '—' }}</span>
            </template>
            <span v-else>{{ t('阈值规则由服务端规则字典配置') }}</span>
          </div>
        </section>

        <section class="tsa-drawer__section">
          <div class="tsa-drawer__label"><span>{{ t('处置建议') }}</span><em>{{ t('规则建议，非自动工单') }}</em></div>
          <ul class="tsa-advice">
            <li v-for="(a, i) in advice" :key="i">{{ a }}</li>
          </ul>
        </section>

        <footer class="tsa-drawer__actions">
          <button type="button" class="btn btn-sm" @click="emit('locate', event)">{{ t('在时间轴定位') }}</button>
          <button type="button" class="btn btn-sm" @click="copySummary">{{ copied ? t('已复制') : t('复制摘要') }}</button>
          <button type="button" class="btn btn-sm" :disabled="!samples.length" @click="downloadSamples">{{ t('下载读数 CSV') }}</button>
        </footer>
      </aside>
    </div>
  </Teleport>
</template>
