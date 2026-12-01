<script setup lang="ts">
/**
 * Agent 专属双色图标（市场方格卡用）。
 *
 * 为什么不复用 `CfgIcon`：那套 26 个通用图标里，能用的只有 clipboard / file /
 * inbox / user / layers / power —— 6 张卡会有一半长得像「同样一个线性符号」，
 * 而这一页的转化完全依赖「一眼认出它是干什么的」。所以这里按 Agent 的动作语义
 * 各画一套：雷达扫描（巡检）、简报趋势（晨会）、气泡工单（单工单问答）、
 * 派工拓扑（一单派多人）、汇聚漏斗（根因下钻）、升级阶梯 + 回流（异常闭环）。
 *
 * 配色只有一个来源 `currentColor`：实心层压到低透明度当「底色」，描边层全色打形，
 * 于是图标跟着卡片的主色走，换肤不需要改这个文件。
 * 所有图形都在 48×48 视口内绘制，放到 64px 时线宽约 2.1px，仍然清瘦不糊。
 */
withDefaults(defineProps<{ code: string; size?: number }>(), { size: 48 })
</script>

<template>
  <svg
    class="agent-glyph"
    :width="size"
    :height="size"
    viewBox="0 0 48 48"
    fill="none"
    stroke="currentColor"
    stroke-width="1.6"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
  >
    <!-- 风险预警：雷达扇面 + 中心脉冲 + 告警角标 -->
    <template v-if="code === 'risk_patrol'">
      <g fill="currentColor" stroke="none">
        <path d="M21 27 L21 12.5 A14.5 14.5 0 0 1 35.5 27 Z" opacity="0.15" />
        <circle cx="21" cy="27" r="2.5" opacity="0.9" />
        <circle cx="37" cy="11" r="6.5" opacity="0.15" />
      </g>
      <g fill="none">
        <circle cx="21" cy="27" r="14.5" />
        <path d="M21 27 L31.3 16.7" />
        <path d="M21 19.6 A7.4 7.4 0 0 1 28.4 27" opacity="0.45" />
        <circle cx="21" cy="27" r="2.5" />
        <circle cx="37" cy="11" r="6.5" />
        <path d="M37 8.1 V11.3" />
        <path d="M37 13.9 V14" />
      </g>
    </template>

    <!-- 晨会简报：带折角的简报页 + 向上趋势线 -->
    <template v-else-if="code === 'morning_brief'">
      <g fill="currentColor" stroke="none">
        <path d="M13 6 H28 L35 13 V42 H13 Z" opacity="0.14" />
        <path d="M28 6 L35 13 H28 Z" opacity="0.34" />
        <path d="M18 36 L22.6 31.2 L26 34.4 L31.2 28.2 V31.4 L26 37.4 L22.6 34.2 L18 39 Z" opacity="0.16" />
      </g>
      <g fill="none">
        <path d="M13 6 H28 L35 13 V42 H13 Z" />
        <path d="M28 6 V13 H35" />
        <path d="M18 19 H27" opacity="0.55" />
        <path d="M18 24 H27" opacity="0.55" />
        <path d="M18 36 L23.4 30.6 L26.6 33.8 L31.4 27.6" />
        <circle cx="31.4" cy="27.6" r="1.7" fill="currentColor" stroke="none" />
      </g>
    </template>

    <!-- 工单对话：对话气泡 + 气泡里的工单小卡 + 三个回答点 -->
    <template v-else-if="code === 'wo_chat'">
      <g fill="currentColor" stroke="none">
        <rect x="6" y="12" width="32" height="21" rx="6" opacity="0.14" />
        <path d="M16 33 L14 40.5 L23 33 Z" opacity="0.14" />
        <rect x="12" y="18" width="12" height="9" rx="1.5" opacity="0.3" />
        <circle cx="29" cy="22.5" r="1.4" opacity="0.85" />
        <circle cx="32.6" cy="22.5" r="1.4" opacity="0.85" />
        <circle cx="36.2" cy="22.5" r="1.4" opacity="0.85" />
      </g>
      <g fill="none">
        <rect x="6" y="12" width="32" height="21" rx="6" />
        <path d="M16 33 L14 40.5 L23 33" />
        <rect x="12" y="18" width="12" height="9" rx="1.5" />
        <path d="M15 21.5 H21" />
        <path d="M15 24.5 H19" />
        <circle cx="29" cy="22.5" r="1.4" opacity="0.45" />
        <circle cx="32.6" cy="22.5" r="1.4" opacity="0.45" />
        <circle cx="36.2" cy="22.5" r="1.4" opacity="0.45" />
      </g>
    </template>

    <!-- 派工：一张待派任务 → 三条分支 → 三个候选工位 -->
    <template v-else-if="code === 'dispatch'">
      <g fill="currentColor" stroke="none">
        <rect x="5" y="17.5" width="13" height="14" rx="2.5" opacity="0.16" />
        <path d="M9 22 H15" opacity="0.5" />
        <path d="M9 25.5 H13" opacity="0.5" />
        <circle cx="35" cy="13" r="4" opacity="0.16" />
        <circle cx="35" cy="24.5" r="4" opacity="0.16" />
        <circle cx="35" cy="36" r="4" opacity="0.16" />
        <circle cx="35" cy="13" r="1.5" opacity="0.85" />
        <circle cx="35" cy="24.5" r="1.5" opacity="0.85" />
        <circle cx="35" cy="36" r="1.5" opacity="0.85" />
      </g>
      <g fill="none">
        <rect x="5" y="17.5" width="13" height="14" rx="2.5" />
        <path d="M9 22 H15" opacity="0.6" />
        <path d="M9 25.5 H13" opacity="0.6" />
        <path d="M18 24.5 C 25 24.5, 25.5 13, 30.5 13" />
        <path d="M18 24.5 H 30.5" />
        <path d="M18 24.5 C 25 24.5, 25.5 36, 30.5 36" />
        <circle cx="35" cy="13" r="4" />
        <circle cx="35" cy="24.5" r="4" />
        <circle cx="35" cy="36" r="4" />
      </g>
    </template>

    <!-- 根因分析：证据汇入漏斗 + 根节点 + 放大镜 -->
    <template v-else-if="code === 'root_cause'">
      <g fill="currentColor" stroke="none">
        <path d="M8 10.5 H40 L26.5 24.5 V30.5 H21.5 V24.5 Z" opacity="0.14" />
        <circle cx="14" cy="6" r="1.7" opacity="0.5" />
        <circle cx="24" cy="6" r="1.7" opacity="0.5" />
        <circle cx="34" cy="6" r="1.7" opacity="0.5" />
        <circle cx="24" cy="36" r="3.4" opacity="0.3" />
      </g>
      <g fill="none">
        <path d="M8 10.5 H40 L26.5 24.5 V30.5 H21.5 V24.5 Z" />
        <path d="M14 8.4 V10.5" opacity="0.5" />
        <path d="M24 8.4 V10.5" opacity="0.5" />
        <path d="M34 8.4 V10.5" opacity="0.5" />
        <circle cx="24" cy="36" r="3.4" />
        <circle cx="36.5" cy="33" r="5" />
        <path d="M40 36.6 L43.8 40.4" />
      </g>
    </template>

    <!-- 异常协同：升级阶梯 + 回到起点的闭环回流 -->
    <template v-else-if="code === 'exception_flow'">
      <g fill="currentColor" stroke="none">
        <circle cx="8.6" cy="37.4" r="2.3" opacity="0.9" />
        <path d="M8.6 39.7 L16 39.7 L16 31.7 L24 31.7 L24 23.7 L32 23.7 L32 15.7 L26 15.7 L26 13.7 L32 13.7 L34 13.7 L34 15.7 Z" opacity="0.1" />
      </g>
      <g fill="none">
        <path d="M10.9 37.4 H16 V29.4 H24 V21.4 H33.5 V13.9" />
        <path d="M33.5 13.9 C 41.6 13.9, 41.4 38.4, 30.4 40.4" />
        <path d="M33.4 38.2 L30.1 40.5 L33.2 42.7" />
      </g>
    </template>

    <!-- 兜底：四角星 + 环，未知 code 也不会渲染成空白 -->
    <template v-else>
      <g fill="currentColor" stroke="none">
        <path d="M24 10 L27.6 21.6 L39 24 L27.6 26.4 L24 38 L20.4 26.4 L9 24 L20.4 21.6 Z" opacity="0.16" />
        <circle cx="24" cy="24" r="4" opacity="0.9" />
      </g>
      <g fill="none">
        <path d="M24 10 L27.6 21.6 L39 24 L27.6 26.4 L24 38 L20.4 26.4 L9 24 L20.4 21.6 Z" />
        <circle cx="24" cy="24" r="4" />
      </g>
    </template>
  </svg>
</template>

<style scoped>
.agent-glyph {
  display: block;
  flex: 0 0 auto;
}
</style>
