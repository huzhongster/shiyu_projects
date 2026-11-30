/**
 * 浏览器端文件交付工具（下载 / 在线预览）。
 *
 * 为什么**一律走 blob**、而不是直接 `window.open(artifact.url)`：
 *
 * 1. 后端下发的 `url` 是绝对地址，host 取自请求头。开发环境下前端通过 Vite
 *    代理访问后端，`changeOrigin: true` 会把 Host 改写成 `127.0.0.1:8020`；
 *    远程浏览器拿到这个地址必然打不开。
 * 2. 即便地址可达，浏览器对 `Content-Disposition: attachment` 的响应不会在
 *    新标签页里渲染，只会触发一次下载，用户看到的是「闪一下就没了」。
 * 3. `url` 里的文件名是 URL 编码的（中文会被编码成 %E5%8E%8B…），直接用它当
 *    保存名会得到一串乱码；axios 取回 blob 后由前端决定 `download` 属性，
 *    才能保住真实的中文文件名。
 *
 * 所以统一流程是：axios 取字节 → Blob → 前端触发保存 / 预览。
 */

/** 触发浏览器保存 Blob 为本地文件。 */
export const saveBlob = (blob: Blob, filename: string): void => {
  const objectUrl = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename || 'download'
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  // 立即回收会让部分浏览器（Safari / 旧版 Chrome）下载到 0 字节，延迟回收。
  setTimeout(() => URL.revokeObjectURL(objectUrl), 10_000)
}

/**
 * 预开一个空白标签页。
 *
 * 必须在用户点击的**同步**阶段调用：`window.open` 只有在用户手势的调用栈里
 * 才不会被拦截，等 `await` 取完 blob 再开必然被弹窗拦截器干掉。
 */
export const preOpenTab = (): Window | null => {
  const win = window.open('about:blank', '_blank')
  return win && !win.closed ? win : null
}

/**
 * 在预开（或新开）的标签页里显示 Blob。
 *
 * @param blob  要展示的内容
 * @param win   :func:`preOpenTab` 预开的窗口；为空则此处新开一个
 * @returns 是否成功展示
 */
export const showBlobInTab = (blob: Blob, win?: Window | null): boolean => {
  const objectUrl = URL.createObjectURL(blob)
  const target = win && !win.closed ? win : window.open(objectUrl, '_blank')
  if (!target) {
    URL.revokeObjectURL(objectUrl)
    return false
  }
  // 预开的 about:blank 需要手动导航；新开的已经在加载 objectUrl 了。
  if (target.location.href === 'about:blank' || target.location.href === '') {
    target.location.href = objectUrl
  }
  // 标签页可能被用户长期开着，回收交给定时器兜底（浏览器在导航后会自行持有引用）。
  setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
  return true
}

/** 从 `/download?filename=xxx` 这类链接里取出 `filename`（已解码）；取不到返回空串。 */
export const filenameFromUrl = (url: string): string => {
  const raw = String(url || '')
  if (!raw) return ''
  const match = raw.match(/[?&]filename=([^&#]+)/)
  if (!match) return ''
  try {
    return decodeURIComponent(match[1])
  } catch {
    return match[1]
  }
}

/**
 * 统一归一化后端下发的文件路径。
 *
 * 产物对象同时带 `path`（相对项目根）和 `url`（绝对地址），历史数据里还可能
 * 只有 `url`。优先 `path`，缺失时从 `url` 里抠 `filename`。
 */
export const resolveArtifactPath = (item: any): string => {
  const direct = String(item?.path || '').trim()
  if (direct) return direct.replace(/^\/+/, '')
  return filenameFromUrl(item?.url)
}
