<template>
  <div v-if="items.length || warning" class="ask-report">
    <div v-for="(a, i) in items" :key="a.id || a.reportId || a.fileId || i" class="ask-report__card" :class="{ 'is-minor': !isPrimary(a) }">
      <span class="ask-report__icon" aria-hidden="true">{{ a.kind === 'html' ? '📄' : '📝' }}</span>
      <div class="ask-report__body">
        <div class="ask-report__title">{{ brandText(a.title || a.name) || t('未命名报告') }}</div>
        <div class="ask-report__meta">
          <span>{{ kindText(a) }}</span>
          <span v-if="a.size">{{ formatBytes(a.size) }}</span>
          <span v-if="a.createdAt">{{ a.createdAt }}</span>
        </div>
      </div>
      <div class="ask-report__ops">
        <button type="button" class="ask-report__btn" :title="t('下载报告')" @click="download(a)">
          {{ t('下载') }}
        </button>
      </div>
    </div>

    <div v-if="warning" class="ask-report__warning">{{ brandText(warning) }}</div>
    <div v-if="error" class="ask-report__warning">{{ brandText(error) }}</div>
  </div>
</template>

<script setup>
/**
 * 报告卡片（`finalize_report` 产物）。
 *
 * 下载只使用服务端编号：
 * - 已登记报告用 `reportId` → `/api/v1/reports/{id}/download`；
 * - 尚未登记的实时产物用 `fileId` → `/api/v1/files/{file_id}`。
 * 不接收、不拼接任何服务器文件路径。
 */
import { computed, ref } from 'vue';

import { downloadFile, downloadReport } from '@/api';
import { formatBytes } from '@/utils/attachment';
import { useLocale } from '@/i18n';
import { brandText } from '@/chat/presentation';

const props = defineProps({
  artifacts: { type: Array, default: () => [] },
  warning: { type: String, default: '' },
});

const { t } = useLocale();
const error = ref('');

const items = computed(() =>
  (props.artifacts || []).filter((a) => a && a.kind !== 'chart' && (a.reportId || a.fileId || a.title)),
);

const isPrimary = (a) => a.is_primary || a === items.value[0];

function kindText(a) {
  if (a.kind === 'html') return t('HTML 文档');
  return t('Markdown 文档');
}

async function download(a) {
  error.value = '';
  const fallbackName = a.name || `${a.title || 'report'}.md`;
  try {
    if (a.reportId) await downloadReport(a.reportId, 'md', { fallbackName });
    else if (a.fileId) await downloadFile(a.fileId, fallbackName);
    else error.value = t('该报告缺少可下载的文件编号');
  } catch (e) {
    error.value = (e && e.message) || t('下载失败');
  }
}
</script>

<style scoped>
.ask-report {
  margin-top: 10px;
}
.ask-report__card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--c-primary-light);
  border-radius: var(--r-md);
  background: var(--c-primary-050);
}
.ask-report__card + .ask-report__card {
  margin-top: 6px;
}
.ask-report__card.is-minor {
  border-color: var(--c-line);
  background: var(--c-bg);
}
.ask-report__icon {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border-radius: var(--r-md);
  background: var(--c-bg);
  border: 1px solid var(--c-line-strong);
  font-size: var(--fs-md);
}
.ask-report__body {
  flex: 1;
  min-width: 0;
}
.ask-report__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-body);
  font-weight: 700;
  color: var(--c-text-1);
}
.ask-report__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 2px;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
.ask-report__meta span {
  font-family: var(--font-num);
}
.ask-report__ops {
  flex: 0 0 auto;
  display: flex;
  gap: 6px;
}
.ask-report__btn {
  min-height: 28px;
  padding: 0 12px;
  border: 1px solid var(--c-primary);
  border-radius: 14px;
  background: var(--c-primary);
  color: var(--c-on-primary);
  font: inherit;
  font-size: var(--fs-sm);
  cursor: pointer;
}
.ask-report__btn:hover {
  background: var(--c-primary-dark);
  border-color: var(--c-primary-dark);
}
.ask-report__warning {
  margin-top: 6px;
  font-size: var(--fs-sm);
  color: var(--c-warning);
}
</style>
