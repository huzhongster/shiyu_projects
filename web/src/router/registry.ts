import type { RouteModule, ModuleRoute } from '@/types/navigation'

type RouteModuleFile = {
  default?: RouteModule
  routeModule?: RouteModule
}

const files = import.meta.glob<RouteModuleFile>('../modules/*/routes.ts', { eager: true })

export const moduleRoutes: ModuleRoute[] = Object.values(files).flatMap((file) => {
  const routeModule = file.default ?? file.routeModule
  if (!routeModule) throw new Error('模块 routes.ts 必须默认导出 RouteModule')
  return routeModule.routes
})

export function routesForLayout(layout: ModuleRoute['layout']): ModuleRoute[] {
  return moduleRoutes.filter((route) => route.layout === layout)
}
