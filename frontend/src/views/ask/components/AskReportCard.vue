<template>
  <div v-if="items.length" class="ask-report">
    <div v-if="primary" class="ask-report__main">
      <span class="ask-report__icon">
        <el-icon><Tickets /></el-icon>
      </span>
      <div class="ask-report__head">
        <div class="ask-report__title">{{ titleOf(primary) }}</div>
        <div class="ask-report__meta">
          {{ kindLabel(primary) }} · {{ formatBytes(primary.size) }}
        </div>
      </div>
      <button
        class="ask-report__btn"
        type="button"
        :disabled="!!busy"
        :title="t('下载报告')"
        @click="download(primary)"
      >
        <el-icon><Download /></el-icon>
        {{ t('下载报告') }}
      </button>
    </div>

    <div v-if="others.length" class="ask-report__others">
      <button
        v-for="item in others"
        :key="item.id || item.path"
        class="ask-report__other"
        type="button"
        :disabled="!!busy"
        :title="item.name"
        @click="download(item)"
      >
        <el-icon><Document /></el-icon>
        <span class="ask-report__other-name">{{ item.name }}</span>
        <span class="ask-report__other-size">{{ formatBytes(item.size) }}</span>
        <el-icon class="ask-report__other-dl"><Download /></el-icon>
      </button>
    </div>

    <div v-if="warning" class="ask-report__warning">{{ warning }}</div>
  </div>
</template>

<script setup>
/**
 * 报告产物卡片：主报告（通常是 PDF）大卡 + 其它格式小卡。
 *
 * 后端在回答结束后生成 `log/output/<thread>/reports/*.pdf|md`，通过
 * `meta.artifacts` / `done.artifacts` 下发；历史回放时从 assistant extras 恢复。
 * 下载统一走 `httpDownload`，这样文件不存在/路径不允许时能显示后端真实原因，
 * 而不是 `window.open` 打开一个空白页。
 */
import { computed, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { Document, Download, Tickets } from '@/components/ui/icons';
import { httpDownload } from '@/api/http';
import { formatBytes } from '@/utils/attachment';
import { useLocale } from '@/i18n';

const props = defineProps({
  artifacts: { type: Array, default: () => [] },
  /** PDF 生成失败等提示；有值时在卡片底部显示 */
  warning: { type: String, default: '' },
});

const { t } = useLocale();
const busy = ref('');

const items = computed(() => (props.artifacts || []).filter((item) => item && item.path));
const primary = computed(
  () => items.value.find((item) => item.is_primary) || items.value[0] || null,
);
const others = computed(() => items.value.filter((item) => item !== primary.value));

function titleOf(item) {
  const title = String(item?.title || '').trim();
  if (title) return title;
  const name = String(item?.name || '');
  return name.replace(/\.[^.]+$/, '') || t('分析报告');
}

function kindLabel(item) {
  const ext = String(item?.ext || '').toLowerCase();
  if (ext === 'pdf' || item?.kind === 'report') return t('PDF 报告');
  if (ext === 'md') return t('Markdown 文档');
  return t('文件');
}

async function download(item) {
  if (!item?.path) {
    ElMessage.warning(t('缺少报告文件名'));
    return;
  }
  if (busy.value) return;
  busy.value = String(item.id || item.path);
  try {
    await httpDownload(
      '/download',
      { path: item.path },
      { fallbackName: item.name || 'report', timeout: 120000 },
    );
    ElMessage.success(t('已开始下载报告'));
  } catch (err) {
    ElMessage.error(err?.message || t('报告下载失败'));
  } finally {
    busy.value = '';
  }
}
</script>

<style scoped lang="scss">
@use '@/styles/mixins' as *;

.ask-report {
  margin: 10px 0 6px;

  &__main {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 12px 14px;
    border: 1px solid var(--c-primary-200, #b9d8ef);
    border-radius: var(--r-lg);
    background: var(--c-primary-050, #f2f8fd);
  }

  &__icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 38px;
    height: 38px;
    flex: 0 0 auto;
    border-radius: var(--r-md);
    background: var(--c-primary);
    color: var(--c-on-primary);
    font-size: 20px;
  }

  &__head { min-width: 0; flex: 1; }

  &__title {
    color: var(--c-text-1);
    font-size: var(--fs-md);
    font-weight: 600;
    @include ellipsis;
  }

  &__meta {
    margin-top: 2px;
    color: var(--c-text-3);
    font-size: var(--fs-xs);
  }

  &__btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    flex: 0 0 auto;
    height: 30px;
    padding: 0 12px;
    border: 1px solid var(--c-primary);
    border-radius: var(--r-md);
    background: var(--c-primary);
    color: var(--c-on-primary);
    font-size: var(--fs-sm);
    cursor: pointer;
    @include focus-ring;

    &:hover:not(:disabled) { background: var(--c-primary-dark); border-color: var(--c-primary-dark); }
    &:disabled { opacity: 0.6; cursor: not-allowed; }
  }

  &__others {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 8px;
  }

  &__other {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    max-width: 100%;
    padding: 4px 8px;
    border: 1px solid var(--c-line-strong);
    border-radius: var(--r-sm);
    background: var(--c-bg);
    color: var(--c-text-2);
    font-size: var(--fs-xs);
    cursor: pointer;
    @include focus-ring;

    &:hover:not(:disabled) { border-color: var(--c-primary); color: var(--c-primary); }
    &:disabled { opacity: 0.6; cursor: not-allowed; }
  }

  &__other-name { @include ellipsis; max-width: 260px; }
  &__other-size { color: var(--c-text-3); font-family: var(--ff-mono); }
  &__other-dl { color: var(--c-text-3); }

  &__warning {
    margin-top: 8px;
    padding: 6px 10px;
    border-radius: var(--r-sm);
    background: var(--c-warning-bg, #fdf6ec);
    color: var(--c-warning, #b88230);
    font-size: var(--fs-xs);
    line-height: 1.5;
  }

  @media (max-width: 640px) {
    &__main { flex-wrap: wrap; }
    &__btn { width: 100%; justify-content: center; }
    &__other-name { max-width: 180px; }
  }
}
</style>
