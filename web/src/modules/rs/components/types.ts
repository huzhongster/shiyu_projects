/** 报表筛选条字段描述。 */

export interface FilterOption {
  label: string
  value: string | number
}

export type RsFilterField =
  | { key: string; label: string; type: 'input'; placeholder?: string; width?: number }
  | { key: string; label: string; type: 'select'; options: FilterOption[]; placeholder?: string }
  | { key: string; label: string; type: 'tags'; options: FilterOption[] }
  | { key: string; label: string; type: 'range'; fromKey: string; toKey: string }
  | { key: string; label: string; type: 'month' }
