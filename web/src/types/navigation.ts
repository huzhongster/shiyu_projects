import type { Component } from 'vue'
import type { DeviceKind, PageKind } from './schema'
import type { PageSchemaLoader } from './schema'

export interface NavigationItem {
  id: string
  label: string
  path?: string
  icon?: string
  badge?: number
  children?: NavigationItem[]
}

/** 动态 import 的页面加载器：可直接返回组件，也可返回 ES 模块对象。 */
export type PageComponentLoader = () => Promise<Component | { default: Component }>

export interface ModuleRoute {
  id: string
  path: string
  title: string
  layout: 'web' | 'mobile' | 'terminal' | 'none'
  device?: DeviceKind
  pageKind?: PageKind
  contentHeader?: boolean
  /** 为 true 时即使 pageKind 属于 {L,R,B} 也保留左右内边距。 */
  padded?: boolean
  schema?: PageSchemaLoader
  component?: Component | PageComponentLoader
  breadcrumbs?: string[]
}

export interface RouteModule {
  routes: ModuleRoute[]
}
