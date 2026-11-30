<script setup lang="ts">
/**
 * 助手消息的渲染容器：正文（Markdown）+ 产物交付区。
 *
 * 历史包袱说明：这里原本只渲染 `ext === 'pdf'` 与 `ext === 'html'` 两种产物，
 * md / png / csv / xlsx / json / log 全部静默不显示；下载是把 `item.url` 里的
 * `filename=` 直接切出来当文件名（得到 `log%2Foutput%2F…` 这样的乱码），预览是
 * `window.open(item.inline_url)`（绝对地址，远程浏览器必然打不开）。
 *
 * 这些逻辑已全部收进 `ArtifactList.vue`（统一走 axios blob），本组件只负责布局。
 */
import AiMarkdown from '@/components/AiMarkdown.vue'
import ArtifactList from './ArtifactList.vue'

defineProps<{
  content: string
  otherContent?: any
}>()
</script>

<template>
  <div class="ai-response">
    <AiMarkdown :content="content" />
    <ArtifactList
        v-if="otherContent?.artifacts?.length"
        :artifacts="otherContent.artifacts"
    />
  </div>
</template>

<style scoped lang="scss">
.ai-response {
  flex: 1;
  min-width: 0;
}
</style>
