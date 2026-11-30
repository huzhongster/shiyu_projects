<template>
  <div class="au">
    <el-tabs v-model="active" tab-position="left" class="au__tabs">
      <el-tab-pane :label="tr('用量概览', 'Overview')" name="overview" lazy>
        <Overview ref="overviewRef" />
      </el-tab-pane>
      <el-tab-pane :label="tr('用量明细', 'Usage detail')" name="detail" lazy>
        <UsageDetail ref="detailRef" />
      </el-tab-pane>
      <el-tab-pane :label="tr('请求审计', 'Request audit')" name="audit" lazy>
        <RequestAudit ref="auditRef" />
      </el-tab-pane>
      <el-tab-pane :label="tr('计费规则', 'Billing rules')" name="pricing" lazy>
        <Pricing ref="pricingRef" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
/**
 * Agent 用量（`/ops/usage`）—— 左侧四个页签，逐屏对齐长城
 * 「Agent 用量」页：用量概览 / 用量明细 / 请求审计 / 计费规则。
 *
 * ## 页签用 `lazy` 但**不等于只查一次**
 *
 * 长城那版 `<el-tab-pane lazy>` 装完就永久缓存，切回来数据是旧的。这里每个子页
 * `defineExpose({ refresh })`，父级在**第二次**进入页签时主动重查：
 * 首次进入交给子页自己的 `onMounted`，不会重复打两个请求。
 */
import { nextTick, onMounted, ref, watch } from 'vue';
import Overview from './components/Overview.vue';
import UsageDetail from './components/UsageDetail.vue';
import RequestAudit from './components/RequestAudit.vue';
import Pricing from './components/Pricing.vue';
import { tr } from '@/i18n/translate';

const active = ref('overview');
const overviewRef = ref(null);
const detailRef = ref(null);
const auditRef = ref(null);
const pricingRef = ref(null);

const refs = {
  overview: overviewRef,
  detail: detailRef,
  audit: auditRef,
  pricing: pricingRef,
};

/** 已经装载过的页签（首次装载时子页自己会查，不必再 refresh 一次）。 */
const visited = new Set(['overview']);

onMounted(() => {
  // 首个页签是 lazy 的「已激活」状态，mount 时自动查；这里只是把 ref 打个照面，
  // 防止后续 watch 在极端时序下拿不到。
  nextTick(() => void 0);
});

watch(active, async (name) => {
  await nextTick();
  if (visited.has(name)) {
    refs[name]?.value?.refresh?.();
  } else {
    visited.add(name);
  }
});
</script>

<style scoped>
.au {
  padding: 0;
}

.au__tabs {
  min-height: 560px;
}

/* 左侧页签需要容器有高度，否则内容区被压缩成一条 */
.au__tabs :deep(.el-tabs__content) {
  padding-left: 6px;
  overflow: visible;
}

.au__tabs :deep(.el-tabs__item) {
  height: 40px;
  font-size: var(--fs-body);
  color: var(--c-text-1);
}

.au__tabs :deep(.el-tabs__item.is-active) {
  color: var(--c-primary);
  font-weight: 600;
}

.au__tabs :deep(.el-tabs__active-bar) {
  background-color: var(--c-primary);
}

@media (max-width: 900px) {
  .au__tabs :deep(.el-tabs__content) {
    padding-left: 0;
  }
}
</style>
