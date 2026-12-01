<script setup lang="ts">
/** AGENT-05 派工 Agent：打分给方案，人审核后下发。 */
import AgentConsole from '../components/AgentConsole.vue'
</script>

<template>
  <AgentConsole
    code="dispatch"
    page-id="AGENT-05"
    title="派工 Agent"
    desc="按技能等级、当前负载、交期紧迫度、设备占用四个维度打分，给出候选人与推荐方案并说明理由。方案先落成「待决策建议」，班组长点「采纳并下发」才会真正写任务。"
    placeholder="例如：把今天还没派的任务排一下，优先保证交期最近的单"
    answer-label="派工方案"
    :presets="[
      '把今天还没派的任务排一下',
      '哪些任务现在找不到合适的人？',
      '谁还有余力可以接急单？',
      '按设备情况重新排一下这几张单',
    ]"
    suggestions
  />
</template>
