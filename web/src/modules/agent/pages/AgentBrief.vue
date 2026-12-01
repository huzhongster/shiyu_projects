<script setup lang="ts">
/** AGENT-03 晨会简报 Agent：一键出材料，能直接投屏。 */
import AgentConsole from '../components/AgentConsole.vue'
</script>

<template>
  <AgentConsole
    code="morning_brief"
    page-id="AGENT-03"
    title="晨会简报 Agent"
    desc="汇总昨日达成、今日重点、风险清单与待决策事项，输出可直接投屏或打印的晨会材料。默认对比上周同日，避免「达成率 92%」这种没有参照的数字。"
    placeholder="例如：生成今天的晨会简报"
    answer-label="晨会材料"
    :presets="[
      '生成今天的晨会简报',
      '昨天达成情况怎么样？和上周同日比呢？',
      '今天最该盯的三件事是什么？',
      '有哪些事需要今天上午就决策？',
    ]"
  />
</template>
