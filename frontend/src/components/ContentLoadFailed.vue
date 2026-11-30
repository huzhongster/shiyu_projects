<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { WarningFilled } from '@element-plus/icons-vue'

const { t } = useI18n()
</script>

<template>
  <section class="content-load-failed">
    <el-icon class="failed-icon"><WarningFilled /></el-icon>
    <h2>{{ t('error.content_load_failed') }}</h2>
    <p>{{ t('error.content_load_retry') }}</p>
  </section>
</template>

<style scoped lang="scss">
.content-load-failed {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  gap: var(--spac-base);
}

.failed-icon {
  color: var(--red-color);
  font-size: var(--text-6xl);
}

h2 {
  color: var(--text-title);
  font-size: var(--text-2xl);
  font-weight: 700;
}

p {
  color: var(--text-secondary);
  font-size: var(--text-base);
}
</style>
