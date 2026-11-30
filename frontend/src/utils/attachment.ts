/**
 * 附件相关的纯函数（不碰 DOM / 不碰网络），方便直接单测。
 *
 * 与后端 `conf/attachment_limits.json` 的关系：这里的默认值只是**兜底**，真实限额
 * 由 `GET /api/portal/status` 的 `limits`（`maxImages / maxDocs / maxFiles /
 * maxMb / maxImageMb / allowedExts`）覆盖 —— 前端只在本地做「别传了，先提示」的快速拦截，
 * 最终判定权在后端。
 *
 * 对照 JAC POC 的 `src/utils/attachment.js`，差异：
 *   * 去掉 `webp` / `bmp`（长城后端白名单里没有）；
 *   * 文案改由 i18n 提供，这里只返回结构化原因 `{ code, params }`。
 */

/** `accept` 属性值（文件选择器里的「所有支持的格式」） */
export const ACCEPT = [
  '.md', '.pdf', '.png', '.jpg', '.jpeg',
  '.csv', '.xlsx', '.log', '.txt', '.html', '.json', '.docx',
].join(',')

export const IMAGE_EXTS = new Set(['.png', '.jpg', '.jpeg'])

export interface AttachmentLimits {
  /** 单次最多几张图片（与文档分开计数） */
  maxImages: number
  /** 单次最多几个文档（与图片分开计数） */
  maxDocs: number
  /** 总量兜底（>= maxImages + maxDocs 时才不会误挡） */
  maxFiles: number
  maxMb: number
  maxImageMb: number
  allowedExts: string[]
}

export const DEFAULT_LIMITS: AttachmentLimits = {
  maxImages: 5,
  maxDocs: 5,
  maxFiles: 10,
  maxMb: 50,
  maxImageMb: 10,
  allowedExts: ACCEPT.split(','),
}

/** 取小写后缀（含点）；`.tar.gz` 只算 `.gz`，与后端 `Path(name).suffix` 一致 */
export function extOf(name: string): string {
  const base = String(name || '').split(/[\\/]/).pop() || ''
  const dot = base.lastIndexOf('.')
  return dot <= 0 ? '' : base.slice(dot).toLowerCase()
}

/** 后缀 → 'image' | 'document' | ''（未知 / 不支持） */
export function fileKind(
  name: string,
  limits: AttachmentLimits = DEFAULT_LIMITS,
): 'image' | 'document' | '' {
  const ext = extOf(name)
  const allowed = limits?.allowedExts || DEFAULT_LIMITS.allowedExts
  if (!ext || !allowed.includes(ext)) return ''
  return IMAGE_EXTS.has(ext) ? 'image' : 'document'
}

/** 人话大小：1024 进制，1 位小数（`1.5 MB`） */
export function formatBytes(bytes: number): string {
  const n = Number(bytes) || 0
  if (n <= 0) return '0 B'
  if (n < 1024) return `${n} B`
  const units = ['KB', 'MB', 'GB']
  let value = n / 1024
  let i = 0
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024
    i += 1
  }
  return `${value.toFixed(1)} ${units[i]}`
}

export interface RejectedFile {
  file: File
  name: string
  /** i18n key，交给调用方翻译，纯函数里不碰 i18n */
  code:
    | 'ask.upload.reject_ext'
    | 'ask.upload.reject_size'
    | 'ask.upload.reject_count'
    | 'ask.upload.reject_count_image'
    | 'ask.upload.reject_count_doc'
  params: Record<string, string | number>
}

/** 从「已选附件」里取类型：优先用现成的 `kind`，没有就按文件名判（兼容旧调用） */
function kindOfItem(
  item: { name?: string; kind?: string },
  limits: AttachmentLimits,
): 'image' | 'document' | '' {
  const kind = String(item?.kind || '')
  if (kind === 'image' || kind === 'document') return kind
  return fileKind(String(item?.name || ''), limits)
}

/**
 * 上传前本地校验，返回 `{ ok, rejected }`。
 *
 * 规则与后端保持一致（免得用户传完才被拒）：
 * - 后缀不在白名单 → 拒绝
 * - 图片按 `maxImageMb`，文档按 `maxMb` → 拒绝
 * - **图片与文档分别计数**：已有 + 新增的图片合计超过 `maxImages` → 拒绝，
 *   文档同理（`maxDocs`）；两者互不挤占名额
 * - 再按 `maxFiles` 做总量兜底（配置为 0 或未给时跳过）
 * - 同名文件重复选择 → 忽略（避免用户拖两次同一张图）
 */
export function validateFiles(
  files: File[] | FileList | null | undefined,
  opts: Partial<AttachmentLimits> & { existing?: Array<{ name?: string; kind?: string }> } = {},
): { ok: File[]; rejected: RejectedFile[] } {
  const limits: AttachmentLimits = { ...DEFAULT_LIMITS, ...(opts || {}) } as AttachmentLimits
  const existing = Array.isArray(opts.existing) ? opts.existing : []
  const ok: File[] = []
  const rejected: RejectedFile[] = []
  const taken = new Set(existing.map((f) => String((f && f.name) || '')))

  const maxImages = Number(limits.maxImages) || 0
  const maxDocs = Number(limits.maxDocs) || 0
  const maxFiles = Number(limits.maxFiles) || 0

  // 已有附件的分类计数：图片/文档各自独立
  let imageCount = 0
  let docCount = 0
  for (const item of existing) {
    const k = kindOfItem(item, limits)
    if (k === 'image') imageCount += 1
    else if (k === 'document') docCount += 1
  }

  for (const file of Array.from(files || [])) {
    const name = String((file && file.name) || '')
    if (!file || !name) continue
    if (taken.has(name)) continue // 重复选择：静默忽略，不打扰用户

    const kind = fileKind(name, limits)
    if (!kind) {
      rejected.push({
        file,
        name,
        code: 'ask.upload.reject_ext',
        params: { ext: extOf(name) || '—' },
      })
      continue
    }
    if (kind === 'image' && maxImages > 0 && imageCount >= maxImages) {
      rejected.push({
        file,
        name,
        code: 'ask.upload.reject_count_image',
        params: { max: maxImages },
      })
      continue
    }
    if (kind === 'document' && maxDocs > 0 && docCount >= maxDocs) {
      rejected.push({ file, name, code: 'ask.upload.reject_count_doc', params: { max: maxDocs } })
      continue
    }
    if (maxFiles > 0 && existing.length + ok.length >= maxFiles) {
      rejected.push({ file, name, code: 'ask.upload.reject_count', params: { max: maxFiles } })
      continue
    }
    const limitMb = kind === 'image' ? Number(limits.maxImageMb) : Number(limits.maxMb)
    if (limitMb > 0 && Number(file.size) > limitMb * 1024 * 1024) {
      rejected.push({ file, name, code: 'ask.upload.reject_size', params: { size: limitMb } })
      continue
    }
    taken.add(name)
    if (kind === 'image') imageCount += 1
    else docCount += 1
    ok.push(file)
  }
  return { ok, rejected }
}

/** 后端上传返回的单个文件 DTO → 前端展示 / 发送需要的结构 */
export interface UploadedAttachment {
  file_id: string
  name: string
  ext: string
  size: number
  kind: 'image' | 'document'
  mime: string
  path: string
  previewUrl: string
  parseStatus: string
  format: string
  rows: number
  chars: number
  summaryLine: string
  error: string
}

export function toAttachment(dto: any): UploadedAttachment {
  const name = String(dto?.name || '未命名')
  const ext = String(dto?.ext || extOf(name))
  const kind: 'image' | 'document' = (dto?.kind === 'image' || IMAGE_EXTS.has(ext))
    ? 'image'
    : 'document'
  return {
    file_id: String(dto?.file_id || dto?.attachmentId || ''),
    name,
    ext,
    size: Number(dto?.size ?? dto?.bytes ?? 0),
    kind,
    mime: String(dto?.mime || ''),
    path: String(dto?.path || ''),
    previewUrl: String(dto?.previewUrl || dto?.url || ''),
    parseStatus: String(dto?.parseStatus || ''),
    format: String(dto?.format || ''),
    rows: Number(dto?.rows || 0),
    chars: Number(dto?.chars || 0),
    summaryLine: String(dto?.summaryLine || ''),
    error: String(dto?.error || ''),
  }
}
