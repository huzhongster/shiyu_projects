<template>
  <div class="tightening-rootcause-page">
    <section v-if="alertData || caseData" class="panel rc-link-panel">
      <div class="panel-title panel-title--bar">
        <span>{{ t('异常与根因关联') }}</span>
        <span v-if="selectedCorr" class="tag tag-blue mono">{{ selectedCorr }}</span>
      </div>

      <div v-if="alertData" class="rc-link-anomaly">
        <div class="rc-link-row">
          <span class="tag" :class="lvlTag(alertData.level)">{{ alertData.level }}</span>
          <b class="mono">{{ alertData.anomalyId }}</b>
          <span>{{ alertData.serial }} · {{ alertData.metric }} · {{ alertData.ruleCode }} {{ alertData.ruleName }}</span>
        </div>
        <div class="rc-link-meta">
          <span>{{ t('异常时段') }} {{ alertData.startTs }} ~ {{ alertData.endTs }}</span>
          <span>{{ t('实测 / 阈值') }} {{ alertData.peakValue ?? '—' }} / {{ alertData.threshold ?? '—' }}</span>
          <span v-if="alertData.ticketNo">{{ t('预警工单') }} {{ alertData.ticketNo }}</span>
        </div>
      </div>

      <div v-if="caseData && caseData.case" class="rc-link-case">
        <div class="rc-link-case-head">
          <div>
            <div class="rc-link-case-title">{{ caseData.case.title }}</div>
            <div class="rc-link-meta">
              <span>{{ caseData.case.caseId }}</span>
              <span v-if="caseData.case.legacyId">{{ t('原编号') }} {{ caseData.case.legacyId }}</span>
              <span>{{ caseData.case.layer }}</span>
              <span>{{ caseData.case.status }}</span>
            </div>
          </div>
          <button class="btn btn-sm" type="button" @click="scrollToCase">{{ t('定位报告条目') }}</button>
        </div>
        <p class="rc-link-summary">{{ caseData.case.summary }}</p>
        <div v-if="links.length" class="rc-link-list">
          <div v-for="link in links" :key="link.corrId" class="rc-link-item">
            <span class="mono">{{ link.corrId }}</span>
            <span>{{ link.anomalyId }}</span>
            <span class="tag" :class="relationTag(link.relation)">{{ relationLabel(link.relation) }}</span>
            <span class="rc-link-reason">{{ link.reason || '—' }}</span>
            <template v-if="link.relation === 'suggested'">
              <button class="btn btn-sm btn-primary" type="button" @click="setRelation(link, 'confirmed')">{{ t('确认关联') }}</button>
              <button class="btn btn-sm" type="button" @click="setRelation(link, 'rejected')">{{ t('排除') }}</button>
            </template>
          </div>
        </div>
        <div v-else class="rc-link-empty">{{ t('暂无关联异常') }}</div>
        <div v-if="caseData.anomalies && caseData.anomalies.length" class="rc-link-anomalies">
          <div class="rc-link-anomalies-title">{{ t('关联异常（点击返回曲线并定位）') }}</div>
          <button v-for="a in caseData.anomalies.slice(0, 8)" :key="a.anomalyId" class="btn btn-sm"
                  type="button" @click="goAnomaly(a)">
            {{ a.anomalyId }} · {{ a.serial }} / {{ a.metric }} / {{ a.ruleCode }}
          </button>
        </div>
      </div>
      <div v-if="linkError" class="rc-link-error">{{ linkError }}</div>
    </section>

    <div class="rc-report-tabs">
      <AppTabs
        :model-value="active"
        :items="tabs"
        :aria-label="t('tighteningRootCause.aria')"
        @update:model-value="setReport"
      />
    </div>
    <JmesLeftDoorReport v-if="active === 'm'" />
    <QCoolingBoltReport v-else />
  </div>
</template>

<script setup>
/**
 * 拧紧质量根因分析详情页：
 * 用标签页承载两份根因穿透报告，支持从异常直达条目（?anomaly=...）与从条目回跳异常。
 */
import { computed, nextTick, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import AppTabs from '@/components/ui/AppTabs.vue';
import JmesLeftDoorReport from '@/components/tightening/rootcause/JmesLeftDoorReport.vue';
import QCoolingBoltReport from '@/components/tightening/rootcause/QCoolingBoltReport.vue';
import { getTighteningAlert, getTighteningRootCauseCase, updateTighteningCorrelation } from '@/api';
import { lvlTag } from '@/utils/format';
import { useLocale } from '@/i18n';
import '@/assets/css/tightening-rootcause-report.css';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const tabs = computed(() => [
  { key: 'm', label: t('tighteningRootCause.tabM') },
  { key: 'q', label: t('tighteningRootCause.tabQ') },
]);
const active = computed(() => (route.query.report === 'q' ? 'q' : 'm'));

const alertData = ref(null);
const caseData = ref(null);
const selectedCorr = ref('');
const linkError = ref('');

const links = computed(() => {
  if (caseData.value && caseData.value.links) return caseData.value.links;
  if (alertData.value && alertData.value.links) return alertData.value.links;
  return [];
});

function relationLabel(r) {
  return { suggested: t('建议关联'), confirmed: t('已确认'), rejected: t('已排除') }[r] || r || '—';
}
function relationTag(r) {
  return { suggested: 'tag-yellow', confirmed: 'tag-green', rejected: 'tag-gray' }[r] || 'tag-gray';
}

function setReport(key) {
  if (key !== 'm' && key !== 'q') return;
  if (key === active.value) return;
  router.replace({ path: route.path, query: { ...route.query, report: key } }).catch(() => {});
}

async function setRelation(link, relation) {
  linkError.value = '';
  try {
    const out = await updateTighteningCorrelation(link.corrId, {
      relation,
      reason: relation === 'confirmed' ? t('人工确认异常与根因条目关联') : t('人工排除该关联'),
    });
    selectedCorr.value = out.corrId || '';
    await load(true);
  } catch (e) {
    linkError.value = e && e.message ? e.message : String(e);
  }
}

function goAnomaly(a) {
  router.push({
    path: '/tightening/cpk',
    query: {
      serial: a.serial, metric: a.metric,
      start: a.windowStart || a.startTs || '', end: a.windowEnd || a.endTs || '',
      anomaly: a.anomalyId,
    },
  });
}

async function load(keepFocus = false) {
  const q = route.query || {};
  alertData.value = null;
  caseData.value = null;
  selectedCorr.value = '';
  linkError.value = '';
  const anomalyId = String(q.anomaly || '');
  const caseId = String(q.case || '');
  try {
    if (anomalyId) {
      alertData.value = await getTighteningAlert(anomalyId);
      const list = alertData.value.links || [];
      const chosen = list.find((x) => x.relation === 'confirmed')
        || list.find((x) => x.relation === 'suggested')
        || list.find((x) => x.relation !== 'rejected');
      if (chosen) selectedCorr.value = chosen.corrId || '';
    }
    if (caseId) {
      caseData.value = await getTighteningRootCauseCase(caseId);
    } else if (alertData.value) {
      const list = alertData.value.links || [];
      const chosen = list.find((x) => x.relation === 'confirmed')
        || list.find((x) => x.relation === 'suggested')
        || list.find((x) => x.relation !== 'rejected');
      if (chosen && chosen.caseId) {
        caseData.value = await getTighteningRootCauseCase(chosen.caseId);
        selectedCorr.value = chosen.corrId || selectedCorr.value;
      }
    }
    const report = caseData.value && caseData.value.case && caseData.value.case.report;
    if (report && report !== active.value) {
      router.replace({ path: route.path, query: { ...q, report } }).catch(() => {});
    }
  } catch (e) {
    linkError.value = e && e.message ? e.message : String(e);
  }
  if (keepFocus || anomalyId || caseId) {
    await nextTick();
    setTimeout(scrollToCase, 80);
  }
}

function scrollToCase() {
  const caseId = caseData.value && caseData.value.case && caseData.value.case.caseId;
  const report = caseData.value && caseData.value.case && caseData.value.case.report;
  if (report && report !== active.value) {
    router.replace({ path: route.path, query: { ...route.query, report } }).catch(() => {});
    setTimeout(scrollToCase, 120);
    return;
  }
  const el = caseId ? document.getElementById(`case-${caseId}`) : null;
  const section = (caseData.value && caseData.value.case && caseData.value.case.section)
    ? document.getElementById(caseData.value.case.section) : null;
  const target = el || section;
  if (!target) return;
  const sec = target.closest('.rc-sec');
  if (sec && !sec.classList.contains('is-open')) {
    const head = sec.querySelector('.rc-sec-head');
    if (head) head.click();
  }
  if (el) {
    el.style.boxShadow = '0 0 0 3px var(--c-primary)';
    el.style.borderRadius = '10px';
  }
  setTimeout(() => target.scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
}

watch(() => [route.query.anomaly, route.query.case, route.query.report], () => load(false));
load(true);
</script>

<style scoped>
.tightening-rootcause-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.rc-report-tabs {
  padding: 0 16px;
  border: 1px solid var(--c-line);
  border-radius: var(--r-card);
  background: var(--c-surface);
}
.rc-link-panel { padding: 14px 16px; }
.rc-link-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: var(--fs-body); }
.rc-link-meta { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 5px; font-size: var(--fs-sm); color: var(--text-dim); }
.rc-link-case { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--c-line); }
.rc-link-case-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }
.rc-link-case-title { font-weight: 700; font-size: var(--fs-h3); }
.rc-link-summary { margin: 8px 0; font-size: var(--fs-body); color: var(--text-2); line-height: 1.6; }
.rc-link-list { display: flex; flex-direction: column; gap: 6px; margin-top: 8px; }
.rc-link-item { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 6px 8px; border-radius: var(--r-sm); background: var(--c-bg-fill); font-size: var(--fs-sm); }
.rc-link-reason { color: var(--text-dim); max-width: 360px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rc-link-empty { color: var(--text-dim); font-size: var(--fs-sm); padding: 8px 0; }
.rc-link-anomalies { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 10px; }
.rc-link-anomalies-title { width: 100%; font-size: var(--fs-sm); color: var(--text-dim); }
.rc-link-error { color: var(--alarm); font-size: var(--fs-sm); margin-top: 8px; }
</style>
