<script setup lang="ts">
/**
 * AI智能运营驾驶舱 · 生产总览。
 *
 * 布局参考黑湖 Rs10Board/HomeWorkbench：顶部周期口径和规则简报，下面是密集
 * KPI 与可折叠的趋势/风险/明细区。数据编排全部在 `overview/useCockpitData`，
 * 本页只负责组织展示和快捷入口。
 */
import { useRouter } from 'vue-router'
import CockpitHeader from './overview/CockpitHeader.vue'
import CockpitReport from './overview/CockpitReport.vue'
import CockpitKpiGrid from './overview/CockpitKpiGrid.vue'
import CockpitSection from './overview/CockpitSection.vue'
import PlanCockpitPanel from './overview/PlanCockpitPanel.vue'
import DowntimeCockpitPanel from './overview/DowntimeCockpitPanel.vue'
import QualityCockpitPanel from './overview/QualityCockpitPanel.vue'
import RiskCockpitPanel from './overview/RiskCockpitPanel.vue'
import EquipmentCockpitPanel from './overview/EquipmentCockpitPanel.vue'
import CockpitCaliberPanel from './overview/CockpitCaliberPanel.vue'
import { useCockpitData } from './overview/useCockpitData'

const router = useRouter()
const {
  periods,
  period,
  plan,
  downtime,
  quality,
  eol,
  oee,
  inspect,
  anchor,
  currentWindow,
  lastLoadedAt,
  loading,
  errors,
  hasDownSource,
  report,
  kpiGroups,
  selectPeriod,
  refresh,
} = useCockpitData()

const open = (path: string) => {
  void router.push(path)
}
</script>

<template>
  <div class="prod-page cockpit-page">
    <CockpitHeader
      :period="period"
      :periods="periods"
      :anchor="anchor"
      :loading="loading.plan"
      :last-loaded-at="lastLoadedAt"
      @select="selectPeriod"
      @refresh="refresh"
    />

    <div class="prod-grid cockpit-grid">
      <el-alert
        v-if="errors.plan"
        class="cockpit-grid__alert"
        type="error"
        :closable="false"
        show-icon
        :title="`计划主数据不可用：${errors.plan}`"
      >
        <template #default>
          <el-button link type="primary" @click="refresh">重新加载</el-button>
        </template>
      </el-alert>

      <CockpitReport :report="report" :loading="loading.plan" />

      <CockpitKpiGrid :groups="kpiGroups" />

      <CockpitSection
        id="plan"
        title="生产执行"
        description="日趋势、瓶颈工位与未到期风险；主 KPI 只统计 Pack"
      >
        <template #actions>
          <el-button link type="primary" @click="open('/production/plan')">进入计划达成</el-button>
        </template>
        <PlanCockpitPanel :plan="plan" :loading="loading.plan" />
      </CockpitSection>

      <CockpitSection
        id="downtime"
        title="停机与损失"
        description="计划/非计划趋势、时长分档、Pareto 与重复故障；报警源为空时全部显示 —"
      >
        <template #meta>
          <el-tag v-if="!hasDownSource" size="small" type="warning" effect="plain">报警源为空</el-tag>
        </template>
        <template #actions>
          <el-button link type="primary" @click="open('/production/downtime')">进入停机分析</el-button>
        </template>
        <el-alert
          v-if="errors.downtime"
          class="cockpit-grid__alert"
          type="error"
          :closable="false"
          show-icon
          :title="`停机数据不可用：${errors.downtime}`"
        />
        <DowntimeCockpitPanel :board="downtime" :loading="loading.downtime" />
      </CockpitSection>

      <CockpitSection
        id="quality"
        title="质量运营"
        description="EOL / 拧紧 / 焊接 / 涂胶四域，EOL 趋势与 NG 测试项 Top10"
        :default-open="false"
      >
        <template #meta>
          <el-tag v-if="quality?.quality?.empty" size="small" type="info" effect="plain">窗口无质量记录</el-tag>
        </template>
        <template #actions>
          <el-button link type="primary" @click="open('/production/quality')">进入质量运营</el-button>
        </template>
        <el-alert
          v-if="errors.quality || errors.eol"
          class="cockpit-grid__alert"
          type="error"
          :closable="false"
          show-icon
          :title="`质量数据部分不可用：${errors.quality || errors.eol}`"
        />
        <QualityCockpitPanel
          :quality="quality"
          :eol="eol"
          :quality-loading="loading.quality"
          :eol-loading="loading.eol"
        />
      </CockpitSection>

      <CockpitSection
        id="risk"
        title="风险与行动"
        description="计划风险、重复故障与巡检告警；三个来源分开呈现，不混算总分"
        :default-open="false"
      >
        <template #actions>
          <el-button link type="primary" @click="open('/inspect/alarms')">进入巡检告警</el-button>
        </template>
        <RiskCockpitPanel
          :plan="plan"
          :downtime="downtime"
          :inspect="inspect"
          :plan-loading="loading.plan"
          :downtime-loading="loading.downtime"
          :inspect-loading="loading.inspect"
        />
      </CockpitSection>

      <CockpitSection
        id="equipment"
        title="设备与工位"
        description="单设备 OEE 三要素、损失树摘要和工位 Top8；工位计划量为派生量"
        :default-open="false"
      >
        <template #meta>
          <el-tag size="small" type="info" effect="plain">单设备 OEE</el-tag>
        </template>
        <template #actions>
          <el-button link type="primary" @click="open('/production/plan')">进入工位明细</el-button>
        </template>
        <el-alert
          v-if="errors.oee"
          class="cockpit-grid__alert"
          type="error"
          :closable="false"
          show-icon
          :title="`OEE 数据不可用：${errors.oee}`"
        />
        <EquipmentCockpitPanel
          :plan="plan"
          :oee="oee"
          :plan-loading="loading.plan"
          :oee-loading="loading.oee"
        />
      </CockpitSection>

      <CockpitSection
        id="caliber"
        title="口径说明"
        description="时间窗口、各域统计口径、代理值/空数据源提示和降级记录"
        :default-open="false"
      >
        <CockpitCaliberPanel
          :plan="plan"
          :downtime="downtime"
          :quality="quality"
          :oee="oee"
          :inspect="inspect"
          :anchor="anchor"
          :window="currentWindow"
          :errors="errors"
        />
      </CockpitSection>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cockpit-page {
  background: #f4f7fb;
}

.cockpit-grid {
  align-content: start;
  grid-auto-rows: max-content;
  gap: 12px;
  padding: 12px 16px 20px;
}

.cockpit-grid__alert {
  margin: 0;
}

@media (max-width: 720px) {
  .cockpit-grid {
    padding: 10px 10px 16px;
  }
}
</style>
