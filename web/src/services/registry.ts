import type { PageQuery, PageResult } from '@/types/ui'

export type PageDataService = (query: PageQuery) => Promise<PageResult<Record<string, unknown>>>

const services = new Map<string, PageDataService>()

/**
 * 兜底解析器：`source.key = 'page:WO-05'` 这类按页面生成的数据源
 * 无需逐条注册，由工厂在首次访问时按需构建并缓存。
 */
let fallbackFactory: ((key: string) => PageDataService | undefined) | undefined

export function setServiceFallback(factory: (key: string) => PageDataService | undefined): void {
  fallbackFactory = factory
}

export function registerService(key: string, service: PageDataService): void {
  services.set(key, service)
}

export function resolveService(key: string): PageDataService {
  const cached = services.get(key)
  if (cached) return cached
  const built = fallbackFactory?.(key)
  if (built) {
    services.set(key, built)
    return built
  }
  throw new Error(`数据源「${key}」尚未注册`)
}
