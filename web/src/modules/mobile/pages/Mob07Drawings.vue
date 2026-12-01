<script setup lang="ts">
/**
 * MOB-07 图纸移动端查看（RD-001~009）。
 *
 * 车间用 PDA / 手机看图纸：搜索 → 点开 → 后端 `access` 接口留痕并下发水印文本，
 * 前端把水印平铺盖在预览上（截图也带着水印）；无下载权限时只给看、不给存。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { useAppStore } from '@/app/store'
import {
  drawingApi,
  openBlob,
  releaseBlob,
  type Drawing,
  type DrawingAccessResult,
  type DrawingVersion,
} from '@/services/drawingApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const store = useAppStore()

const keyword = ref('')
const loading = ref(false)
const rows = ref<Drawing[]>([])
const total = ref(0)
const error = ref('')

const viewerOpen = ref(false)
const viewerBusy = ref(false)
const viewerError = ref('')
const viewerRow = ref<Drawing | null>(null)
const viewerVersion = ref<DrawingVersion | null>(null)
const access = ref<DrawingAccessResult | null>(null)
const previewUrl = ref<string | null>(null)
const zoom = ref(1)

const watermark = computed(() => access.value?.watermark ?? '')
const previewKind = computed(() => access.value?.previewKind ?? 'CAD')
const canDownload = computed(() => access.value?.allowDownload ?? false)
const canPrint = computed(() => access.value?.allowPrint ?? false)

async function load(): Promise<void> {
  loading.value = true
  try {
    const data = await drawingApi.search({ keyword: keyword.value, page: 1, pageSize: 30 })
    rows.value = data.list ?? []
    total.value = data.total ?? 0
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

let searchTimer: number | undefined
watch(keyword, () => {
  if (searchTimer) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => void load(), 320)
})

async function openViewer(row: Drawing, version?: DrawingVersion): Promise<void> {
  viewerOpen.value = true
  viewerBusy.value = true
  viewerError.value = ''
  viewerRow.value = row
  viewerVersion.value = version ?? null
  zoom.value = 1
  access.value = null
  releaseBlob(previewUrl.value)
  previewUrl.value = null
  try {
    const result = await drawingApi.access(row.id, {
      action: 'VIEW',
      versionId: version?.id ?? null,
    })
    access.value = result
    if (result.previewKind !== 'CAD') previewUrl.value = await openBlob(result.url)
  } catch (err) {
    viewerError.value = errorMessage(err)
  } finally {
    viewerBusy.value = false
  }
}

function closeViewer(): void {
  viewerOpen.value = false
  releaseBlob(previewUrl.value)
  previewUrl.value = null
  access.value = null
  viewerRow.value = null
  viewerVersion.value = null
}

/** 后端版本号自带到 V 前缀（如 V1），此处只做空值兜底。 */
function versionText(value?: string | null): string {
  return (value ?? '').trim() || '—'
}

async function download(): Promise<void> {
  const row = viewerRow.value
  const result = access.value
  if (!row || !result) return
  if (!result.allowDownload) {
    store.notify('该图纸未开放下载权限，请联系图纸管理员', 'error')
    return
  }
  try {
    const payload = await drawingApi.access(row.id, {
      action: 'DOWNLOAD',
      versionId: result.versionId,
    })
    const url = await openBlob(drawingApi.downloadUrl(row.id, payload.versionId))
    const link = document.createElement('a')
    link.href = url
    link.download = payload.originName ?? 'drawing'
    link.click()
    window.setTimeout(() => releaseBlob(url), 4000)
    store.notify('下载已开始，操作已留痕', 'success')
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

function zoomIn(): void {
  zoom.value = Math.min(3, Number((zoom.value + 0.25).toFixed(2)))
}

function zoomOut(): void {
  zoom.value = Math.max(0.5, Number((zoom.value - 0.25).toFixed(2)))
}

function resetZoom(): void {
  zoom.value = 1
}

onMounted(() => void load())
onBeforeUnmount(() => {
  if (searchTimer) window.clearTimeout(searchTimer)
  releaseBlob(previewUrl.value)
})
</script>

<template>
  <div class="mob-drawings" data-testid="mob-drawings">
    <div class="mob-drawings__search">
      <input
        v-model="keyword"
        class="mob-drawings__input"
        type="search"
        placeholder="搜索图纸号 / 名称 / 产品"
        data-testid="mob-drawing-search"
      />
    </div>

    <p v-if="error" class="mob-drawings__error">{{ error }}</p>
    <p v-else-if="loading" class="mob-drawings__hint">加载中…</p>
    <p v-else-if="!rows.length" class="mob-drawings__hint">没有匹配的图纸</p>

    <ul class="mob-drawings__list">
      <li v-for="row in rows" :key="row.id">
        <button type="button" class="mob-drawings__card" @click="openViewer(row)">
          <div class="mob-drawings__card-head">
            <span class="mob-drawings__no">{{ row.drawingNo }}</span>
            <span class="mob-drawings__ver">{{ versionText(row.currentVersion) }}</span>
          </div>
          <div class="mob-drawings__name">{{ row.name }}</div>
          <div class="mob-drawings__meta">
            {{ row.categoryLabel ?? row.category }} · {{ row.statusLabel ?? row.status }}
            <template v-if="row.allowDownloadEffective === false"> · 仅可查看</template>
          </div>
          <div v-if="row.productName" class="mob-drawings__meta">产品 {{ row.productName }}</div>
        </button>
      </li>
    </ul>
    <p v-if="rows.length" class="mob-drawings__hint">共 {{ total }} 份，点开即记录访问</p>

    <!-- 全屏查看 -->
    <div v-if="viewerOpen" class="mob-viewer" data-testid="mob-drawing-viewer">
      <header class="mob-viewer__bar">
        <button type="button" aria-label="关闭" @click="closeViewer">✕</button>
        <span class="mob-viewer__title">
          {{ viewerRow?.drawingNo }} · {{ versionText(access?.version ?? viewerVersion?.version ?? viewerRow?.currentVersion) }}
        </span>
        <button type="button" aria-label="下载" :disabled="!canDownload" @click="download">⤓</button>
      </header>

      <main class="mob-viewer__body">
        <p v-if="viewerBusy" class="mob-viewer__hint">加载中…</p>
        <p v-else-if="viewerError" class="mob-drawings__error">{{ viewerError }}</p>
        <template v-else-if="access">
          <div class="mob-viewer__stage">
            <img
              v-if="previewKind === 'IMAGE' && previewUrl"
              :src="previewUrl"
              :style="{ transform: `scale(${zoom})` }"
              alt="图纸预览"
              class="mob-viewer__media"
            />
            <iframe
              v-else-if="previewUrl"
              :src="previewUrl"
              title="图纸预览"
              class="mob-viewer__frame"
            />
            <div v-else class="mob-viewer__cad">
              <p>该格式（{{ previewKind }}）需在电脑端查看</p>
              <p class="mob-viewer__hint">{{ access.originName ?? '' }}</p>
            </div>
            <div v-if="watermark" class="mob-viewer__watermark" aria-hidden="true">
              <span v-for="index in 12" :key="index">{{ watermark }}</span>
            </div>
          </div>

          <div class="mob-viewer__tools">
            <button type="button" aria-label="缩小" @click="zoomOut">−</button>
            <button type="button" aria-label="重置" @click="resetZoom">{{ Math.round(zoom * 100) }}%</button>
            <button type="button" aria-label="放大" @click="zoomIn">＋</button>
          </div>

          <p class="mob-viewer__hint">
            {{ access.originName ?? '' }}
            <template v-if="access.fileSize"> · {{ (access.fileSize / 1024 / 1024).toFixed(2) }} MB</template>
          </p>
          <p class="mob-viewer__hint">
            水印：{{ watermark || '未开启' }} · 下载{{ canDownload ? '已授权' : '未授权' }} ·
            打印{{ canPrint ? '已授权' : '未授权' }}
          </p>
          <p class="mob-viewer__hint">本次访问已留痕（含设备与时间）</p>
        </template>
      </main>
    </div>
  </div>
</template>

<style scoped>
.mob-drawings {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap);
}

.mob-drawings__search { position: sticky; top: 0; z-index: var(--z-sticky); padding-bottom: var(--sp-1); background: var(--canvas); }

.mob-drawings__input {
  width: 100%;
  height: var(--mob-input-h);
  padding: 0 var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--mob-r);
  background: var(--surface);
  color: var(--text-1);
  font-size: var(--mob-t);
}

.mob-drawings__list { display: flex; flex-direction: column; gap: var(--mob-gap); margin: 0; padding: 0; list-style: none; }

.mob-drawings__card {
  display: flex;
  width: 100%;
  flex-direction: column;
  gap: 4px;
  padding: var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--mob-r);
  background: var(--surface);
  text-align: left;
}

.mob-drawings__card-head { display: flex; align-items: center; justify-content: space-between; }
.mob-drawings__no { color: var(--brand-600, #D9540F); font-size: var(--mob-t-sub); font-weight: 600; }
.mob-drawings__ver { padding: 2px 8px; border-radius: 999px; background: var(--fill-3, #EFEFEF); color: var(--text-2); font-size: var(--mob-t-code); }
.mob-drawings__name { color: var(--text-1); font-size: var(--mob-t); font-weight: 600; }
.mob-drawings__meta { color: var(--text-3); font-size: var(--mob-t-sub); }
.mob-drawings__hint { color: var(--text-3); font-size: var(--mob-t-sub); text-align: center; }
.mob-drawings__error { color: var(--danger); font-size: var(--mob-t-sub); }

.mob-viewer {
  position: fixed;
  z-index: var(--z-modal, 1000);
  inset: 0;
  display: flex;
  flex-direction: column;
  background: #101010;
}

.mob-viewer__bar {
  display: grid;
  grid-template-columns: var(--touch-min) 1fr var(--touch-min);
  align-items: center;
  height: var(--mob-nav-h);
  background: #1B1B1B;
  color: #FFFFFF;
}

.mob-viewer__bar button {
  width: var(--touch-min);
  height: var(--touch-min);
  border: 0;
  background: transparent;
  color: inherit;
  font-size: var(--mob-t-xl);
}

.mob-viewer__bar button:disabled { opacity: 0.35; }
.mob-viewer__title { overflow: hidden; font-size: var(--mob-t-sub); text-align: center; text-overflow: ellipsis; white-space: nowrap; }

.mob-viewer__body { flex: 1; overflow: auto; padding: var(--mob-pad); }

.mob-viewer__stage {
  position: relative;
  overflow: hidden;
  border-radius: var(--mob-r);
  background: #FFFFFF;
}

.mob-viewer__media { display: block; width: 100%; height: auto; transform-origin: center top; }
.mob-viewer__frame { width: 100%; height: 70vh; border: 0; }
.mob-viewer__cad { display: flex; min-height: 220px; flex-direction: column; align-items: center; justify-content: center; color: var(--text-2); }

.mob-viewer__watermark {
  position: absolute;
  inset: 0;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  align-content: space-around;
  gap: 12px;
  pointer-events: none;
}

.mob-viewer__watermark span {
  color: rgba(0, 0, 0, 0.16);
  font-size: var(--mob-t-code);
  white-space: nowrap;
  transform: rotate(-24deg);
  text-align: center;
}

.mob-viewer__tools { display: flex; gap: var(--mob-gap); justify-content: center; margin: var(--mob-gap) 0 0; }

.mob-viewer__tools button {
  min-width: 64px;
  height: var(--mob-btn-h);
  border: 1px solid rgba(255, 255, 255, 0.2);
  border-radius: var(--mob-r);
  background: rgba(255, 255, 255, 0.08);
  color: #FFFFFF;
  font-size: var(--mob-t);
}

.mob-viewer__hint { margin: 6px 0 0; color: rgba(255, 255, 255, 0.6); font-size: var(--mob-t-sub); text-align: center; }
</style>
