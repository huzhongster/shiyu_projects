import {
  createRouter,
  createWebHashHistory,
  type RouteLocationNormalized,
  type RouteRecordRaw,
} from 'vue-router'
import { MENU_ITEMS } from '@/config/menu'
import { setSelectedMenuPath } from '@/store'

/**
 * 静态路由表。
 *
 * 原实现把页面注册为「后端菜单接口返回的动态路由」，但长城后端
 * **没有** `/api/menus/me/list`，导致除 `/ask/index` 外所有页面都注册不出来。
 * 这里改成完全静态的 children 表，与 `config/menu.ts` 的菜单 path 一一对应。
 */

const HOME_ROUTE_NAME = 'home'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    name: HOME_ROUTE_NAME,
    component: () => import('@/views/Home.vue'),
    redirect: '/ask/index',
    children: [
      {
        // 历史别名：旧链接 `#/ask` 仍能落到欢迎页。
        path: 'ask',
        redirect: '/ask/index',
      },
      {
        path: 'ask/index',
        name: 'ask',
        component: () => import('@/views/ask/index.vue'),
        meta: { title: '智能问答' },
      },
      {
        path: 'agentCenter/index',
        name: 'agent-center',
        component: () => import('@/views/agentCenter/index.vue'),
        meta: { title: 'Agent 用量' },
      },
      {
        path: 'core/efficiencyAnalysis/index',
        name: 'ai-efficiency',
        component: () => import('@/views/core/efficiencyAnalysis/index.vue'),
        meta: { title: 'AI 人效' },
      },
      {
        // 产线实时数据壳：内部按 item id 切换到 4 个业务子应用，
        // 因此不需要为每个子应用单独注册路由。
        path: 'realtimedata',
        name: 'realtimedata',
        component: () => import('@/views/realtimedata/index.vue'),
        meta: { title: '产线实时数据' },
      },
      {
        // 数据底座：设备 / 点位方块网格 + 单点位时序曲线。
        // 二级视图（曲线）由页面内部状态切换，不单独注册路由。
        path: 'dataFoundation/index',
        name: 'data-foundation',
        component: () => import('@/views/dataFoundation/index.vue'),
        meta: { title: '数据底座' },
      },
      {
        path: 'preview/:id',
        name: 'preview',
        component: () => import('@/views/preview.vue'),
      },
      {
        path: '404',
        name: 'not-found',
        component: () => import('@/views/NotFound.vue'),
      },
      {
        path: ':pathMatch(.*)*',
        name: 'route-fallback',
        component: () => import('@/views/NotFound.vue'),
      },
    ],
  },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
})

/** 归一化路径：根路径保留 `/`，其它路径去掉尾部斜杠。 */
const normalizeRoutePath = (path: string) => {
  if (!path) return '/'
  return path.length > 1 ? path.replace(/\/+$/g, '') : path
}

// 面包屑/标题所需的菜单名，找不到就用路由 meta.title。
const findMenuByPath = (path: string) => (
  MENU_ITEMS.find((menu) => normalizeRoutePath(menu.path) === normalizeRoutePath(path))
)

const defaultTitle = '长城压铸 AI'

router.afterEach((to: RouteLocationNormalized) => {
  setSelectedMenuPath(to.path)

  const menu = findMenuByPath(to.path)
  const pageTitle = menu?.name || (to.meta?.title as string | undefined)
  document.title = pageTitle ? `${pageTitle} · ${defaultTitle}` : defaultTitle
})

export { HOME_ROUTE_NAME }
export default router
