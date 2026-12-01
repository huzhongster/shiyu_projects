/**
 * 图纸管理 API 客户端（RD-001~009 / MOB-07）。
 *
 * 两处特殊通道：
 * - **上传**：`POST /drawings/upload` 走 multipart（100MB 上限），返回 `fileKey`，
 *   再由「新增版本」把它挂到图纸上，避免大文件走 JSON/base64。
 * - **预览 / 下载**：`/raw` ` /download` 是二进制流且需要 Bearer 令牌，
 *   所以用 `openBlob()` 拿回 objectURL 交给 `<img>` / `<iframe>`，
 *   用完必须 `releaseBlob()` 释放，否则移动端会攒内存。
 */

import { API_BASE, getAccessToken, http } from './http'
import type { Tone } from './qualityTypes'

export interface PageQuery {
  page?: number
  pageSize?: number
  keyword?: string
  [key: string]: unknown
}

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export function toNumber(value: unknown): number {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  return Number.isFinite(num) ? num : 0
}

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

/* ------------------------------------------------------------------ 类型 */
export interface DrawingVersion {
  id: number
  drawingId: number
  version: string
  seq: number
  fileKey: string
  originName?: string | null
  fileSize?: number | null
  contentType?: string | null
  previewKind: string
  previewLabel?: string | null
  checksum?: string | null
  status: string
  statusLabel?: string | null
  isControlled: boolean
  allowDownload?: boolean | null
  allowPrint?: boolean | null
  changeNote?: string | null
  uploadedByName?: string | null
  submittedAt?: string | null
  approvedByName?: string | null
  approvedAt?: string | null
  obsoleteReason?: string | null
  ocrText?: string | null
}

export interface DrawingLink {
  id: number
  drawingId: number
  versionId?: number | null
  linkType: string
  linkTypeLabel?: string | null
  targetId?: number | null
  targetCode?: string | null
  targetName?: string | null
  note?: string | null
}

export interface Drawing {
  id: number
  drawingNo: string
  name: string
  category: string
  categoryLabel?: string | null
  productId?: number | null
  productCode?: string | null
  productName?: string | null
  currentVersionId?: number | null
  currentVersion?: string | null
  currentVersionStatus?: string | null
  status: string
  statusLabel?: string | null
  statusTone?: string | null
  ownerId?: number | null
  ownerName?: string | null
  deptId?: number | null
  allowDownload: boolean
  allowPrint: boolean
  allowDownloadEffective?: boolean
  allowPrintEffective?: boolean
  notifyUserIds?: number[] | null
  lastChangedAt?: string | null
  versionCount?: number
  linkCount?: number
  note?: string | null
  previewKind?: string | null
  previewLabel?: string | null
  originName?: string | null
  versions?: DrawingVersion[]
  links?: DrawingLink[]
  accessCount?: number
  allowedEvents?: string[]
}

export interface DrawingMeta {
  status: Record<string, string>
  statusTones: Record<string, Tone>
  versionStatus: Record<string, string>
  category: Record<string, string>
  previewKind: Record<string, string>
  linkType: Record<string, string>
  access: Record<string, string>
  extensions: string[]
  maxMb: number
  watermarkEnabled: boolean
  allowDownloadDefault: boolean
  notifyOnChange: boolean
  ocrEnabled: boolean
}

export interface DrawingStats {
  total: number
  controlled: number
  pending: number
  draft: number
  obsolete: number
  changed7d: number
  deniedAccess: number
  allowDownload: number
  buckets: Array<{ code: string; label: string; count: number }>
}

export interface DrawingAccessLog {
  id: number
  drawingId: number
  versionId?: number | null
  userId?: number | null
  userName?: string | null
  action: string
  actionLabel?: string | null
  denied: boolean
  reason?: string | null
  watermark?: string | null
  ip?: string | null
  createdAt?: string | null
}

export interface DrawingAccessResult {
  drawingId: number
  versionId: number
  version: string
  fileKey: string
  originName?: string | null
  previewKind: string
  contentType?: string | null
  fileSize: number
  watermark?: string | null
  allowDownload: boolean
  allowPrint: boolean
  url: string
}

export interface OcrHit {
  drawingId: number
  versionId: number
  version: string
  originName?: string | null
  snippet: string
}

/** 图纸列表 / 全文检索共用的分页结构；关键字检索时会额外带 OCR 命中片段。 */
export type DrawingPage = PageData<Drawing> & { ocrHits?: OcrHit[] }

export interface UploadResult {
  fileKey: string
  originName: string
  fileSize: number
  contentType?: string | null
  previewKind: string
  previewLabel: string
}

/* ------------------------------------------------------------------ 二进制 */
export async function openBlob(path: string): Promise<string> {
  const token = getAccessToken()
  const response = await fetch(`${API_BASE}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (!response.ok) throw new Error(`文件读取失败（HTTP ${response.status}）`)
  const blob = await response.blob()
  return URL.createObjectURL(blob)
}

export function releaseBlob(url: string | null): void {
  if (url && url.startsWith('blob:')) URL.revokeObjectURL(url)
}

export async function uploadFile(file: File): Promise<UploadResult> {
  const form = new FormData()
  form.append('file', file)
  const token = getAccessToken()
  const response = await fetch(`${API_BASE}/drawings/upload`, {
    method: 'POST',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: form,
  })
  const text = await response.text()
  const envelope = text ? (JSON.parse(text) as { code: number; message?: string; data?: UploadResult }) : null
  if (!envelope || envelope.code !== 0) {
    throw new Error(envelope?.message || `上传失败（HTTP ${response.status}）`)
  }
  return envelope.data as UploadResult
}

/* ------------------------------------------------------------------ 接口 */
export const drawingApi = {
  meta: () => http.get<DrawingMeta>('/drawings/meta'),
  stats: () => http.get<DrawingStats>('/drawings/stats'),
  page: (query: PageQuery) => http.get<DrawingPage>('/drawings', { query: clean(query) }),
  search: (query: PageQuery) =>
    http.get<DrawingPage>('/drawings/search', { query: clean(query) }),
  detail: (id: number) => http.get<Drawing>(`/drawings/${id}`),
  create: (body: Record<string, unknown>) => http.post<Drawing>('/drawings', body),
  update: (id: number, body: Record<string, unknown>) => http.put<Drawing>(`/drawings/${id}`, body),
  remove: (id: number) => http.delete<{ deleted: boolean }>(`/drawings/${id}`),
  versions: (id: number) => http.get<DrawingVersion[]>(`/drawings/${id}/versions`),
  addVersion: (id: number, body: Record<string, unknown>) =>
    http.post<DrawingVersion>(`/drawings/${id}/versions`, body),
  updateVersion: (id: number, versionId: number, body: Record<string, unknown>) =>
    http.put<DrawingVersion>(`/drawings/${id}/versions/${versionId}`, body),
  removeVersion: (id: number, versionId: number) =>
    http.delete<{ deleted: boolean }>(`/drawings/${id}/versions/${versionId}`),
  submitVersion: (id: number, versionId: number) =>
    http.post<DrawingVersion>(`/drawings/${id}/versions/${versionId}/submit`, {}),
  approveVersion: (id: number, versionId: number, body: Record<string, unknown> = {}) =>
    http.post<DrawingVersion>(`/drawings/${id}/versions/${versionId}/approve`, body),
  rejectVersion: (id: number, versionId: number, body: Record<string, unknown> = {}) =>
    http.post<DrawingVersion>(`/drawings/${id}/versions/${versionId}/reject`, body),
  obsoleteVersion: (id: number, versionId: number, body: Record<string, unknown> = {}) =>
    http.post<DrawingVersion>(`/drawings/${id}/versions/${versionId}/obsolete`, body),
  restoreVersion: (id: number, versionId: number) =>
    http.post<DrawingVersion>(`/drawings/${id}/versions/${versionId}/restore`, {}),
  writeOcr: (id: number, versionId: number, text: string) =>
    http.post<DrawingVersion>(`/drawings/${id}/versions/${versionId}/ocr`, { text }),
  access: (id: number, body: Record<string, unknown> = {}) =>
    http.post<DrawingAccessResult>(`/drawings/${id}/access`, body),
  accessLogs: (query: PageQuery) =>
    http.get<PageData<DrawingAccessLog>>('/drawings/access-logs', { query: clean(query) }),
  ofWorkOrder: (woId: number) => http.get<Drawing[]>(`/drawings/work-orders/${woId}`),
  snapshots: (woId: number) => http.get<Record<string, unknown>[]>(`/drawings/work-orders/${woId}/snapshots`),
  captureSnapshot: (woId: number) =>
    http.post<{ created: number; items: Record<string, unknown>[] }>(`/drawings/work-orders/${woId}/snapshot`, {}),
  links: (id: number) => http.get<DrawingLink[]>(`/drawings/${id}/links`),
  addLink: (id: number, body: Record<string, unknown>) =>
    http.post<DrawingLink>(`/drawings/${id}/links`, body),
  removeLink: (id: number, linkId: number) =>
    http.delete<{ deleted: boolean }>(`/drawings/${id}/links/${linkId}`),
  rawUrl: (id: number, versionId: number) => `/drawings/${id}/versions/${versionId}/raw`,
  downloadUrl: (id: number, versionId: number) => `/drawings/${id}/versions/${versionId}/download`,
}
