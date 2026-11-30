import { createRouter, createWebHashHistory } from 'vue-router';
import { MENU_ITEMS } from '@/config/menu';
import { setSelectedMenuPath } from '@/store';

/**
 * 静态路由表 —— **与长城同构**。
 *
 * 长城原实现把页面注册成「后端菜单接口返回的动态路由」，但后端并没有
 * `/api/menus/me/list`，除 `/ask/index` 外所有页面都注册不出来。这里同样
 * 用完全静态的 children 表，与 `config/menu.ts` 的 path 一一对应。
 *
 * 相比长城的三处华翔差异：
 *
 * 1. 智能问答保留华翔自己的整页（`views/ask/index.vue`，SSE + 会话侧栏），
 *    因此多注册一条 `ask/:threadId`：会话 id 进 URL，刷新/分享能回到同一个会话。
 * 2. 旧书签（`#/overview`、`#/live/*`、`#/quality/*`、`#/ops/*`…）统一
 *    **重定向**到新入口，不 404 —— 质量中心已被删除，落到「产线实时数据」。
 * 3. 未知路径落到 `/ask/index`（华翔的默认页），而不是一张 404 白板。
 */

const HOME_ROUTE_NAME = 'home';

const ASK_VIEW = () => import('@/views/ask/index.vue');

const routes = [
  {
    path: '/',
    name: HOME_ROUTE_NAME,
    component: () => import('@/views/Home.vue'),
    redirect: '/ask/index',
    children: [
      { path: 'ask', redirect: '/ask/index' },
      {
        // 「生产运营」标签的内容：智能问答（2026-11-30 与 AI 驾驶舱互换）
        path: 'ask/index',
        name: 'ask',
        component: ASK_VIEW,
        meta: { title: '生产运营' },
      },
      {
        // 会话直达：`#/ask/<threadId>`。静态段 `ask/index` 优先级更高，
        // 所以这条只在第三段是会话 id 时命中。
        path: 'ask/:threadId',
        name: 'ask-thread',
        component: ASK_VIEW,
        meta: { title: '生产运营' },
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
      /* ── AI智能运营驾驶舱（内容为生产运营） ───────────────────
       * 2026-11-30：两个标签内容互换。`/production/index` 卡片墙及计划/停机/质量
       * 子页现在归属「AI智能运营驾驶舱」；`/ask/index` 智能问答归属「生产运营」。
       */
      {
        path: 'production/index',
        name: 'production',
        component: () => import('@/views/production/index.vue'),
        meta: { title: 'AI智能运营驾驶舱' },
      },
      {
        path: 'production/plan',
        name: 'production-plan',
        component: () => import('@/views/production/planAchievement/index.vue'),
        meta: { title: '生产计划达成' },
      },
      {
        path: 'production/downtime',
        name: 'production-downtime',
        component: () => import('@/views/production/downtimeAnalysis/index.vue'),
        meta: { title: '停机智能分析' },
      },
      {
        path: 'production/quality',
        name: 'production-quality',
        component: () => import('@/views/production/quality/index.vue'),
        meta: { title: '质量运营' },
      },
      /* ── 例行化巡检中心 ───────────────────────────────────────
       * 一级入口 `/inspect/plan` + 壳（`views/inspect/index.vue`，负责公共头部
       * KPI 与三个标签页），三个子页是真正的路由。
       *
       * 为什么不像 realtimedata 那样「一条路由 + 内部状态切换」：这三页都带
       * 筛选与分页，走子路由才能在刷新、分享、浏览器前进后退时停在原地
       * （执行台账里点告警会跳到 `/inspect/alarms?alarm=ALM-…`）。
       */
      {
        path: 'inspect',
        name: 'inspect',
        component: () => import('@/views/inspect/index.vue'),
        meta: { title: '例行化巡检中心' },
        children: [
          // 默认页用**子路由的空路径**做重定向，不能把 `redirect` 写在父级：
          // 父级带 `redirect` 时，所有子页跳转都会被它劫持回 `/inspect/plan`
          //（URL 变了、页面不变，看起来就是「标签点不动」）。
          { path: '', redirect: '/inspect/plan' },
          {
            path: 'plan',
            name: 'inspect-plan',
            component: () => import('@/views/inspect/PlanBoard.vue'),
            meta: { title: '巡检计划与调度' },
          },
          {
            path: 'runs',
            name: 'inspect-runs',
            component: () => import('@/views/inspect/RunLedger.vue'),
            meta: { title: '巡检执行台账' },
          },
          {
            path: 'alarms',
            name: 'inspect-alarms',
            component: () => import('@/views/inspect/AlarmBoard.vue'),
            meta: { title: '巡检告警闭环' },
          },
        ],
      },
      {
        // 产线实时数据壳：内部按 item id 切换到 5 个业务子应用
        // （产线总览 / 设备管理 / 过程控制 / 质量检测 / OEE 与停机），
        // 因此不需要为每个子应用单独注册路由。
        path: 'realtimedata',
        name: 'realtimedata',
        component: () => import('@/views/realtimedata/index.vue'),
        meta: { title: '产线实时数据' },
      },
      {
        // 数据底座：设备 / 点位方块网格 + 单点位时序曲线。
        path: 'dataFoundation/index',
        name: 'data-foundation',
        component: () => import('@/views/dataFoundation/index.vue'),
        meta: { title: '数据底座' },
      },

      /* ── 旧入口兼容（华翔上一版的导航结构） ─────────────────────── */
      { path: 'overview', redirect: '/realtimedata' },
      { path: 'live/:sub*', redirect: '/realtimedata' },
      // 质量中心已删除：四个子页并入「产线实时数据 → 过程控制 / 质量检测」
      { path: 'quality/:sub*', redirect: '/realtimedata' },
      { path: 'analysis/:sub*', redirect: '/realtimedata' },
      { path: 'data', redirect: '/dataFoundation/index' },
      { path: 'data/:sub*', redirect: '/dataFoundation/index' },
      { path: 'ops', redirect: '/agentCenter/index' },
      { path: 'ops/usage', redirect: '/agentCenter/index' },
      { path: 'ops/efficiency', redirect: '/core/efficiencyAnalysis/index' },
      { path: 'ops/:sub', redirect: '/agentCenter/index' },
      { path: 'agent/chat', redirect: '/ask/index' },
      { path: 'agent/:sub*', redirect: '/ask/index' },
      { path: 'exports', redirect: '/ask/index' },

      { path: '404', name: 'not-found', component: () => import('@/views/NotFound.vue') },
      { path: ':pathMatch(.*)*', redirect: '/ask/index' },
    ],
  },
];

const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
});

/** 归一化路径：根路径保留 `/`，其它路径去掉尾部斜杠。 */
const normalizeRoutePath = (path) => {
  if (!path) return '/';
  return path.length > 1 ? path.replace(/\/+$/g, '') : path;
};

/** 面包屑/标题所需的菜单名，找不到就用路由 meta.title。 */
const findMenuByPath = (path) => (
  MENU_ITEMS.find((menu) => normalizeRoutePath(menu.path) === normalizeRoutePath(path))
);

const APP_TITLE = '华翔 · 峰梅 MES 数据智能工厂';

/**
 * 懒加载 chunk 失效自愈。
 *
 * 每次 `npm run build` 之后，chunk 文件名里的 hash 就变了。如果浏览器手里还
 * 攥着上一版 `index.html`（或用户没关的老标签页），点菜单时 `import()` 会去抓
 * 一个已经不存在的 js —— 现象就是「框架还在、点哪一页都是空白，问答也没法用、
 * 输入框也没有」。这里只做一件事：整页带时间戳重载**一次**，把新 HTML 拿回来。
 * 用 sessionStorage 打标记，避免真的缺文件时无限刷新。
 */
const CHUNK_RELOAD_KEY = 'chunkReloadAt';

router.onError((error, to) => {
  const message = String(error?.message || error || '');
  const isChunkError = /dynamically imported module|Importing a module script failed|Loading chunk|Failed to fetch/i.test(message);
  if (!isChunkError) return;
  let last = 0;
  try {
    last = Number(sessionStorage.getItem(CHUNK_RELOAD_KEY) || 0);
  } catch {
    last = 0;
  }
  if (Date.now() - last < 15000) return;      // 15s 内只自愈一次，防止死循环
  try {
    sessionStorage.setItem(CHUNK_RELOAD_KEY, String(Date.now()));
  } catch {
    /* 隐私模式下写不了，退化成直接 reload */
  }
  const url = new URL(window.location.href);
  url.searchParams.set('v', String(Date.now()));
  url.hash = to?.fullPath ? `#${to.fullPath}` : url.hash || '#/ask/index';
  window.location.replace(url.toString());
});

router.afterEach((to) => {
  // `/ask/<threadId>`、`/production/{plan,downtime}` 与 `/inspect/{plan,runs,alarms}`
  // 没有对应的菜单项，高亮回落到一级入口，否则顶栏标题会变成空白、侧边栏没有选中项。
  let menuPath = to.path;
  if (to.path.startsWith('/ask')) menuPath = '/ask/index';
  else if (to.path.startsWith('/production')) menuPath = '/production/index';
  else if (to.path.startsWith('/inspect')) menuPath = '/inspect/plan';
  setSelectedMenuPath(menuPath);

  const menu = findMenuByPath(menuPath);
  // 子页的 `meta.title` 比一级菜单名更具体（「生产计划达成」优于「生产运营」），
  // 所以优先用它；没有 meta 时再回落到菜单名。
  const pageTitle = to.meta?.title || menu?.name;
  document.title = pageTitle ? `${pageTitle} · ${APP_TITLE}` : APP_TITLE;
});

export { HOME_ROUTE_NAME };
export default router;
