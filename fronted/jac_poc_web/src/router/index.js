import { createRouter, createWebHashHistory } from 'vue-router';

/**
 * hash 路由：/#/spc/chart 与旧版深链格式一致，PDF 导出脚本可直接复用。
 * 带子页的视图用可选参数 :sub?，访问父路径时重定向到第一个子页。
 */
const routes = [
  { path: '/', redirect: '/overview' },
  { path: '/overview', component: () => import('@/views/Overview.vue') },
  { path: '/datahub', redirect: '/datahub/ingest' },
  // 静态段必须排在 /datahub/:sub 之前，否则 foundation 会被当成子页参数交给 DataHub.vue
  { path: '/datahub/foundation', component: () => import('@/views/DataFoundation.vue') },
  {
    path: '/datahub/:sub', component: () => import('@/views/DataHub.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/spc', redirect: '/spc/chart' },
  {
    path: '/spc/:sub', component: () => import('@/views/Spc.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/rootcause', redirect: '/rootcause/engine' },
  {
    path: '/rootcause/:sub', component: () => import('@/views/RootCause.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/trace', redirect: '/trace/backward' },
  {
    path: '/trace/:sub', component: () => import('@/views/Trace.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/supplier', redirect: '/supplier/profile' },
  {
    path: '/supplier/:sub', component: () => import('@/views/Supplier.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/maintenance', redirect: '/maintenance/health' },
  {
    path: '/maintenance/:sub', component: () => import('@/views/Maintenance.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/rectify', component: () => import('@/views/Rectify.vue') },
  { path: '/inspect', redirect: '/inspect/plan' },
  {
    path: '/inspect/:sub', component: () => import('@/views/Inspect.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/knowledge', redirect: '/knowledge/graph' },
  {
    path: '/knowledge/:sub', component: () => import('@/views/Knowledge.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/qa', component: () => import('@/views/Qa.vue') },
  { path: '/alarm', component: () => import('@/views/AlarmCenter.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/overview' },
];

export default createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
});
