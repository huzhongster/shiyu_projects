export interface ApiMenuRecord {
  id?: string | number
  code?: string
  name?: string
  name_zh?: string
  name_en?: string
  path?: string
  file_path?: string
  menu_group?: string
  desc_zh?: string
  desc_en?: string
  description?: string
  icon?: string
  sort_order?: string | number
  is_active?: boolean | string | number
  created_at?: string
  updated_at?: string
}

export interface MenuItem {
  id: string
  rawId?: string | number
  code: string
  name: string
  name_zh: string
  name_en: string
  nameKey: string
  path: string
  icon: string
  menu_group?: string
  groupKey?: string
  groupNameZh?: string
  groupNameEn?: string
  description?: string
  desc_zh?: string
  desc_en?: string
  descKey?: string
  sortOrder?: number
  isActive?: boolean
  query?: string
  auth?: string
  hasPermission?: boolean
}