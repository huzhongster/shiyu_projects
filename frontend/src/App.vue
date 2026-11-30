<script setup>
/**
 * 应用外壳 —— **与长城一致：只有 router-view**。
 *
 * 侧边栏、顶栏、logo 全部在 `views/Home.vue` 里（长城的布局就是「Home 当壳，
 * 其余页面是它的 children」）。华翔上一版把品牌栏写在本文件里，已随质量中心
 * 一起下线；`_archive/frontend-2025-live/App.vue.old` 留了副本。
 *
 * 保留的唯一职责：把 Element Plus 内建文案（分页器、日期面板、空状态…）
 * 绑定到当前语言。长城在 `main.ts` 里一次性固定成中文，华翔需要运行时切换。
 */
import { computed } from 'vue';
import zhCn from 'element-plus/es/locale/lang/zh-cn';
import enUs from 'element-plus/es/locale/lang/en';
import { lang } from '@/i18n';

const epLocale = computed(() => (lang.value === 'en-US' ? enUs : zhCn));
</script>

<template>
  <el-config-provider :locale="epLocale">
    <router-view />
  </el-config-provider>
</template>

<style>
/* 全屏布局的根：.home-page 用 `height: 100%`，父级必须是确定高度。 */
#app {
  height: 100%;
  min-height: 0;
}
</style>
