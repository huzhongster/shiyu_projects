/**
 * 模板导入（BAS/PROD 通用）。
 *
 * - `GET  /api/v1/imports/templates`                 模板定义（列、必填、类型、枚举）
 * - `GET  /api/v1/imports/templates/{code}/download` 下载空模板 CSV
 * - `POST /api/v1/imports/precheck`                  预检（不落库，返回逐行错误与冲突）
 * - `POST /api/v1/imports/execute`                   执行（受 `IMPORT_TEMPLATE` 能力开关门禁）
 * - `GET  /api/v1/imports/jobs`                      导入任务列表
 * - `GET  /api/v1/imports/jobs/{id}/errors`          全量错误清单 CSV
 */

import { API_BASE, getAccessToken } from './http'
import { http } from './http'

export type ImportMode = 'ADD_ONLY' | 'UPSERT' | 'STRICT'

export const IMPORT_MODES: Array<{ value: ImportMode; label: string; hint: string }> = [
  { value: 'ADD_ONLY', label: '仅新增', hint: '已存在的编码直接跳过，不更新' },
  { value: 'UPSERT', label: '存在即更新', hint: '按唯一键匹配，存在则覆盖字段' },
  { value: 'STRICT', label: '严格模式', hint: '存在任一行错误则整批回滚' },
]

export interface ImportColumn {
  key: string
  label: string
  required: boolean
  type?: string
  enum?: string[] | null
  maxLength?: number | null
  ref?: string | null
  default?: unknown
}

export interface ImportTemplate {
  templateType: string
  name: string
  entity: string
  hint?: string | null
  columns: ImportColumn[]
}

export interface ImportRowError {
  row: number
  field?: string | null
  message: string
}

export interface ImportPrecheck {
  templateType: string
  templateName: string
  mode: ImportMode | string
  rowCnt: number
  okCnt: number
  updateCnt: number
  skipCnt: number
  errCnt: number
  pass: boolean
  errors: ImportRowError[]
  conflicts: Array<Record<string, unknown>>
}

export interface ImportExecuteResult {
  jobId: number
  jobNo: string
  templateType: string
  mode: string
  status: string
  rowCnt: number
  okCnt: number
  skipCnt: number
  errCnt: number
  message?: string | null
  errors: ImportRowError[]
}

export interface ImportJobRow {
  id: number
  jobNo: string
  templateType: string
  mode: string
  status: string
  rowCnt: number
  okCnt: number
  skipCnt: number
  errCnt: number
  message?: string | null
  createdAt?: string | null
}

export const importsApi = {
  templates: (): Promise<{ list: ImportTemplate[]; total: number }> =>
    http.get<{ list: ImportTemplate[]; total: number }>('/imports/templates'),
  /** 下载导入模板（后端生成带 UTF-8 BOM 的 CSV）。 */
  templateDownload: (code: string): Promise<void> =>
    downloadFile(`/imports/templates/${encodeURIComponent(code)}/download`, `${code}-template.csv`),
  /** 下载某次导入的全量错误清单。 */
  errorsCsv: (jobId: number | string): Promise<void> =>
    downloadFile(`/imports/jobs/${encodeURIComponent(String(jobId))}/errors`, `import-${jobId}-errors.csv`),
  precheck: (payload: {
    templateType: string
    mode: ImportMode
    rows?: Array<Record<string, unknown>>
    fileBase64?: string
    fileName?: string
  }): Promise<ImportPrecheck> => http.post<ImportPrecheck>('/imports/precheck', payload),
  execute: (payload: {
    templateType: string
    mode: ImportMode
    rows?: Array<Record<string, unknown>>
    fileBase64?: string
    fileName?: string
  }): Promise<ImportExecuteResult> => http.post<ImportExecuteResult>('/imports/execute', payload),
  jobs: (pageSize = 20): Promise<{ list: ImportJobRow[]; total: number }> =>
    http.get<{ list: ImportJobRow[]; total: number }>('/imports/jobs', {
      query: { page: 1, pageSize },
    }),
  job: (id: number): Promise<ImportJobRow & { errors?: ImportRowError[] }> =>
    http.get<ImportJobRow & { errors?: ImportRowError[] }>(`/imports/jobs/${id}`),
}

/**
 * 下载后端直接产出的文件（CSV/附件）。
 *
 * 走原生 `fetch` 而不是 `http`：响应体是二进制且不带统一信封，
 * 还需要从 `Content-Disposition` 里取真实文件名。
 */
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const token = getAccessToken()
  const response = await fetch(`${API_BASE}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  })
  if (!response.ok) {
    throw new Error(`下载失败（HTTP ${response.status}）`)
  }
  const disposition = response.headers.get('content-disposition') ?? ''
  const matched = /filename="?([^";]+)"?/i.exec(disposition)
  const filename = matched?.[1] ?? fallbackName
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  try {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}
