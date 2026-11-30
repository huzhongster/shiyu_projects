<script setup lang="ts">
/**
 * 产物交付区：把后端 `done` 事件里的 `artifacts` 渲染成用户能点的下载入口。
 *
 * 数据契约（后端 `core.artifacts.collect_artifacts`）：
 *
 *   { name, ext, kind, size, mtime, path, url, inline_url, is_primary }
 *
 * 三条必须遵守的规则：
 *  1. **只用 `path` 取文件**，绝不用 `url`：`url` 的 host 来自请求头，经开发
 *     代理（changeOrigin）会变成 127.0.0.1，远程浏览器打不开。
 *  2. **`is_primary` 由后端算**（report > html > md）。前端不猜：没有 PDF 渲染
 *     器的部署里主报告是 html，前端自己按后缀挑会挑空。
 *  3. **`artifacts` 为空时整块不渲染**，不要留一个「暂无产物」的占位。
 */
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { DataAnalysis, Document, Download, Files, Picture, Tickets, View } from '@element-plus/icons-vue'
import { downloadReport } from '@/api/ai'
import { formatSize } from '../ai'
import { filenameFromUrl, preOpenTab, saveBlob, showBlobInTab } from '@/utils/download'

const props = defineProps<{
  artifacts: any[]
}>()

const { t } = useI18n()

/** 能直接在新标签页里渲染的后缀；xlsx / docx 浏览器无法预览，只给下载。 */
const PREVIEWABLE = new Set(['pdf', 'html', 'md', 'png', 'jpg', 'jpeg', 'csv', 'txt', 'json', 'log'])

const KIND_ICON: Record<string, any> = {
  report: Tickets,
  html: Document,
  md: Document,
  image: Picture,
  data: DataAnalysis,
  log: Files,
  file: Files,
}

const extOf = (item: any) => String(item?.ext || '').toLowerCase()
const pathOf = (item: any) => String(item?.path || '').trim().replace(/^\/+/, '')

const primary = computed(() => props.artifacts?.find((item: any) => item?.is_primary) || null)
const others = computed(() => (props.artifacts || []).filter((item: any) => item !== primary.value))

const iconOf = (item: any) => KIND_ICON[item?.kind] || Files
const canPreview = (item: any) => PREVIEWABLE.has(extOf(item))

// 显示用文件名：后端给的是磁盘上的真实名（可能是 `xxx_20260101_120000.md`），
// 去扩展名让标题更干净，扩展名以标签形式跟在后面。
const titleOf = (item: any) => {
  const name = String(item?.name || '')
  const ext = extOf(item)
  if (!ext) return name
  const suffix = `.${ext}`
  return name.toLowerCase().endsWith(suffix) ? name.slice(0, -suffix.length) : name
}

const kindLabel = (item: any) => t(`ask.artifact.kind.${item?.kind || 'file'}`)

/** 正在下载/预览的 key，用于给对应按钮转圈（同一条目不同操作互不干扰）。 */
const busyKey = ref('')

const fileOf = (item: any) => {
  const path = pathOf(item)
  if (path) return path
  // 历史数据可能只有 url；兜底从 filename 参数里取。
  return filenameFromUrl(item?.url)
}

const download = async (item: any) => {
  const path = fileOf(item)
  const name = String(item?.name || '') || path.split('/').pop() || 'download'
  if (!path) {
    ElMessage.warning(t('ask.report.filename_missing'))
    return
  }
  const key = `${path}#download`
  if (busyKey.value) return
  busyKey.value = key
  try {
    const blob = await downloadReport(path)
    saveBlob(blob, name)
  } catch (error: any) {
    ElMessage.error(error?.msg || t('ask.artifact.download_failed'))
  } finally {
    busyKey.value = ''
  }
}

const preview = async (item: any) => {
  const path = fileOf(item)
  if (!path) {
    ElMessage.warning(t('ask.report.filename_missing'))
    return
  }
  const key = `${path}#preview`
  if (busyKey.value) return
  busyKey.value = key
  // 先同步开标签页：await 之后 window.open 会被弹窗拦截器挡住。
  const tab = preOpenTab()
  try {
    const blob = await downloadReport(path, true)
    let shown = false
    if (extOf(item) === 'md') {
      // 后端 inline 返回 text/markdown，浏览器会当附件下载，这里自己包一层 HTML。
      const text = await blob.text()
      const html = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>${DOMPurify.sanitize(titleOf(item))}</title>
<style>
body{font-family:-apple-system,'Segoe UI','Microsoft YaHei','Noto Sans CJK SC',sans-serif;
max-width:900px;margin:2.5rem auto;padding:0 1.2rem;line-height:1.75;color:#1f2937}
h1,h2,h3{border-bottom:1px solid #e5e7eb;padding-bottom:.3rem}
table{border-collapse:collapse;width:100%;margin:1rem 0}
th,td{border:1px solid #d1d5db;padding:.4rem .6rem;text-align:left}
th{background:#f3f4f6}
pre{background:#f6f8fa;padding:.8rem;border-radius:6px;overflow:auto}
blockquote{border-left:4px solid #93c5fd;margin:1rem 0;padding:.2rem 1rem;color:#4b5563}
</style></head><body>${DOMPurify.sanitize(marked.parse(text) as string)}</body></html>`
      shown = showBlobInTab(new Blob([html], { type: 'text/html;charset=utf-8' }), tab)
    } else {
      shown = showBlobInTab(blob, tab)
    }
    if (!shown) {
      tab?.close()
      ElMessage.warning(t('ask.artifact.popup_blocked'))
    }
  } catch (error: any) {
    tab?.close()
    ElMessage.error(error?.msg || t('ask.artifact.preview_failed'))
  } finally {
    busyKey.value = ''
  }
}
</script>

<template>
  <div v-if="artifacts?.length" class="artifact-list">
    <!-- 主报告：唯一带「下载 + 预览」两个按钮的强提示区 -->
    <div v-if="primary" class="artifact-primary">
      <div class="artifact-primary__icon">
        <el-icon><component :is="iconOf(primary)" /></el-icon>
      </div>
      <div class="artifact-primary__meta">
        <div class="artifact-primary__name" :title="primary.name">{{ titleOf(primary) }}</div>
        <div class="artifact-primary__sub">
          {{ kindLabel(primary) }} · {{ formatSize(primary.size || 0) }}
        </div>
      </div>
      <div class="artifact-primary__actions">
        <el-button
            type="primary"
            size="default"
            :icon="Download"
            :loading="busyKey === `${pathOf(primary)}#download`"
            :disabled="!!busyKey && busyKey !== `${pathOf(primary)}#download`"
            @click="download(primary)"
        >
          {{ t('ask.artifact.download') }}
        </el-button>
        <el-button
            v-if="canPreview(primary)"
            :icon="View"
            :loading="busyKey === `${pathOf(primary)}#preview`"
            :disabled="!!busyKey && busyKey !== `${pathOf(primary)}#preview`"
            @click="preview(primary)"
        >
          {{ t('ask.artifact.preview') }}
        </el-button>
      </div>
    </div>

    <!-- 其余产物：数据表 / 图表 / 日志等，统一为可点击的卡片 -->
    <div v-if="others.length" class="artifact-grid">
      <div
          v-for="item in others"
          :key="item.path || item.name"
          class="artifact-card"
          :title="item.name"
          @click="download(item)"
      >
        <div class="artifact-card__icon">
          <el-icon><component :is="iconOf(item)" /></el-icon>
        </div>
        <div class="artifact-card__meta">
          <div class="artifact-card__name">{{ item.name }}</div>
          <div class="artifact-card__sub">{{ kindLabel(item) }} · {{ formatSize(item.size || 0) }}</div>
        </div>
        <el-button
            class="artifact-card__btn"
            text
            type="primary"
            :icon="Download"
            :loading="busyKey === `${pathOf(item)}#download`"
            @click.stop="download(item)"
        />
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.artifact-list {
  margin-top: var(--spac-sm);
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
}

.artifact-primary {
  display: flex;
  align-items: center;
  gap: var(--spac-sm);
  padding: var(--spac-sm);
  background-color: var(--bg-white);
  border: 1px solid var(--primary-light);
  border-radius: var(--rounded-sm);
  box-shadow: var(--shadow-primary-hover);

  &__icon {
    flex: none;
    width: 2.8rem;
    height: 2.8rem;
    display: flex;
    justify-content: center;
    align-items: center;
    font-size: 1.6rem;
    color: var(--primary-color);
    background-color: var(--primary-light);
    border-radius: var(--rounded-sm);
  }

  &__meta {
    flex: 1;
    min-width: 0;
  }

  &__name {
    font-size: var(--text-base);
    font-weight: bold;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__sub {
    margin-top: 0.15rem;
    font-size: var(--text-2xs);
    color: var(--text-grey);
  }

  &__actions {
    flex: none;
    display: flex;
    align-items: center;
    gap: var(--spac-2xs);
  }
}

.artifact-grid {
  display: flex;
  flex-wrap: wrap;
  gap: var(--spac-sm);
}

.artifact-card {
  display: flex;
  align-items: center;
  gap: var(--spac-sm);
  min-width: 15rem;
  max-width: 24rem;
  padding: var(--spac-2xs) var(--spac-xs);
  background-color: var(--bg-white);
  border: 1px solid var(--bg-white);
  border-radius: var(--rounded-sm);
  cursor: pointer;
  transition: 0.2s;

  &:hover {
    color: var(--primary-color);
    border-color: var(--primary-light);
    box-shadow: var(--shadow-primary-hover);
  }

  &__icon {
    flex: none;
    width: 2.2rem;
    height: 2.2rem;
    display: flex;
    justify-content: center;
    align-items: center;
    font-size: 1.2rem;
    color: var(--primary-color);
    background-color: var(--primary-light);
    border-radius: var(--rounded-sm);
  }

  &__meta {
    flex: 1;
    min-width: 0;
  }

  &__name {
    font-size: var(--text-sm);
    font-weight: bold;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__sub {
    font-size: var(--text-2xs);
    color: var(--text-grey);
  }

  &__btn {
    flex: none;
    font-size: var(--text-xl);
  }
}

@media (max-width: 640px) {
  .artifact-primary {
    flex-wrap: wrap;

    &__actions {
      width: 100%;
      justify-content: flex-end;
    }
  }

  .artifact-card {
    max-width: 100%;
    width: 100%;
  }
}
</style>
