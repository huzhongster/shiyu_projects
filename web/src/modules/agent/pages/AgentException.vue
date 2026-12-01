<script setup lang="ts">
/** AGENT-07 异常协同 Agent：谁负责、多久必须响应、超时找谁。 */
import AgentConsole from '../components/AgentConsole.vue'
</script>

<template>
  <AgentConsole
    code="exception_flow"
    page-id="AGENT-07"
    title="异常协同 Agent"
    desc="按异常类型找到责任人，生成首响话术与处置建议，并给出响应/升级时限（默认 30 分钟响应、120 分钟升级到车间主管）。超时未处理可直接升级。"
    placeholder="例如：现在有哪些异常还没人处理？按超时风险排序"
    answer-label="异常处置建议"
    :presets="[
      '当前有哪些异常还没人处理？',
      '哪些异常快到响应时限了？',
      '这条异常该找谁？给他一句话说明',
      '把超时未处理的异常升级一下',
    ]"
    findings
  />
</template>
