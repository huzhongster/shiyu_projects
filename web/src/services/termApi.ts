/**
 * `/api/v1/terms/*` 术语别名词典。
 *
 * 后端返回 `{ objects, map, alias, list, total, customizedCount, maxAliasLength }`：
 * - `map` 是 `"entity.fieldKey" → 展示文案` 的扁平字典，前端渲染时直接查；
 * - `alias` 是打印占位符短名表（`wo_no → 工单号`），供 `{{label:wo_no}}` 使用；
 * - `objects` 用于术语维护界面（按对象分组列出可改字段）。
 */

import { http } from './http'

export interface TermField {
  entity: string
  fieldKey: string
  defaultLabel: string
  alias: string | null
  customized: boolean
  status?: string
  sortNo?: number
  id?: number | null
}

export interface TermObject {
  entity: string
  label: string
  fields: TermField[]
}

export interface TermDict {
  objects: TermObject[]
  map: Record<string, string>
  /** 打印占位符短名 → 展示文案，例如 `{ wo_no: '工单号' }` */
  alias: Record<string, string>
  list?: TermField[]
  total: number
  customizedCount: number
  maxAliasLength: number
}

export const termsApi = {
  dict: (): Promise<TermDict> => http.get<TermDict>('/terms/dict'),
  save: (payload: {
    entity: string
    fieldKey: string
    alias: string
  }): Promise<TermDict> => http.post<TermDict>('/terms', payload),
  batch: (items: Array<{ entity: string; fieldKey: string; alias: string }>): Promise<TermDict> =>
    http.post<TermDict>('/terms/batch', { items }),
  reset: (entity?: string): Promise<TermDict> =>
    http.post<TermDict>('/terms/reset', entity ? { entity } : {}),
  remove: (id: number): Promise<{ deleted: boolean }> => http.delete<{ deleted: boolean }>(`/terms/${id}`),
}
