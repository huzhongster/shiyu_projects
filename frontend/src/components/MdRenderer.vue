<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import AiMarkdown from '@/components/AiMarkdown.vue'
import ContentLoadFailed from '@/components/ContentLoadFailed.vue'

const props = defineProps<{
  url?: string
}>()

const emit = defineEmits<{
  (e: 'error', error: unknown): void
}>()

const loading = ref(false)
const loadFailed = ref(false)
const markdownContent = ref('')
const { t } = useI18n()
let loadVersion = 0

const cleanup = () => {
  loadVersion += 1
  loadFailed.value = false
  markdownContent.value = ''
}

const fetchMarkdown = async (url: string) => {
  const resp = await fetch(url, {
    headers: {
      Accept: 'text/markdown, text/plain, */*',
    },
  })

  if (!resp.ok) throw new Error(t('error.file_fetch_failed', { status: resp.status }))

  const text = await resp.text()
  if (!text.trim()) throw new Error(t('error.file_empty'))

  return text
}

const renderDocument = async () => {
  if (!props.url) {
    cleanup()
    return
  }

  cleanup()
  loading.value = true
  const version = loadVersion

  try {
    const content = await fetchMarkdown(props.url)
    if (version !== loadVersion) return

    markdownContent.value = content
  } catch (error) {
    if (version !== loadVersion) return

    loadFailed.value = true
    console.error('Markdown render failed:', error)
    emit('error', error)
  } finally {
    if (version === loadVersion) {
      loading.value = false
    }
  }
}

watch(
  () => props.url,
  () => {
    void renderDocument()
  },
  { immediate: true },
)

defineExpose({
  renderDocument,
})
</script>

<template>
  <section v-loading="loading" class="md-renderer" :element-loading-text="t('error.markdown_loading')">
    <AiMarkdown v-if="markdownContent" :content="markdownContent" class="markdown-view" />
    <ContentLoadFailed v-else-if="loadFailed" />
  </section>
</template>

<style scoped lang="scss">
.md-renderer {
  width: 100%;
  height: 100%;
  padding: 1.5rem;
  overflow: auto;
  background: #ffffff;
}

.markdown-view {
  max-width: 80%;
  margin: 0 auto;
}
</style>
