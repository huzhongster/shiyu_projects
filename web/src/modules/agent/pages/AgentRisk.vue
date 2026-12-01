<script setup lang="ts">
/** AGENT-02 风险预警 Agent：主动巡检 + 风险清单 + 逐条处置。 */
import AgentConsole from '../components/AgentConsole.vue'
</script>

<template>
  <AgentConsole
    code="risk_patrol"
    page-id="AGENT-02"
    title="风险预警 Agent"
    desc="持续巡检逾期、缺料、不良飙升、产能瓶颈等 12 类指标，命中即落一条可追溯的预警，并把「是哪张单、差多少、卡在哪」写清楚。定时巡检关闭时也可以手动跑一次。"
    placeholder="例如：帮我巡检一遍今天的生产风险，按严重程度排序，每条说清是哪张工单、卡在哪一步"
    answer-label="今日风险清单"
    :presets="[
      '巡检今天的生产风险，按严重程度排序',
      '哪些工单会逾期？还差多少工作量？',
      '有没有缺料导致停线的风险？',
      '最近三天不良率飙升的是哪条线？',
    ]"
    findings
  />
</template>
