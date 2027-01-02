<template>
  <AppModal :open="open" :title="modalTitle" body-class="ti-rca-body" @close="close">
    <div class="ti-rca">
      <div v-if="loading && !result" class="ti-rca-loading">
        <div class="ti-rca-spinner" aria-hidden="true"></div>
        <b>{{ isPendingStatus ? t('后台正在生成根因分析…') : t('正在获取根因分析…') }}</b>
        <p v-if="isPendingStatus">
          {{ t('后台正在结合车门拧紧知识图谱与失效模式库 / 原因库生成，完成后自动展示；结果会保存到数据库，稍后再次点击可立即查看。') }}
        </p>
        <p v-else>{{ t('正在读取已缓存的根因分析结果…') }}</p>
      </div>

      <div v-else-if="timedOut && !result" class="ti-rca-loading">
        <b>{{ t('后台仍在生成根因分析…') }}</b>
        <p>{{ timeoutMessage }}</p>
        <button class="btn btn-sm btn-primary" type="button" @click="retry">{{ t('重新分析') }}</button>
      </div>

      <div v-else-if="error && !result" class="ti-rca-error">
        <b>{{ t('根因分析生成失败') }}</b>
        <p>{{ error }}</p>
        <button class="btn btn-sm btn-primary" type="button" @click="retry">{{ t('重新分析') }}</button>
      </div>

      <template v-else-if="result">
        <div v-if="result.llmStatus === 'fallback'" class="ti-rca-warning">
          {{ t('大模型调用失败，当前展示基于规则与知识库的兜底结论；可点击“重新分析”重试。') }}
          <span v-if="result.llmError">（{{ result.llmError }}）</span>
        </div>
        <div v-if="refreshing || isPendingStatus" class="ti-rca-refreshing">
          <span class="ti-rca-mini-spinner" aria-hidden="true"></span>
          <span>{{ refreshing ? t('后台正在刷新根因分析，当前展示上次结论…') : t('后台正在生成根因分析，当前展示上次结论…') }}</span>
        </div>
        <div v-if="notice" class="ti-rca-warning">{{ notice }}</div>

        <section class="ti-rca-hero">
          <div class="ti-rca-hero__top">
            <span class="tag" :class="lvlTag(anomaly.level)">{{ anomaly.level || '—' }}</span>
            <span class="tag tag-blue">
              {{ phenomenon.ruleCode || '—' }} {{ phenomenon.ruleName || '' }}
            </span>
            <span class="tag" :class="riskTone(analysis.riskLevel)">
              {{ t('风险等级') }}：{{ analysis.riskLevel || '—' }}
            </span>
            <span class="tag tag-gray">
              {{ t('置信度') }}：{{ rootCause.confidence ?? '—' }}%
            </span>
            <span v-if="statusLabel" class="tag tag-gray">{{ statusLabel }}</span>
            <span class="ti-rca-hero__spacer"></span>
            <span class="ti-rca-hero__meta">{{ result.model || '—' }} · {{ result.generatedAt || '—' }}</span>
          </div>
          <p class="ti-rca-summary">{{ analysis.summary || '—' }}</p>
        </section>

        <section class="ti-rca-section">
          <h4>{{ t('触发信息') }}</h4>
          <div class="ti-rca-grid">
            <div class="ti-rca-card">
              <span class="ti-rca-label">{{ t('触发设备') }}</span>
              <b>{{ device.name || device.serial || '—' }}</b>
              <div class="ti-rca-kv"><span>{{ t('枪号') }}</span><span class="mono">{{ device.serial || '—' }}</span></div>
              <div v-if="device.model" class="ti-rca-kv"><span>{{ t('型号') }}</span><span>{{ device.model }}</span></div>
              <div v-if="device.maxTorque != null" class="ti-rca-kv"><span>{{ t('最大扭矩') }}</span><span>{{ device.maxTorque }} Nm</span></div>
              <div v-if="device.ip" class="ti-rca-kv"><span>{{ t('IP') }}</span><span class="mono">{{ device.ip }}</span></div>
              <div v-if="device.unitName" class="ti-rca-kv"><span>{{ t('单元') }}</span><span>{{ device.unitName }}</span></div>
            </div>

            <div class="ti-rca-card">
              <span class="ti-rca-label">{{ t('触发时间') }}</span>
              <b class="mono">{{ timeInfo.startTs || '—' }} ~ {{ timeInfo.endTs || '—' }}</b>
              <div v-if="timeInfo.windowStart || timeInfo.windowEnd" class="ti-rca-kv">
                <span>{{ t('统计窗口') }}</span>
                <span class="mono">{{ timeInfo.windowStart || '—' }} ~ {{ timeInfo.windowEnd || '—' }}</span>
              </div>
              <div v-if="timeInfo.detectedAt" class="ti-rca-kv">
                <span>{{ t('检测时间') }}</span><span class="mono">{{ timeInfo.detectedAt }}</span>
              </div>
              <div v-if="(timeInfo.jobNos || []).length" class="ti-rca-kv">
                <span>{{ t('涉及 Job') }}</span><span class="mono">{{ (timeInfo.jobNos || []).join(', ') }}</span>
              </div>
            </div>

            <div class="ti-rca-card">
              <span class="ti-rca-label">{{ t('判异现象') }}</span>
              <b>{{ phenomenon.ruleCode || '—' }} {{ phenomenon.ruleName || '' }}</b>
              <div class="ti-rca-kv">
                <span>{{ t('指标') }}</span>
                <span>{{ phenomenon.metricLabel || phenomenon.metric || '—' }}{{ phenomenon.metricUnit ? `（${phenomenon.metricUnit}）` : '' }}</span>
              </div>
              <div class="ti-rca-kv">
                <span>{{ t('实测 / 阈值') }}</span>
                <span class="mono">
                  {{ fmtMetric(phenomenon.value, phenomenon.metricUnit) }} / {{ fmtMetric(phenomenon.threshold, phenomenon.metricUnit) }}
                </span>
              </div>
              <div class="ti-rca-kv"><span>{{ t('判异方向') }}</span><span>{{ phenomenon.direction || '—' }}</span></div>
              <div class="ti-rca-kv"><span>{{ t('判异点数') }}</span><span>{{ phenomenon.pointCount ?? '—' }}</span></div>
            </div>

            <div class="ti-rca-card">
              <span class="ti-rca-label">{{ t('关联工艺') }}</span>
              <div class="ti-rca-kv"><span>{{ t('工序') }}</span><span>{{ namesOf(device.processes) }}</span></div>
              <div class="ti-rca-kv"><span>{{ t('工位') }}</span><span>{{ namesOf(device.stations) }}</span></div>
              <div class="ti-rca-kv"><span>{{ t('拧紧点') }}</span><span>{{ namesOf(device.points) }}</span></div>
              <div class="ti-rca-kv"><span>{{ t('程序') }}</span><span>{{ namesOf(device.programs) }}</span></div>
              <div class="ti-rca-kv"><span>{{ t('工艺参数') }}</span><span>{{ namesOf(device.parameters) }}</span></div>
            </div>
          </div>

          <div class="ti-rca-desc">
            <span class="ti-rca-label">{{ t('现象描述') }}</span>
            <p>{{ trigger.description || '—' }}</p>
            <p v-if="analysis.description" class="ti-rca-desc__ai">{{ analysis.description }}</p>
          </div>
        </section>

        <section class="ti-rca-section">
          <h4>{{ t('根因结论') }}</h4>
          <div class="ti-rca-cause">
            <div class="ti-rca-cause__head">
              <b>{{ rootCause.title || '—' }}</b>
              <span v-if="rootCause.dimension" class="tag" :class="dimTag(rootCause.dimension)">{{ rootCause.dimension }}</span>
              <span class="tag tag-gray">{{ t('置信度 {n}%', { n: rootCause.confidence ?? '—' }) }}</span>
              <span class="tag tag-gray">{{ t('等级：{v}', { v: rootCause.confidenceLabel || '—' }) }}</span>
            </div>
            <div class="ti-rca-field">
              <span class="ti-rca-label">{{ t('触发原因') }}</span>
              <p>{{ rootCause.cause || '—' }}</p>
            </div>
            <div v-if="rootCause.mechanism" class="ti-rca-field">
              <span class="ti-rca-label">{{ t('机理链') }}</span>
              <p>{{ rootCause.mechanism }}</p>
            </div>
            <div class="ti-rca-field">
              <span class="ti-rca-label">{{ t('影响') }}</span>
              <p>{{ analysis.impact || '—' }}</p>
            </div>
            <div v-if="(rootCause.evidence || []).length" class="ti-rca-field">
              <span class="ti-rca-label">{{ t('根因依据') }}</span>
              <ul class="ti-rca-list">
                <li v-for="(item, idx) in rootCause.evidence" :key="idx">{{ item }}</li>
              </ul>
            </div>
          </div>
        </section>

        <section v-if="(analysis.causes || []).length" class="ti-rca-section">
          <h4>{{ t('候选原因') }}</h4>
          <div class="ti-rca-causes">
            <article v-for="(c, idx) in analysis.causes" :key="`${c.rank || idx}-${c.title || idx}`" class="ti-rca-cause-item">
              <div class="ti-rca-cause-item__head">
                <span class="ti-rca-rank">#{{ c.rank || idx + 1 }}</span>
                <b>{{ c.title || c.cause || '—' }}</b>
                <span v-if="c.dimension" class="tag" :class="dimTag(c.dimension)">{{ c.dimension }}</span>
                <span class="tag tag-gray">{{ t('置信度 {n}%', { n: c.confidence ?? '—' }) }}</span>
              </div>
              <p>{{ c.cause || '—' }}</p>
              <div v-if="(c.evidence || []).length" class="ti-rca-chips">
                <span v-for="(item, i) in c.evidence" :key="i" class="ti-rca-chip">{{ item }}</span>
              </div>
              <div v-if="(c.fmIds || []).length" class="ti-rca-fmrefs">
                <span>{{ t('失效模式引用') }}</span>
                <span v-for="fmId in c.fmIds" :key="fmId" class="tag tag-blue mono">{{ fmId }}</span>
              </div>
            </article>
          </div>
        </section>

        <section v-if="(analysis.suggestions || []).length" class="ti-rca-section">
          <h4>{{ t('下一步改进建议') }}</h4>
          <div class="ti-rca-suggestions">
            <article v-for="(s, idx) in analysis.suggestions" :key="`${idx}-${s.title || s.action}`" class="ti-rca-suggestion">
              <div class="ti-rca-suggestion__head">
                <span class="tag" :class="priorityTone(s.priority)">{{ s.priority || 'P1' }}</span>
                <b>{{ s.title || s.action || '—' }}</b>
              </div>
              <p>{{ s.action || '—' }}</p>
              <div class="ti-rca-suggestion__meta">
                <span v-if="s.owner"><i>{{ t('责任方：') }}</i>{{ s.owner }}</span>
                <span v-if="s.timeline"><i>{{ t('建议时限：') }}</i>{{ s.timeline }}</span>
                <span v-if="s.acceptance"><i>{{ t('验收标准：') }}</i>{{ s.acceptance }}</span>
                <span v-if="s.rationale"><i>{{ t('理由：') }}</i>{{ s.rationale }}</span>
              </div>
            </article>
          </div>
        </section>

        <section class="ti-rca-section">
          <h4>{{ t('知识依据') }}</h4>
          <div class="ti-rca-evidence-note">{{ t('来源：车门拧紧知识图谱 + 车门拧紧失效模式库 / 原因库') }}</div>
          <div class="ti-rca-evidence-grid">
            <div class="ti-rca-card">
              <span class="ti-rca-label">{{ t('知识图谱路径') }}</span>
              <div v-if="graphPaths.length" class="ti-rca-paths">
                <div v-for="(path, idx) in graphPaths" :key="idx" class="ti-rca-path">{{ path }}</div>
              </div>
              <div v-else class="ti-rca-empty">{{ t('暂无可用的知识图谱路径') }}</div>
              <div v-if="graphTags.length" class="ti-rca-graph-tags">
                <span v-for="tag in graphTags" :key="tag" class="ti-rca-chip">{{ tag }}</span>
              </div>
            </div>

            <div class="ti-rca-card">
              <span class="ti-rca-label">
                {{ t('匹配失效模式（{n} / {total}）', { n: fmeaRows.length, total: fmea.total ?? 0 }) }}
              </span>
              <div v-if="fmeaRows.length" class="ti-rca-fmea">
                <div v-for="r in fmeaRows" :key="r.fmId || r.mode" class="ti-rca-fmea-row">
                  <div class="ti-rca-fmea-head">
                    <span class="tag tag-blue mono">{{ r.fmId || '—' }}</span>
                    <b>{{ r.mode || '—' }}</b>
                    <span v-if="r.dim" class="tag" :class="dimTag(r.dim)">{{ r.dim }}</span>
                    <span class="tag tag-gray">{{ t('RPN {n}', { n: r.rpn ?? '—' }) }}</span>
                  </div>
                  <div class="ti-rca-fmea-line"><i>{{ t('失效原因：') }}</i>{{ r.cause || '—' }}</div>
                  <div class="ti-rca-fmea-line"><i>{{ t('控制措施：') }}</i>{{ r.control || '—' }}</div>
                  <div v-if="(r.matchReasons || []).length" class="ti-rca-chips">
                    <span v-for="(reason, i) in r.matchReasons" :key="i" class="ti-rca-chip">{{ reason }}</span>
                  </div>
                </div>
              </div>
              <div v-else class="ti-rca-empty">{{ t('失效模式库/原因库暂无匹配记录') }}</div>
            </div>
          </div>

          <div v-if="dataGaps.length" class="ti-rca-gaps">
            <b>{{ t('数据缺口 / 说明') }}</b>
            <ul>
              <li v-for="(gap, idx) in dataGaps" :key="idx">{{ gap }}</li>
            </ul>
          </div>
        </section>

        <div class="ti-rca-footer-note">
          <span>{{ t('模型：{v}', { v: result.model || '—' }) }}</span>
          <span>{{ t('生成时间：{v}', { v: result.generatedAt || '—' }) }}</span>
          <span v-if="result.durationMs != null">{{ t('耗时：{v} ms', { v: result.durationMs }) }}</span>
        </div>
      </template>
    </div>

    <template #footer>
      <button class="btn btn-sm" type="button" @click="close">{{ t('关闭') }}</button>
      <button class="btn btn-sm btn-primary" type="button" :disabled="loading || !payload" @click="retry">
        {{ t('重新分析') }}
      </button>
    </template>
  </AppModal>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import AppModal from '@/components/ui/AppModal.vue';
import { analyzeTighteningRootCause, getTighteningRootCauseAnalysis } from '@/api';
import { dimTag, lvlTag } from '@/utils/format';
import { useLocale } from '@/i18n';

const props = defineProps({
  open: { type: Boolean, default: false },
  payload: { type: Object, default: null },
});
const emit = defineEmits(['close']);
const { t } = useLocale();

const loading = ref(false);
const refreshing = ref(false);
const error = ref('');
const notice = ref('');
const timedOut = ref(false);
const timeoutMessage = ref('');
const result = ref(null);
const viewStatus = ref('');
const currentAnomalyId = ref('');
let seq = 0;
let pollTimer = null;
let pollCount = 0;
const MAX_POLLS = 90;
const POLL_INTERVAL_MS = 2000;

const modalTitle = computed(() => {
  const id = (props.payload && props.payload.anomalyId) || '';
  return id ? `${t('判异根因分析')} · ${id}` : t('判异根因分析');
});

const anomaly = computed(() => (result.value && result.value.anomaly) || {});
const trigger = computed(() => (result.value && result.value.trigger) || {});
const device = computed(() => trigger.value.device || {});
const timeInfo = computed(() => trigger.value.time || {});
const phenomenon = computed(() => trigger.value.phenomenon || {});
const analysis = computed(() => (result.value && result.value.analysis) || {});
const rootCause = computed(() => analysis.value.rootCause || {});
const evidence = computed(() => (result.value && result.value.evidence) || {});
const graph = computed(() => evidence.value.graph || {});
const fmea = computed(() => evidence.value.fmea || {});
const fmeaRows = computed(() => fmea.value.records || []);
const graphPaths = computed(() => graph.value.paths || []);
const graphTags = computed(() => {
  const out = [];
  const push = (prefix, items) => {
    (items || []).forEach((item) => {
      const name = typeof item === 'string' ? item : (item && (item.name || item.key));
      if (name) out.push(`${prefix}：${name}`);
    });
  };
  push(t('工序'), graph.value.processes);
  push(t('拧紧点'), graph.value.points);
  push(t('拧紧程序'), graph.value.programs);
  return out.slice(0, 16);
});
const isPendingStatus = computed(() => ['pending', 'running'].includes(viewStatus.value));
const statusLabel = computed(() => ({
  ready: t('后台缓存结果'),
  pending: t('后台生成中'),
  running: t('后台生成中'),
  failed: t('后台已兜底'),
}[viewStatus.value] || ''));
const dataGaps = computed(() => {
  const out = [];
  const add = (items) => (items || []).forEach((item) => {
    if (item && !out.includes(item)) out.push(item);
  });
  add(evidence.value.dataGaps);
  add(analysis.value.dataGaps);
  return out;
});

function namesOf(items, fallback = '—') {
  const names = (items || []).map((item) => {
    if (typeof item === 'string') return item;
    return item && (item.name || item.key);
  }).filter(Boolean);
  return names.length ? names.join(' / ') : fallback;
}

function fmtMetric(value, unit) {
  if (value == null || value === '') return '—';
  const n = Number(value);
  const text = Number.isFinite(n)
    ? n.toFixed(3).replace(/\.?0+$/, '')
    : String(value);
  return unit ? `${text} ${unit}` : text;
}

function riskTone(level) {
  return { 高: 'tag-red', 中: 'tag-yellow', 低: 'tag-green' }[level] || 'tag-gray';
}

function priorityTone(priority) {
  return { P0: 'tag-red', P1: 'tag-yellow', P2: 'tag-blue' }[priority] || 'tag-gray';
}

function stopPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function schedulePoll(my) {
  stopPoll();
  if (my !== seq || !currentAnomalyId.value) return;
  if (pollCount >= MAX_POLLS) {
    const timeoutMsg = result.value
      ? t('后台仍在生成根因分析，当前展示上次结论；完成后可关闭并再次点击查看。')
      : t('后台仍在生成根因分析，结果会保存到数据库；请稍后再次点击「根因分析」查看。');
    if (result.value) {
      refreshing.value = false;
      loading.value = false;
      notice.value = timeoutMsg;
    } else {
      loading.value = false;
      error.value = '';
      timedOut.value = true;
      timeoutMessage.value = timeoutMsg;
    }
    return;
  }
  pollTimer = setTimeout(() => poll(my), POLL_INTERVAL_MS);
}

function applyView(view, my) {
  if (my !== seq || !view) return;
  viewStatus.value = view.status || '';
  timedOut.value = false;
  timeoutMessage.value = '';
  if (view.anomalyId) currentAnomalyId.value = view.anomalyId;
  if (view.result) {
    result.value = view.result;
    loading.value = false;
    error.value = '';
    if (view.status === 'pending' || view.status === 'running') {
      refreshing.value = true;
      notice.value = '';
      pollCount += 1;
      schedulePoll(my);
    } else {
      refreshing.value = false;
      notice.value = '';
    }
    return;
  }
  if (view.status === 'pending' || view.status === 'running') {
    result.value = null;
    loading.value = true;
    refreshing.value = false;
    error.value = '';
    notice.value = '';
    pollCount += 1;
    schedulePoll(my);
    return;
  }
  loading.value = false;
  refreshing.value = false;
  if (view.status === 'failed') {
    error.value = view.error || t('根因分析生成失败');
  } else if (!result.value) {
    error.value = t('根因分析结果暂不可用');
  }
}

async function poll(my) {
  if (my !== seq) return;
  pollTimer = null;
  const aid = currentAnomalyId.value;
  if (!aid) return;
  try {
    const view = await getTighteningRootCauseAnalysis(aid);
    if (my !== seq) return;
    applyView(view, my);
  } catch (e) {
    if (my !== seq) return;
    if (e && e.status === 404) {
      loading.value = false;
      refreshing.value = false;
      if (!result.value) error.value = e.message || t('根因分析结果暂不可用');
      else notice.value = e.message || t('后台仍在生成根因分析，当前展示上次结论；完成后可关闭并再次点击查看。');
      return;
    }
    // 轮询偶发失败继续重试；到达上限由 schedulePoll 收口为超时提示
    pollCount += 1;
    schedulePoll(my);
  }
}

async function load(force = false) {
  if (!props.payload) return;
  const my = ++seq;
  stopPoll();
  pollCount = 0;
  error.value = '';
  notice.value = '';
  timedOut.value = false;
  timeoutMessage.value = '';
  refreshing.value = false;
  if (!force) {
    result.value = null;
    viewStatus.value = '';
  }
  loading.value = !result.value;
  currentAnomalyId.value = props.payload.anomalyId || '';
  try {
    const body = force ? { ...props.payload, force: true } : props.payload;
    const view = await analyzeTighteningRootCause(body);
    if (my !== seq) return;
    applyView(view, my);
  } catch (e) {
    if (my !== seq) return;
    loading.value = false;
    refreshing.value = false;
    if (!result.value) error.value = (e && e.message) ? e.message : String(e);
    else notice.value = (e && e.message) ? e.message : String(e);
  }
}

function retry() {
  load(true);
}

function close() {
  seq += 1;
  stopPoll();
  loading.value = false;
  refreshing.value = false;
  emit('close');
}

watch(
  () => [props.open, props.payload],
  ([open]) => {
    if (open && props.payload) load(false);
    else if (!open) {
      seq += 1;
      stopPoll();
      loading.value = false;
      refreshing.value = false;
    }
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  seq += 1;
  stopPoll();
});
</script>

<style scoped>
.ti-rca { display: flex; flex-direction: column; gap: 14px; }
:deep(.modal:has(.ti-rca-body)) { width: min(1120px, 96vw); max-width: 1120px; }

.ti-rca-loading {
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  padding: 54px 20px; text-align: center; color: var(--c-text-2);
}
.ti-rca-loading b { font-size: var(--fs-h3); color: var(--c-text-1); }
.ti-rca-loading p { margin: 0; max-width: 560px; font-size: var(--fs-sm); line-height: 1.65; color: var(--c-text-3); }
.ti-rca-spinner {
  width: 30px; height: 30px; border-radius: 50%;
  border: 3px solid var(--c-primary-20); border-top-color: var(--c-primary);
  animation: ti-rca-spin 0.8s linear infinite;
}
@keyframes ti-rca-spin { to { transform: rotate(360deg); } }
.ti-rca-refreshing {
  display: flex; align-items: center; gap: 8px;
  padding: 8px 11px; border-radius: var(--r-sm);
  background: var(--c-primary-050); color: var(--c-text-2);
  font-size: var(--fs-sm);
}
.ti-rca-mini-spinner {
  width: 14px; height: 14px; border-radius: 50%; flex-shrink: 0;
  border: 2px solid var(--c-primary-20); border-top-color: var(--c-primary);
  animation: ti-rca-spin 0.8s linear infinite;
}
.ti-rca-error {
  display: flex; flex-direction: column; align-items: flex-start; gap: 8px;
  padding: 18px; border-radius: var(--r-md); background: var(--c-danger-bg); color: var(--c-danger);
}
.ti-rca-error p { margin: 0; white-space: pre-wrap; word-break: break-word; font-size: var(--fs-sm); }
.ti-rca-warning {
  padding: 9px 11px; border-radius: var(--r-sm); background: var(--c-warning-bg);
  color: var(--c-text-2); border-left: 3px solid var(--c-warning);
  font-size: var(--fs-sm); line-height: 1.55;
}
.ti-rca-hero {
  padding: 14px 16px; border: 1px solid var(--c-primary-20); border-radius: var(--r-md);
  background: var(--c-primary-050);
}
.ti-rca-hero__top { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.ti-rca-hero__spacer { flex: 1; }
.ti-rca-hero__meta { font-size: var(--fs-xs); color: var(--c-text-3); }
.ti-rca-summary {
  margin: 10px 0 0; font-size: var(--fs-body); line-height: 1.7; color: var(--c-text-1);
  font-weight: 600;
}
.ti-rca-section {
  border: 1px solid var(--c-line); border-radius: var(--r-md); padding: 14px 16px;
  display: flex; flex-direction: column; gap: 10px;
}
.ti-rca-section h4 {
  margin: 0; font-size: var(--fs-body); font-weight: 700; color: var(--c-text-1);
  padding-left: 9px; border-left: 3px solid var(--c-primary);
}
.ti-rca-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.ti-rca-card {
  border: 1px solid var(--c-line); border-radius: var(--r-sm);
  background: var(--c-bg-fill); padding: 10px 11px;
  display: flex; flex-direction: column; gap: 5px; min-width: 0;
}
.ti-rca-card > b { font-size: var(--fs-body); color: var(--c-text-1); word-break: break-word; }
.ti-rca-label {
  font-size: var(--fs-xs); color: var(--c-text-3); font-weight: 700;
  letter-spacing: 0.02em;
}
.ti-rca-kv {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 10px;
  font-size: var(--fs-sm); line-height: 1.5;
}
.ti-rca-kv > span:first-child { color: var(--c-text-3); flex-shrink: 0; }
.ti-rca-kv > span:last-child { color: var(--c-text-2); text-align: right; word-break: break-word; }
.ti-rca-desc {
  border-left: 3px solid var(--c-primary); border-radius: 0 var(--r-sm) var(--r-sm) 0;
  background: var(--c-primary-050); padding: 10px 12px;
  display: flex; flex-direction: column; gap: 5px;
}
.ti-rca-desc p { margin: 0; font-size: var(--fs-sm); line-height: 1.65; color: var(--c-text-1); }
.ti-rca-desc__ai { color: var(--c-text-2) !important; border-top: 1px dashed var(--c-line); padding-top: 7px; }
.ti-rca-cause { display: flex; flex-direction: column; gap: 9px; }
.ti-rca-cause__head {
  display: flex; flex-wrap: wrap; align-items: center; gap: 7px;
  padding-bottom: 8px; border-bottom: 1px dashed var(--c-line);
}
.ti-rca-cause__head b { font-size: var(--fs-h3); color: var(--c-text-1); }
.ti-rca-field { display: flex; flex-direction: column; gap: 4px; }
.ti-rca-field p { margin: 0; font-size: var(--fs-sm); line-height: 1.7; color: var(--c-text-1); white-space: pre-wrap; word-break: break-word; }
.ti-rca-list { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; }
.ti-rca-list li { font-size: var(--fs-sm); line-height: 1.6; color: var(--c-text-2); }
.ti-rca-causes, .ti-rca-suggestions { display: flex; flex-direction: column; gap: 9px; }
.ti-rca-cause-item, .ti-rca-suggestion {
  border: 1px solid var(--c-line); border-radius: var(--r-sm);
  padding: 10px 11px; background: var(--c-bg-fill);
  display: flex; flex-direction: column; gap: 6px;
}
.ti-rca-cause-item__head, .ti-rca-suggestion__head {
  display: flex; flex-wrap: wrap; align-items: center; gap: 7px;
}
.ti-rca-cause-item__head b, .ti-rca-suggestion__head b { font-size: var(--fs-sm); color: var(--c-text-1); }
.ti-rca-rank {
  font-family: var(--font-num); font-weight: 700; color: var(--c-primary);
  font-size: var(--fs-sm);
}
.ti-rca-cause-item p, .ti-rca-suggestion p {
  margin: 0; font-size: var(--fs-sm); line-height: 1.65; color: var(--c-text-2);
  white-space: pre-wrap; word-break: break-word;
}
.ti-rca-suggestion__meta {
  display: flex; flex-wrap: wrap; gap: 6px 14px;
  font-size: var(--fs-xs); line-height: 1.55; color: var(--c-text-2);
}
.ti-rca-suggestion__meta i, .ti-rca-fmea-line i { font-style: normal; color: var(--c-text-3); font-weight: 700; }
.ti-rca-chips { display: flex; flex-wrap: wrap; gap: 5px; }
.ti-rca-chip {
  font-size: var(--fs-xs); line-height: 1.5; padding: 2px 7px; border-radius: 999px;
  background: var(--c-bg); border: 1px solid var(--c-line); color: var(--c-text-2);
  word-break: break-word;
}
.ti-rca-fmrefs { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: var(--fs-xs); color: var(--c-text-3); }
.ti-rca-evidence-note { font-size: var(--fs-xs); color: var(--c-text-3); }
.ti-rca-evidence-grid { display: grid; grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.1fr); gap: 10px; }
.ti-rca-paths { display: flex; flex-direction: column; gap: 5px; }
.ti-rca-path {
  font-size: var(--fs-sm); line-height: 1.55; color: var(--c-text-2);
  padding: 6px 8px; border-radius: var(--r-sm); background: var(--c-bg);
  border: 1px solid var(--c-line); word-break: break-word;
}
.ti-rca-graph-tags { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 2px; }
.ti-rca-fmea { display: flex; flex-direction: column; gap: 8px; max-height: 320px; overflow: auto; }
.ti-rca-fmea-row {
  border: 1px solid var(--c-line); border-radius: var(--r-sm); background: var(--c-bg);
  padding: 8px 9px; display: flex; flex-direction: column; gap: 4px;
}
.ti-rca-fmea-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.ti-rca-fmea-head b { font-size: var(--fs-sm); color: var(--c-text-1); }
.ti-rca-fmea-line { font-size: var(--fs-sm); line-height: 1.55; color: var(--c-text-2); word-break: break-word; }
.ti-rca-empty { color: var(--c-text-3); font-size: var(--fs-sm); padding: 8px 0; }
.ti-rca-gaps {
  padding: 9px 11px; border-radius: var(--r-sm); background: var(--c-warning-bg);
  color: var(--c-text-2); font-size: var(--fs-sm); line-height: 1.6;
}
.ti-rca-gaps b { display: block; margin-bottom: 4px; color: var(--c-text-1); }
.ti-rca-gaps ul { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 3px; }
.ti-rca-footer-note {
  display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: var(--fs-xs);
  color: var(--c-text-3); padding-top: 2px;
}

@media (max-width: 860px) {
  .ti-rca-grid, .ti-rca-evidence-grid { grid-template-columns: 1fr; }
}
</style>
