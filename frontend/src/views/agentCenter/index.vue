<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Overview from './components/Overview.vue'
import UsageDetail from './components/UsageDetail.vue'
import RequestAudit from './components/RequestAudit.vue'
import Pricing from './components/Pricing.vue'

const { t } = useI18n()

// 当前激活的计费中心视图。
const activeTab = ref('overview')
</script>

<template>
  <!--Agent计费中心-->
  <main class="page-container">
    <el-tabs v-model="activeTab" tab-position="left" class="billing-tabs">
      <el-tab-pane :label="t('AgentCenter.overview')" name="overview" lazy>
        <Overview />
      </el-tab-pane>
      <el-tab-pane :label="t('AgentCenter.detail')" name="detail" lazy>
        <UsageDetail />
      </el-tab-pane>
      <el-tab-pane :label="t('AgentCenter.audit')" name="audit" lazy>
        <RequestAudit />
      </el-tab-pane>
      <el-tab-pane :label="t('AgentCenter.pricing')" name="pricing" lazy>
        <Pricing />
      </el-tab-pane>
    </el-tabs>
  </main>
</template>

<style scoped lang="scss">
.billing-tabs {
  flex: 1;
  min-height: 0;

  // 左侧导航栏
  :deep(.el-tabs__header) {
    margin: 0 var(--spac-sm) 0 0;
    padding: var(--spac-sm) 0;
    width: 10rem;
    flex: 0 0 auto;
    background: var(--bg-white);
    border-radius: var(--rounded-sm);
  }

  :deep(.el-tabs__nav-wrap) {
    width: 100%;
  }

  :deep(.el-tabs__item) {
    height: auto;
    line-height: 1.2;
    padding: var(--spac-sm) var(--spac-base);
    text-align: left;
    justify-content: flex-start;
    font-size: var(--text-sm);
  }

  // 右侧内容区
  :deep(.el-tabs__content) {
    flex: 1;
    min-width: 0;
    padding: 0;
    overflow: hidden;
  }
}
</style>
