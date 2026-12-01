import 'vue-router'
import type { DeviceKind, PageKind, PageSchemaLoader } from './schema'

declare module 'vue-router' {
  interface RouteMeta {
    title?: string
    breadcrumbs?: string[]
    device?: DeviceKind
    pageKind?: PageKind
    contentHeader?: boolean
    schemaLoader?: PageSchemaLoader
  }
}

export {}
