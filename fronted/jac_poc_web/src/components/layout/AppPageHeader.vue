<template>
  <header class="page-head app-page-head">
    <div class="app-page-head__text">
      <AppBreadcrumb :items="breadcrumbs" />
      <h1 class="page-title">{{ title }}<small v-if="subtitle">{{ subtitle }}</small></h1>
      <slot name="description" />
    </div>
    <div v-if="$slots.actions" class="app-page-head__actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<script setup>
import AppBreadcrumb from './AppBreadcrumb.vue';

defineProps({
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  breadcrumbs: { type: Array, default: () => [] },
});
</script>

<style scoped>
.app-page-head {
  display: flex;
  align-items: flex-start;
  gap: 16px;
}
.app-page-head__text { min-width: 0; }
.app-page-head__actions { margin-left: auto; display: flex; align-items: center; gap: 12px; }
</style>
