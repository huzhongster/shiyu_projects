<script setup lang="ts">
/** AGENT-06 根因分析 Agent：5M1E 证据 + 可证伪的假设。 */
import AgentConsole from '../components/AgentConsole.vue'
</script>

<template>
  <AgentConsole
    code="root_cause"
    page-id="AGENT-06"
    title="根因分析 Agent"
    desc="工单逾期或不良上升时，自动关联人、机、料、法、环、测六类证据，给出带出处的根因假设和验证动作。提示词要求「证伪优先」：先说明怎么排除，再下结论。"
    placeholder="例如：WO 单号是哪张？帮我分析它为什么逾期"
    answer-label="根因假设"
    :presets="[
      '分析最近逾期最严重的工单，为什么逾期？',
      '最近不良上升的根因是什么？',
      '这台设备的不良集中在哪道工序？',
      '这批料的来料检验记录说明了什么？',
    ]"
  />
</template>
