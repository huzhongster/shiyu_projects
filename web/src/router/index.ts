import type { Component } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import type { RouteLocationNormalized, RouteLocationRaw, RouteRecordRaw } from 'vue-router'
import AppShell from '@/components/business/AppShell.vue'
import MobileLayout from '@/app/layouts/MobileLayout.vue'
import TerminalLayout from '@/app/layouts/TerminalLayout.vue'
import SchemaPage from '@/pages/_engine/SchemaPage.vue'
import { PRODUCT_NAME } from '@/app/brand'
import { canOpenPage, firstAvailablePath, permissionForPage } from '@/app/permissions'
import { ensureLogin } from '@/services/auth'
import { getAccessToken } from '@/services/http'
import { moduleRoutes, routesForLayout } from './registry'
import type { ModuleRoute, PageComponentLoader } from '@/types/navigation'

/** 无权限页的路由名（守卫与路由表共用，避免拼错字符串） */
const FORBIDDEN_NAME = 'FORBIDDEN'

function toRoute(route: ModuleRoute): RouteRecordRaw {
  let component: RouteRecordRaw['component']
  if (route.schema) {
    component = SchemaPage
  } else if (route.component) {
    const source = route.component
    if (typeof source !== 'function') {
      component = source
    } else {
      // 直接用「返回 Promise 的加载函数」，避免 vue-router 对
      // defineAsyncComponent 包装给出告警；同时兼容 ESM 模块对象。
      component = async () => {
        const loaded = await (source as PageComponentLoader)()
        const resolved = typeof loaded === 'function' ? loaded : loaded.default
        return resolved as Component
      }
    }
  } else {
    throw new Error(`路由 ${route.id} 必须配置 schema 或 component`)
  }
  return {
    path: route.path.replace(/^\//, ''),
    name: route.id,
    component,
    meta: {
      title: route.title,
      breadcrumbs: route.breadcrumbs ?? [route.title],
      ...(route.device ? { device: route.device } : {}),
      ...(route.pageKind ? { pageKind: route.pageKind } : {}),
      contentHeader: route.contentHeader ?? true,
      ...(route.schema ? { schemaLoader: route.schema } : {}),
    },
  }
}

/**
 * 终端 / 大屏页面挂在 `/terminal` `/screen` 父路由下，
 * 而页面定义自身已带完整前缀（`/screen/SCR-01`），
 * 直接用相对路径会拼成 `/screen/screen/SCR-01`，这里剥掉重复前缀。
 */
function toNestedRoute(route: ModuleRoute, prefix: string): RouteRecordRaw {
  const raw = toRoute(route)
  const head = `${prefix.replace(/^\//, '')}/`
  return { ...raw, path: raw.path.startsWith(head) ? raw.path.slice(head.length) : raw.path }
}

const webRoutes = routesForLayout('web').map(toRoute)
// 移动端页面定义自带 `/mobile/xxx` 前缀，挂在 `/mobile` 父路由下要剥掉，
// 否则会拼成 `/mobile/mobile/MOB-01`，导致移动端整块 404。
const mobileRoutes = routesForLayout('mobile').map((route) => toNestedRoute(route, '/mobile'))
const terminalRoutes = routesForLayout('terminal')
// 无壳页面（登录页等）直接挂在根路由下，必须保留前导 `/`，
// `toRoute` 剥掉斜杠是为了当子路由用，这里要补回来。
const noneRoutes = routesForLayout('none')
  .map(toRoute)
  .map((route) => ({ ...route, path: `/${route.path}` }))

/**
 * 兼容被编码成 hash 的旧链接。
 *
 * 端口转发 / 简单浏览器里，`#/cfg/CFG-01` 常被写成 `#%2Fcfg%2FCFG-01`；
 * 本应用使用 history 模式，hash 不参与匹配，这里直接把路径纠正回来，
 * 避免用户看到「地址有内容但页面空白/回到了默认页」。
 */
function normalizeLegacyHash(): void {
  const raw = window.location.hash.replace(/^#/, '')
  if (!raw) return
  let decoded = raw
  try {
    decoded = decodeURIComponent(raw)
  } catch {
    return
  }
  if (!decoded.startsWith('/')) return
  const queryIndex = decoded.indexOf('?')
  const path = queryIndex >= 0 ? decoded.slice(0, queryIndex) : decoded
  window.history.replaceState(null, '', path)
}

normalizeLegacyHash()

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      component: AppShell,
      children: [
        { path: '', redirect: () => firstAvailablePath() },
        ...webRoutes,
        /**
         * 无权限页注册在内壳下（而不是 none 布局）：
         * 用户仍能看到自己有权访问的菜单，知道自己「只是缺这一个页面的权限」。
         */
        {
          path: 'forbidden',
          name: FORBIDDEN_NAME,
          component: () => import('@/pages/_engine/Forbidden.vue'),
          meta: { title: '无访问权限', breadcrumbs: ['无访问权限'], contentHeader: false },
        },
      ],
    },
    {
      path: '/mobile',
      component: MobileLayout,
      children: mobileRoutes,
    },
    {
      path: '/terminal',
      component: TerminalLayout,
      children: terminalRoutes
        .filter((route) => route.device !== 'screen')
        .map((route) => toNestedRoute(route, '/terminal')),
    },
    {
      path: '/screen',
      component: TerminalLayout,
      children: terminalRoutes
        .filter((route) => route.device === 'screen')
        .map((route) => toNestedRoute(route, '/screen')),
    },
    ...noneRoutes,
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/pages/_engine/NotFound.vue'),
      meta: { title: '页面不存在', contentHeader: false },
    },
  ],
})

router.afterEach((to) => {
  document.title = `${String(to.meta.title ?? '页面')} · ${PRODUCT_NAME}`
})

/**
 * 未登录时统一收口到 SH-01。
 *
 * `ensureLogin()` 是幂等的：开发环境用内置演示账号自动登录（打开即用），
 * 生产环境用刷新令牌续期；两条路都失败才把用户送去登录页，并带上原始地址，
 * 登录成功后原地回跳。`ensureLogin()` 自己内部也有并发合并，这里不会重复登录。
 *
 * 登录之后再过一道**页面级权限**：菜单已经按权限隐藏，这里防守的是手敲 URL、
 * 旧书签、以及「菜单没刷出来但地址栏还能改」的情况。以前这里完全没有权限校验，
 * 任何登录用户都能靠改地址进任何页面。
 */
const PUBLIC_ROUTE_NAMES = new Set(['SH-01', 'not-found', FORBIDDEN_NAME])

/** 页面级权限判断：缺权限就落到 FORBIDDEN，并把「缺哪个码」带过去说明白。 */
function guardPermission(to: RouteLocationNormalized): true | RouteLocationRaw {
  const pageId = String(to.name ?? '')
  // 无 name 的路径（重定向 / 根路径）交给后续路由处理
  if (!pageId) return true
  if (canOpenPage(pageId)) return true
  return {
    name: FORBIDDEN_NAME,
    replace: true,
    query: {
      page: pageId,
      title: String(to.meta.title ?? ''),
      need: permissionForPage(pageId) ?? '',
    },
  }
}

router.beforeEach(async (to) => {
  if (!PUBLIC_ROUTE_NAMES.has(String(to.name ?? ''))) {
    if (!getAccessToken()) {
      try {
        await ensureLogin()
      } catch {
        const target = to.fullPath && to.fullPath !== '/' ? to.fullPath : undefined
        return { name: 'SH-01', query: target ? { redirect: target } : undefined }
      }
    }
  }
  return guardPermission(to)
})

export { moduleRoutes }
export default router
