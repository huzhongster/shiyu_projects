<template>
  <!--渲染ai答案-->
  <div class="markdown-content" v-html="safeHtml" @click="onClick"></div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { downloadReport } from '@/api/ai'
import { saveBlob } from '@/utils/download'

const props = defineProps<{
  content: string
}>()

const { t } = useI18n()

// 基础 Markdown 配置
marked.setOptions({
  gfm: true,    // 开启 GitHub 风格（表格、删除线、任务列表）
  breaks: true  // 单个换行符转为 <br>，适配日常换行
})

// 修正常见流式输出问题：代码块标记必须单独起行，否则 marked 会把 ```json 当普通文本
const normalizeMarkdown = (content: string) => {
  return content
      .replace(/\r\n/g, '\n')
      .replace(/([^\n])\s*```([a-zA-Z0-9_-]*)/g, '$1\n\n```$2')
      .replace(/```([a-zA-Z0-9_-]+)[ \t]*\n?/g, '```$1\n')
}

/**
 * 识别后端下载链接（`/download?filename=log/output/x.pdf`）。
 *
 * 链接可能写成相对路径、也可能被模型写成绝对于当前站点的地址，统一用 URL
 * 解析后看 pathname 以 `/download` 结尾且带 `filename` 参数。
 * 取不到就返回空串，调用方按普通链接处理。
 */
const downloadFileOf = (href: string): string => {
  if (!href) return ''
  try {
    const url = new URL(href, window.location.origin)
    if (!url.pathname.endsWith('/download')) return ''
    const name = url.searchParams.get('filename') || ''
    return name.replace(/^\/+/, '')
  } catch {
    return ''
  }
}

// DOMPurify 钩子只在模块级注册一次（HMR 重复执行 setup 时不要叠加）。
let hooksReady = false
const installLinkHooks = () => {
  if (hooksReady) return
  hooksReady = true
  DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    if (!(node instanceof Element) || node.tagName !== 'A') return
    const href = node.getAttribute('href') || ''
    const file = downloadFileOf(href)
    if (file) {
      // 正文里的下载链接不能交给浏览器直接导航：一是会离开当前单页应用，
      // 二是后端下发的绝对地址经开发代理后会变成 127.0.0.1，远程打不开。
      // 这里把文件名记到 data 属性上，点击时改走 axios blob 下载。
      node.setAttribute('data-download', file)
      node.setAttribute('href', '#')
      node.setAttribute('role', 'button')
      node.classList.add('md-download-link')
      return
    }
    // 其余外链一律新窗口，避免把会话页顶掉；noopener 防止被 opener 反向操控。
    if (href) {
      node.setAttribute('target', '_blank')
      node.setAttribute('rel', 'noopener noreferrer')
    }
  })
}

// 最终渲染的安全 HTML
const safeHtml = computed(() => {
  installLinkHooks()
  const rawHtml = marked.parse(normalizeMarkdown(props.content)) as string
  return DOMPurify.sanitize(rawHtml)
})

// 正文链接点击代理：只有带 data-download 的链接会被拦截。
const onClick = async (event: MouseEvent) => {
  const target = event.target as HTMLElement | null
  const anchor = target?.closest?.('a') as HTMLAnchorElement | null
  const file = anchor?.getAttribute('data-download') || ''
  if (!anchor || !file) return
  event.preventDefault()

  const name = decodeURIComponent(file.split('/').pop() || '') || 'download'
  try {
    const blob = await downloadReport(file)
    saveBlob(blob, name)
  } catch (error: any) {
    ElMessage.error(error?.msg || t('ask.artifact.download_failed'))
  }
}
</script>

<style scoped>
.markdown-content {
  line-height: 1.7;
  color: var(--text-color);
  font-size: var(--text-base);
}

/* 通用样式：表格、段落、标题、列表 */
.markdown-content :deep(p) {
  margin: 0.5rem 0;
}

.markdown-content :deep(strong) {
  font-weight: 600;
}

.markdown-content :deep(table) {
  border-collapse: collapse;
  width: 100%;
  margin: 0.857rem 0;
}

.markdown-content :deep(th),
.markdown-content :deep(td) {
  border: 1px solid var(--border-color);
  padding: 0.428rem 0.714rem;
  text-align: left;
}

.markdown-content :deep(th) {
  background-color: #f9fafb;
}

.markdown-content :deep(ul),
.markdown-content :deep(ol) {
  padding-left: 1.428rem;
  margin: 0.5rem 0;
}

.markdown-content :deep(pre) {
  margin: 0.714rem 0;
  padding: 0.857rem;
  border-radius: 0.5rem;
  overflow-x: auto;
  background: #f6f8fa;
}

.markdown-content :deep(code) {
  font-family: Consolas, Monaco, 'Courier New', monospace;
  font-size: 0.928rem;
}

.markdown-content :deep(:not(pre) > code) {
  padding: 0.14rem 0.357rem;
  border-radius: 0.285rem;
  background: #f6f8fa;
}

.markdown-content :deep(h1),
.markdown-content :deep(h2),
.markdown-content :deep(h3) {
  margin: 1rem 0 0.5rem;
  line-height: 1.4;
}

/* 正文里的下载链接：做成按钮观感，提示「点了会下载」而不是「点了会跳转」 */
.markdown-content :deep(.md-download-link) {
  display: inline-flex;
  align-items: center;
  padding: 0 0.4rem;
  border-radius: 0.285rem;
  color: var(--primary-color);
  background: var(--primary-light);
  text-decoration: none;
  cursor: pointer;
}

.markdown-content :deep(.md-download-link):hover {
  text-decoration: underline;
}
</style>
