<template>
  <div class="ov-page">
    <section class="panel ov-welcome-bar">
      <div class="ov-eyebrow">{{ t('overview.eyebrow') }}</div>
      <h1 class="ov-welcome-title">{{ welcomeTitle }}</h1>
      <p class="ov-welcome-desc">{{ t('overview.modulesIntro') }}</p>
    </section>

    <div class="ov-module-grid">
      <OverviewModuleCard
        v-for="m in modules"
        :key="m.id"
        :module="m"
        :metrics="metrics[m.id]"
      />
    </div>
  </div>
</template>

<script setup>
/**
 * 总览驾驶舱：欢迎标题条 + 9 个业务入口图标卡片。
 *
 * 各卡片正面展示对应模块的关键实时指标，数据由现有业务接口并行加载；
 * 单个模块接口失败或未返回时只显示「—」，不影响卡片点击跳转。
 */
import { computed, onMounted, reactive } from 'vue';
import {
  getDataHub, getInspectOverview, getKnowledge, getPdmOverview, getRectifyStats,
  getSuppliers, getTighteningStats, getTracePackage, getVisionSamples, getVisionTasks,
} from '@/api';
import { pageMeta } from '@/api/http';
import { fmtNum } from '@/utils/format';
import { currentDisplayName } from '@/store/auth';
import { useLocale } from '@/i18n';
import { OVERVIEW_MODULES } from '@/config/overviewModules';
import OverviewModuleCard from '@/components/overview/OverviewModuleCard.vue';

const { t } = useLocale();
const modules = OVERVIEW_MODULES;

const welcomeTitle = computed(() => {
  const name = currentDisplayName();
  return name ? t('overview.welcomeUser', { name }) : t('overview.welcome');
});

const metrics = reactive(Object.fromEntries(
  OVERVIEW_MODULES.map((m) => [m.id, m.metricKeys.map((key) => ({ labelKey: key, value: '—' }))]),
));

const numText = (value) => {
  if (value == null || value === '') return '—';
  const n = Number(value);
  return Number.isFinite(n) ? fmtNum(n) : '—';
};
const fixedText = (value, digits = 1) => {
  if (value == null || value === '') return '—';
  const n = Number(value);
  return Number.isFinite(n) ? n.toFixed(digits) : '—';
};
const ratioPct = (value, digits = 1) => {
  if (value == null || value === '') return '—';
  const n = Number(value);
  return Number.isFinite(n) ? `${(n * 100).toFixed(digits)}%` : '—';
};
const pctText = (value, digits = 1) => {
  if (value == null || value === '') return '—';
  const n = Number(value);
  return Number.isFinite(n) ? `${n.toFixed(digits)}%` : '—';
};
const totalOf = (rows) => {
  const meta = pageMeta(rows);
  if (meta && meta.total != null) return meta.total;
  return Array.isArray(rows) ? rows.length : null;
};

const LOADERS = {
  datahub: async () => {
    const d = await getDataHub('ingest');
    const stores = d?.stores || {};
    return [
      numText(stores.mysql?.rows),
      numText(stores.tdengine?.readings),
      numText(stores.neo4j?.nodes),
    ];
  },
  tightening: async () => {
    const d = await getTighteningStats({ metric: 'torque', hours: 8760, top: 50 });
    return [
      numText(d?.totals?.n),
      ratioPct(d?.totals?.nokRate),
      fixedText(d?.worst?.capability?.cpk, 2),
    ];
  },
  trace: async () => {
    const d = await getTracePackage();
    const s = d?.stats || {};
    return [numText(s.lots), numText(s.vehicles), numText(s.links)];
  },
  supplier: async () => {
    const d = await getSuppliers();
    const s = d?.stats || {};
    return [numText(s.suppliers), numText(s.high), fixedText(s.avgScore, 1)];
  },
  maintenance: async () => {
    const d = await getPdmOverview({ top: 1 });
    const k = d?.kpis || {};
    return [numText(k.online?.value), fixedText(k.avgHealth, 1), numText(k.needDisposal)];
  },
  rectify: async () => {
    const d = await getRectifyStats();
    return [numText(d?.open), numText(d?.overdue), pctText(d?.closeRate)];
  },
  inspect: async () => {
    const d = await getInspectOverview();
    const plan = d?.taskEnabled == null && d?.taskTotal == null
      ? '—'
      : `${numText(d?.taskEnabled)} / ${numText(d?.taskTotal)}`;
    return [plan, numText(d?.pending), numText(d?.runs24h)];
  },
  knowledge: async () => {
    const d = await getKnowledge();
    const s = d?.stats || {};
    return [
      numText(s['节点合计'] ?? d?.counts?.nodes),
      numText(s['关系合计'] ?? d?.counts?.links),
      numText(s['失效模式']),
    ];
  },
  vision: async () => {
    const [tasks, samples] = await Promise.all([
      getVisionTasks({ page: 1, page_size: 1 }),
      getVisionSamples({ page: 1, page_size: 1 }),
    ]);
    return [numText(totalOf(tasks)), numText(totalOf(samples))];
  },
};

function setMetricValues(id, values) {
  const rows = metrics[id];
  if (!rows) return;
  rows.forEach((row, index) => {
    row.value = values?.[index] ?? '—';
  });
}

onMounted(async () => {
  await Promise.allSettled(modules.map(async (m) => {
    const loader = LOADERS[m.id];
    if (!loader) return;
    try {
      setMetricValues(m.id, await loader());
    } catch {
      // 单个模块统计失败保留「—」，不阻断其余卡片与入口跳转
    }
  }));
});
</script>

<style scoped>
.ov-page { display: flex; flex-direction: column; gap: 12px; }

.ov-welcome-bar { padding: 20px; }
.ov-eyebrow {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--c-primary);
  font-weight: var(--fw-medium);
}
.ov-welcome-title {
  margin: 8px 0 0;
  font-size: var(--fs-hero);
  line-height: var(--lh-hero);
  font-weight: var(--fw-regular);
  color: var(--c-text-1);
  letter-spacing: 0;
}
.ov-welcome-desc {
  max-width: 720px;
  margin: 12px 0 0;
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  color: var(--c-text-2);
}

.ov-module-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

@media (max-width: 960px) {
  .ov-module-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .ov-welcome-title { font-size: var(--fs-page); line-height: var(--lh-page); }
}
@media (max-width: 560px) {
  .ov-module-grid { grid-template-columns: 1fr; }
}
</style>
