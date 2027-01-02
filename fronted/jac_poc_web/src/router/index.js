import { createRouter, createWebHashHistory } from 'vue-router';
import { authState, hasPermission } from '@/store/auth';
import { restoreSession } from '@/auth/bootstrap';

/**
 * hash 路由：/#/spc/chart 与旧版深链格式一致，PDF 导出脚本可直接复用。
 * 带子页的视图用可选参数 :sub?，访问父路径时重定向到第一个子页。
 */
const routes = [
  {
    path: '/login',
    component: () => import('@/views/Login.vue'),
    meta: { public: true, title: '登录' },
  },
  {
    path: '/forgot-password',
    component: () => import('@/views/ForgotPassword.vue'),
    meta: { public: true, title: '找回密码' },
  },
  {
    path: '/change-password',
    component: () => import('@/views/ChangePassword.vue'),
    meta: { title: '修改密码' },
  },
  {
    path: '/admin/users',
    component: () => import('@/views/AdminUsers.vue'),
    meta: { title: '账号管理', permission: 'account:manage' },
  },
  {
    path: '/audit/logs',
    component: () => import('@/views/AuditLogs.vue'),
    meta: { title: '安全日志', permission: 'logs:read' },
  },
  { path: '/', redirect: '/overview' },
  { path: '/overview', component: () => import('@/views/Overview.vue') },
  { path: '/datahub', redirect: '/datahub/ingest' },
  // 数据底座已迁到“涂装工艺设备预测性维护”下；旧链接保留并带到新位置
  {
    path: '/datahub/foundation',
    redirect: (to) => ({ path: '/maintenance/foundation', query: to.query }),
  },
  {
    path: '/datahub/:sub', component: () => import('@/views/DataHub.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  { path: '/spc', redirect: '/spc/chart' },
  {
    path: '/spc/:sub', component: () => import('@/views/Spc.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  // 拧紧质量分析：五个子页各自独立组件（与 spc 共用一个壳不同）。
  // 静态段必须写在兜底重定向之前，否则 /tightening/cpk 会被通配吃掉。
  { path: '/tightening', redirect: '/tightening/realtime' },
  { path: '/tightening/realtime', component: () => import('@/views/tightening/Realtime.vue') },
  { path: '/tightening/cpk', component: () => import('@/views/tightening/SpcChart.vue') },
  { path: '/tightening/stats', component: () => import('@/views/tightening/Stats.vue') },
  { path: '/tightening/detail', component: () => import('@/views/tightening/Detail.vue') },
  { path: '/tightening/rootcause', component: () => import('@/views/tightening/RootCause.vue') },
  {
    path: '/tightening/warnings',
    component: () => import('@/views/maintenance/WarningTickets.vue'),
    props: { domain: 'tightening' },
  },
  { path: '/tightening/:sub', redirect: '/tightening/realtime' },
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
  { path: '/blockchain', component: () => import('@/views/blockchain/Blockchain.vue') },
  // 供应商标签：保隆（HW0005）静态报告 + 全量供应商五维画像；旧子页路径统一归位
  { path: '/supplier', redirect: '/supplier/baolong' },
  {
    path: '/supplier/baolong', component: () => import('@/views/Supplier.vue'),
    props: { sub: 'baolong' },
  },
  {
    path: '/supplier/full',
    component: () => import('@/views/supplier/AllSupplierProfile.vue'),
    props: { sub: 'full' },
  },
  { path: '/supplier/:sub', redirect: '/supplier/baolong' },
  { path: '/maintenance', redirect: '/maintenance/workshop' },
  // 静态段必须排在动态段之前；旧 Maintenance.vue 已由四个独立页面替代。
  { path: '/maintenance/workshop', component: () => import('@/views/maintenance/WorkshopHealth.vue') },
  { path: '/maintenance/health', component: () => import('@/views/maintenance/HealthScore.vue') },
  { path: '/maintenance/tsanomaly', component: () => import('@/views/maintenance/TsAnomaly.vue') },
  { path: '/maintenance/warnings', component: () => import('@/views/maintenance/WarningTickets.vue') },
  { path: '/maintenance/foundation', component: () => import('@/views/DataFoundation.vue') },
  { path: '/maintenance/qa/:threadId?', component: () => import('@/views/Ask.vue') },
  { path: '/maintenance/:sub', redirect: '/maintenance/workshop' },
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
  { path: '/vision', redirect: '/vision/detect' },
  {
    path: '/vision/:sub', component: () => import('@/views/Vision.vue'),
    props: (r) => ({ sub: r.params.sub }),
  },
  // 顶层 AI 问答入口；设备维护下的 /maintenance/qa 继续保留，二者共用 Ask.vue
  { path: '/qa/:threadId?', component: () => import('@/views/Ask.vue') },
  { path: '/alarm', component: () => import('@/views/AlarmCenter.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/overview' },
];

const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
});

/** 全局登录守卫：内存无用户时通过 HttpOnly Cookie 恢复会话。 */
router.beforeEach(async (to) => {
  if (to.meta.public) {
    if (to.path === '/login') {
      if (!authState.user) await restoreSession();
      if (authState.user) {
        const raw = typeof to.query.redirect === 'string' ? to.query.redirect : '';
        const redirect = raw.startsWith('/') && !raw.startsWith('//') ? raw : '/overview';
        return {
          path: authState.user.passwordChangeRequired ? '/change-password' : redirect,
        };
      }
    }
    return true;
  }
  if (!authState.user) {
    const user = await restoreSession();
    if (!user) {
      const query = to.fullPath && to.fullPath !== '/overview'
        ? { redirect: to.fullPath }
        : {};
      return { path: '/login', query };
    }
  }
  if (authState.user.passwordChangeRequired && to.path !== '/change-password') {
    return { path: '/change-password' };
  }
  if (to.meta.permission && !hasPermission(to.meta.permission)) {
    return { path: '/overview' };
  }
  return true;
});

export default router;
