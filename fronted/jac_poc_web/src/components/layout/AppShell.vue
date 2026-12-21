<template>
  <div class="layout">
    <div class="sidebar-mask" :class="{ show: sidebarOpen }" @click="sidebarOpen = false"></div>

    <AppTopbar
      :view="view"
      :clock="clock"
      :alarm-count="alarmCount"
      :badge-title="badgeTitle"
      @toggle-sidebar="sidebarOpen = !sidebarOpen"
      @open-alarm="$emit('open-alarm')"
    />

    <AppSidebar
      :open="sidebarOpen"
      :view="view"
      :sub="sub"
      @close="sidebarOpen = false"
    />

    <div class="main">
      <Watermark v-if="!flush" :text="watermarkText" />
      <main class="content" :class="{ 'content--flush': flush }">
        <AppPageHeader v-if="!hidePageHeader" :title="title" :subtitle="subtitle" :breadcrumbs="breadcrumbs" />
        <div v-else-if="!flush && breadcrumbs.length" class="page-breadcrumb">
          <AppBreadcrumb :items="breadcrumbs" />
        </div>
        <slot />
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import AppTopbar from './AppTopbar.vue';
import AppSidebar from './AppSidebar.vue';
import AppPageHeader from './AppPageHeader.vue';
import AppBreadcrumb from './AppBreadcrumb.vue';
import Watermark from '@/components/ui/Watermark.vue';
import { currentDisplayName } from '@/store/auth';
import { useLocale } from '@/i18n';

const props = defineProps({
  view: { type: String, default: '' },
  sub: { type: String, default: '' },
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  breadcrumbs: { type: Array, default: () => [] },
  hidePageHeader: { type: Boolean, default: false },
  flush: { type: Boolean, default: false },
  clock: { type: String, default: '' },
  alarmCount: { type: Number, default: 0 },
  badgeTitle: { type: String, default: '' },
});
defineEmits(['open-alarm']);

const { t } = useLocale();
const route = useRoute();
const sidebarOpen = ref(false);
watch(() => route.fullPath, () => { sidebarOpen.value = false; });
const watermarkText = computed(() => {
  const role = currentDisplayName() || t('topbar.admin');
  const page = props.title || t('app.name');
  const stamp = new Date().toISOString().slice(0, 10);
  return `${role} · ${page} · ${stamp}`;
});
</script>

<style scoped>
.page-breadcrumb {
  margin-bottom: 12px;
}
.page-breadcrumb :deep(.app-breadcrumb) {
  margin-bottom: 0;
}
</style>
