<template>
  <div class="tightening-rootcause-page">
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
 * 用标签页承载两份根因穿透报告（原 docs HTML 转换的 Vue 组件），
 * 通过 ?report=m|q 记录当前标签，章节折叠由各报告组件内部管理。
 */
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import AppTabs from '@/components/ui/AppTabs.vue';
import JmesLeftDoorReport from '@/components/tightening/rootcause/JmesLeftDoorReport.vue';
import QCoolingBoltReport from '@/components/tightening/rootcause/QCoolingBoltReport.vue';
import '@/assets/css/tightening-rootcause-report.css';
import { useLocale } from '@/i18n';

const { t } = useLocale();
const route = useRoute();
const router = useRouter();

const tabs = computed(() => [
  { key: 'm', label: t('tighteningRootCause.tabM') },
  { key: 'q', label: t('tighteningRootCause.tabQ') },
]);
const active = computed(() => (route.query.report === 'q' ? 'q' : 'm'));

function setReport(key) {
  if (key !== 'm' && key !== 'q') return;
  if (key === active.value) return;
  router.replace({ path: route.path, query: { ...route.query, report: key } }).catch(() => {});
}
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
</style>
