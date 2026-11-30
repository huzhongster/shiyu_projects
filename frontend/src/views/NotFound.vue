<script setup lang="ts">
import { useI18n } from 'vue-i18n'

const { t } = useI18n()
</script>

<template>
  <main class="not-found-page">
    <section class="not-found-content">
      <p class="status-code">404</p>
      <h1>{{ t('error.page_not_found') }}</h1>
      <p>{{ t('error.page_not_found_desc') }}</p>
      <router-link class="back-link" to="/">{{ t('error.back_home') }}</router-link>
    </section>
  </main>
</template>

<style scoped lang="scss">
.not-found-page {
  width: 100%;
  height: 100%;
  display: grid;
  place-items: center;
  background: var(--bg-page);
}

.not-found-content {
  text-align: center;

  .status-code {
    margin: 0;
    color: var(--primary-color);
    font-size: var(--text-6xl);
    font-weight: 800;
    line-height: 1;
  }

  h1 {
    margin: var(--spac-base) 0 var(--spac-xs);
    color: var(--text-title);
    font-size: var(--text-4xl);
  }

  p {
    margin: 0;
    color: var(--text-secondary);
  }
}

.back-link {
  display: inline-block;
  line-height: var(--home-btn-h);
  margin-top: var(--spac-lg);
  padding: 0 var(--spac-md);
  border-radius: var(--rounded-sm);
  color: var(--text-white);
  background: var(--primary-color);
}
</style>
