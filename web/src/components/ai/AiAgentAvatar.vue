<script setup lang="ts">
/**
 * 客服人形头像（纯内联 SVG，零外部资源，离线也能用）。
 *
 * 智能问数的统一形象：悬浮气泡、面板标题、大模型配置页的唤起按钮都用它，
 * 让人一眼认出「这是能问话的入口」，而不是一个抽象的图标。
 */
withDefaults(
  defineProps<{
    /** 边长（px） */
    size?: number
    /** 置灰：大模型还没配置时用，与「不可用」状态保持一致 */
    muted?: boolean
  }>(),
  { size: 48, muted: false },
)
</script>

<template>
  <span
    class="ai-avatar"
    :class="{ 'ai-avatar--muted': muted }"
    :style="{ width: `${size}px`, height: `${size}px` }"
    aria-hidden="true"
  >
    <svg class="ai-avatar__svg" viewBox="0 0 48 48">
      <!-- 脖子（先画，被衬衫与头部压住） -->
      <rect x="20.4" y="26.4" width="7.2" height="9" rx="3.6" fill="#E3A183" />
      <!-- 身体：白衬衫 -->
      <path d="M9.6 48c0-8.4 6.4-14 14.4-14s14.4 5.6 14.4 14z" fill="#FFFFFF" fill-opacity=".97" />
      <!-- 领带，用品牌色点缀 -->
      <path d="M24 34.6l2.4 2.6-2.4 5.4-2.4-5.4z" fill="#F2681F" />
      <!-- 头 -->
      <circle cx="24" cy="21" r="8.4" fill="#F6CBA8" />
      <!-- 头发 -->
      <path
        d="M15.4 20.5c-.6-6 3.2-9.6 8.6-9.6s9.2 3.6 8.6 9.6c-.6-3.6-3.6-5.2-8.6-5.2s-8 1.6-8.6 5.2z"
        fill="#2A201A"
      />
      <!-- 五官 -->
      <circle cx="20.9" cy="21.4" r="1.05" fill="#2A201A" />
      <circle cx="27.1" cy="21.4" r="1.05" fill="#2A201A" />
      <path
        d="M21.6 24.7c1.4 1.2 3.4 1.2 4.8 0"
        fill="none"
        stroke="#2A201A"
        stroke-width="1.3"
        stroke-linecap="round"
      />
      <!-- 客服耳麦：头梁 + 两侧耳罩 + 话筒 -->
      <path
        d="M14.9 21.6v-2.2a9.1 9.1 0 0 1 18.2 0v2.2"
        fill="none"
        stroke="#FFFFFF"
        stroke-width="2.1"
        stroke-linecap="round"
      />
      <rect x="12.6" y="19.7" width="3.5" height="6.8" rx="1.75" fill="#FFFFFF" />
      <rect x="31.9" y="19.7" width="3.5" height="6.8" rx="1.75" fill="#FFFFFF" />
      <path
        d="M16.2 27.6c0 2.9 2.7 4.4 5.2 4.4"
        fill="none"
        stroke="#FFFFFF"
        stroke-width="1.9"
        stroke-linecap="round"
      />
      <circle cx="21.7" cy="32" r="1.5" fill="#FFFFFF" />
    </svg>
  </span>
</template>

<style scoped>
.ai-avatar {
  display: inline-grid;
  place-items: center;
  flex: none;
  border-radius: 50%;
  overflow: hidden;
  background: radial-gradient(circle at 50% 30%, #FA9A5E 0%, #F2681F 58%, #C9530F 100%);
}

.ai-avatar--muted {
  background: radial-gradient(circle at 50% 30%, #d6cfc9 0%, #b7aca4 100%);
}

.ai-avatar__svg {
  display: block;
  width: 100%;
  height: 100%;
}
</style>
