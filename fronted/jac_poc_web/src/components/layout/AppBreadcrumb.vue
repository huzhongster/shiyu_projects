<template>
  <nav v-if="items.length" class="app-breadcrumb" :aria-label="t('common.breadcrumb')">
    <ol class="app-breadcrumb__list">
      <li v-for="(item, index) in items" :key="item.key" class="app-breadcrumb__item">
        <router-link
          v-if="!item.current && item.to"
          v-slot="{ href, navigate }"
          :to="item.to"
          custom
        >
          <a class="app-breadcrumb__link" :href="href" @click="navigate">{{ t(item.labelKey) }}</a>
        </router-link>
        <span v-else class="app-breadcrumb__current" aria-current="page">{{ t(item.labelKey) }}</span>
        <span v-if="index < items.length - 1" class="app-breadcrumb__sep" aria-hidden="true">/</span>
      </li>
    </ol>
  </nav>
</template>

<script setup>
import { useLocale } from '@/i18n';

defineProps({
  items: { type: Array, default: () => [] },
});

const { t } = useLocale();
</script>

<style scoped>
.app-breadcrumb {
  margin-bottom: 4px;
}
.app-breadcrumb__list {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0;
  list-style: none;
  margin: 0;
  padding: 0;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.app-breadcrumb__item {
  display: inline-flex;
  align-items: center;
  color: var(--c-text-2);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.app-breadcrumb__link {
  color: var(--c-text-2);
  text-decoration: none;
  transition: color 0.15s ease;
}
.app-breadcrumb__link:hover {
  color: var(--c-primary);
  text-decoration: underline;
  text-underline-offset: 2px;
}
.app-breadcrumb__link:focus-visible {
  outline: 2px solid var(--c-primary);
  outline-offset: 2px;
  border-radius: 2px;
}
.app-breadcrumb__current {
  color: var(--c-text-1);
}
.app-breadcrumb__sep {
  margin: 0 6px;
  color: var(--c-text-2);
}
</style>
