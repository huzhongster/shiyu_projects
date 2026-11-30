<script setup lang="ts">
import { ArrowDown, ArrowLeft, ArrowRight, Download, Refresh, ZoomIn, ZoomOut } from '@element-plus/icons-vue'
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import * as pdfjsLib from 'pdfjs-dist/legacy/build/pdf.mjs'
import type { PDFDocumentProxy } from 'pdfjs-dist/legacy/build/pdf.mjs'
import PdfWorker from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'

pdfjsLib.GlobalWorkerOptions.workerSrc = PdfWorker

const props = defineProps<{
  url?: string
}>()

const emit = defineEmits<{
  (e: 'error', error: unknown): void
}>()

const viewerRef = ref<HTMLElement>()
const pageRefs = ref<HTMLCanvasElement[]>([])
const loading = ref(false)
const currentPage = ref(1)
const pageCount = ref(0)
const defaultScale = 1.5
const scale = ref(defaultScale)
const errorMessage = ref('')
const pdfBlob = ref<Blob>()
const { t } = useI18n()

let pdfDoc: PDFDocumentProxy | null = null
let renderVersion = 0

const setPageRef = (el: unknown, index: number) => {
  if (el instanceof HTMLCanvasElement) {
    pageRefs.value[index] = el
  }
}

const cleanup = () => {
  renderVersion += 1
  pageRefs.value = []
  pageCount.value = 0
  currentPage.value = 1
  errorMessage.value = ''
  pdfBlob.value = undefined
  pdfDoc?.destroy()
  pdfDoc = null
}

const getPdfBlob = async (url: string) => {
  const resp = await fetch(url, {
    headers: {
      Accept: 'application/pdf',
    },
  })
  if (!resp.ok) throw new Error(t('error.file_fetch_failed', { status: resp.status }))

  const blob = await resp.blob()
  if (!blob.size) throw new Error(t('error.file_empty'))

  return blob
}

const renderPage = async (pageNumber: number, version: number) => {
  if (!pdfDoc || version !== renderVersion) return

  const canvas = pageRefs.value[pageNumber - 1]
  if (!canvas) return

  const page = await pdfDoc.getPage(pageNumber)
  if (version !== renderVersion) return

  const viewport = page.getViewport({ scale: scale.value })
  const devicePixelRatio = window.devicePixelRatio || 1
  const context = canvas.getContext('2d')
  if (!context) return

  canvas.width = Math.floor(viewport.width * devicePixelRatio)
  canvas.height = Math.floor(viewport.height * devicePixelRatio)
  canvas.style.width = `${viewport.width}px`
  canvas.style.height = `${viewport.height}px`

  context.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0)
  await page.render({
    canvas,
    canvasContext: context,
    viewport,
  }).promise
}

const renderDocument = async () => {
  if (!props.url) return

  cleanup()
  loading.value = true
  const version = renderVersion

  try {
    const blob = await getPdfBlob(props.url)
    if (version !== renderVersion) return

    pdfBlob.value = blob
    const data = new Uint8Array(await blob.arrayBuffer())
    const loadingTask = pdfjsLib.getDocument({ data })
    const nextPdfDoc = await loadingTask.promise
    if (version !== renderVersion) {
      await nextPdfDoc.destroy()
      return
    }

    pdfDoc = nextPdfDoc
    pageCount.value = pdfDoc.numPages
    pageRefs.value = Array.from({ length: pdfDoc.numPages })
    await nextTick()

    for (let pageNumber = 1; pageNumber <= pdfDoc.numPages; pageNumber += 1) {
      await renderPage(pageNumber, version)
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : String(error)
    console.error('PDF render failed:', error)
    emit('error', error)
  } finally {
    if (version === renderVersion) {
      loading.value = false
    }
  }
}

const rerender = async () => {
  if (!pdfDoc) return
  const version = renderVersion
  loading.value = true
  try {
    for (let pageNumber = 1; pageNumber <= pdfDoc.numPages; pageNumber += 1) {
      await renderPage(pageNumber, version)
    }
  } finally {
    if (version === renderVersion) {
      loading.value = false
    }
  }
}

const zoomIn = () => {
  scale.value = Math.min(scale.value + 0.15, 2.5)
  rerender()
}

const zoomOut = () => {
  scale.value = Math.max(scale.value - 0.15, 0.5)
  rerender()
}

const resetZoom = () => {
  scale.value = defaultScale
  rerender()
}

const scrollToPage = (pageNumber: number) => {
  currentPage.value = Math.min(Math.max(pageNumber, 1), pageCount.value || 1)
  pageRefs.value[currentPage.value - 1]?.scrollIntoView({
    behavior: 'smooth',
    block: 'start',
  })
}

const prevPage = () => {
  scrollToPage(currentPage.value - 1)
}

const nextPage = () => {
  scrollToPage(currentPage.value + 1)
}

const downloadFile = () => {
  if (!pdfBlob.value) return

  const link = document.createElement('a')
  const objectUrl = URL.createObjectURL(pdfBlob.value)
  link.href = objectUrl
  link.download = props.url?.split('filename=').at(-1) || 'preview.pdf'
  link.click()
  URL.revokeObjectURL(objectUrl)
}

watch(
  () => props.url,
  () => {
    renderDocument()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  cleanup()
})
</script>

<template>
  <div class="pdf-renderer">
    <div class="pdf-toolbar">
      <div class="toolbar-group">
        <el-button :disabled="currentPage <= 1" text @click="prevPage">
          <el-icon><ArrowLeft /></el-icon>
        </el-button>
        <span class="page-count">{{ currentPage }} / {{ pageCount || '-' }}</span>
        <el-button :disabled="currentPage >= pageCount" text @click="nextPage">
          <el-icon><ArrowRight /></el-icon>
        </el-button>
      </div>

      <div class="toolbar-group">
        <el-button text @click="zoomOut">
          <el-icon><ZoomOut /></el-icon>
        </el-button>
        <button class="zoom-value" type="button" @click="resetZoom">{{ Math.round(scale * 100) }}%</button>
        <el-button text @click="zoomIn">
          <el-icon><ZoomIn /></el-icon>
        </el-button>
      </div>

      <div class="toolbar-group">
        <el-button text @click="renderDocument">
          <el-icon><Refresh /></el-icon>
        </el-button>
        <el-button text @click="downloadFile">
          <el-icon><Download /></el-icon>
        </el-button>
      </div>
    </div>

    <div ref="viewerRef" v-loading="loading" class="pdf-viewer" :element-loading-text="t('error.pdf_loading')">
      <div v-if="pageCount" class="page-list">
        <canvas
          v-for="page in pageCount"
          :key="page"
          :ref="(el: any) => setPageRef(el, page - 1)"
          class="pdf-page"
        ></canvas>
      </div>
      <div v-else-if="!loading" class="empty-pdf">
        <el-icon><ArrowDown /></el-icon>
        <span>{{ errorMessage || t('error.no_preview_content') }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.pdf-renderer {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: #ffffff;
}

.pdf-toolbar {
  height: 3.42rem;
  padding: 0 1.25rem;
  border-bottom: 1px solid #e8ebef;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  background: #ffffff;
  color: #27313c;
  flex: 0 0 auto;
}

.toolbar-group {
  display: flex;
  align-items: center;
  gap: 6px;
}

.page-count {
  min-width: 4.42rem;
  text-align: center;
  color: #4b5563;
  font-size: 13px;
}

.zoom-value {
  min-width: 4.14rem;
  height: 2rem;
  border: 1px solid #e8ebef;
  border-radius: 0.25rem;
  color: #313131;
  background: #f8fafc;
  cursor: pointer;
}

.pdf-viewer {
  flex: 1;
  min-height: 0;
  overflow: auto;
  background: #f3f4f6;
}

.page-list {
  min-height: 100%;
  padding: 1.714rem 0 2.857rem;
  display: grid;
  justify-items: center;
  gap: 1.25rem;
}

.pdf-page {
  display: block;
  background: #fff;
  box-shadow: 0 0.5rem 1.5rem rgba(15, 23, 42, 0.12);
}

.empty-pdf {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.5rem;
  color: #6b7280;
  font-size: 1rem;
}
</style>
