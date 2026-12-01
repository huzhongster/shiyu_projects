import type { Component } from 'vue'

import type { DeviceKind } from '@/types/schema'
import type { ModuleRoute, PageComponentLoader, RouteModule } from '@/types/navigation'
import { createPageSchema } from '@/pages/_engine/schemaFactory'
import type { PageDefinition } from '@/pages/_engine/schemaFactory'
import type { PageSchemaLoader } from '@/types/schema'

/** 页面级覆盖：可以换成自定义组件，也可以换成自定义 schema 加载器。 */
export interface ModuleOverride {
  schema?: PageSchemaLoader
  component?: Component | PageComponentLoader
}

interface ModuleDefinition {
  module: string
  moduleLabel: string
  pathPrefix: string
  layout: 'web' | 'mobile' | 'terminal' | 'none'
  device?: DeviceKind
  definitions: PageDefinition[]
  overrides?: Partial<Record<string, ModuleOverride>>
}

export function defineModuleRoutes(options: ModuleDefinition): RouteModule {
  const routes = options.definitions.map<ModuleRoute>((definition) => {
    const override = options.overrides?.[definition.id]
    const base = {
      id: definition.id,
      path: `${options.pathPrefix}/${definition.id}`,
      title: definition.title,
      layout: options.layout,
      device: options.device ?? definition.device,
      pageKind: definition.kind,
      contentHeader: definition.contentHeader,
      padded: definition.padded,
      breadcrumbs: definition.breadcrumbs,
    }
    if (override?.component) {
      return { ...base, component: override.component }
    }
    return { ...base, schema: override?.schema ?? (async () => createPageSchema(definition)) }
  })
  return { routes }
}
