<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import ContentLoadFailed from '@/components/ContentLoadFailed.vue'
import MdRenderer from '@/components/MdRenderer.vue'

const route = useRoute()

const loadFailed = ref(false)
const mdUrl = ref('')
const previewId = computed(() => String(route.params.id || ''))
const routeFileUrl = computed(() => {
  const value = route.query.markdownUrl || route.query.mdUrl || route.query.md || route.query.pdfUrl || route.query.pdf
  if (Array.isArray(value)) return value[0] || ''
  return typeof value === 'string' ? value : ''
})
const routeMarkdownName = computed(() => previewId.value)

const toMarkdownUrl = (url: string) => {
  return url.replace(/\.pdf(\?.*)?$/i, '.md$1')
}

const toMarkdownUrlByName = (name: string) => {
  const normalizedName = name
    .trim()
    .replace(/^\/?(public\/)?data\//i, '')
    .replace(/\.md$/i, '')

  return normalizedName ? `/data/${normalizedName}.md` : ''
}

const loadFrame = () => {
  loadFailed.value = false
  mdUrl.value = ''

  const nextMdUrl = routeFileUrl.value
    ? toMarkdownUrl(routeFileUrl.value)
    : toMarkdownUrlByName(routeMarkdownName.value)

  if (!nextMdUrl) {
    loadFailed.value = true
    return
  }

  mdUrl.value = nextMdUrl
}

watch(
  [previewId, routeFileUrl, routeMarkdownName],
  () => {
    loadFrame()
  },
  { immediate: true },
)
</script>

<template>
  <section class="preview-wrap">
    <MdRenderer v-if="mdUrl" :url="mdUrl" @error="loadFailed = true" />
    <ContentLoadFailed v-else-if="loadFailed" />
  </section>
</template>

<style scoped lang="scss">
.preview-wrap {
  width: 100%;
  height: 100%;
  background: var(--bg-white);
}
</style>
