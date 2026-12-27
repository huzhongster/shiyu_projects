/**
 * 面包屑路径解析（纯函数，便于 Node 单测）。
 *
 * 层级：首页 / 一级菜单 / 二级页面；最后一项为当前页，不可点击。
 * 登录、问答全屏页及无标题路由不显示；首页总览显示「首页 / 总览驾驶舱」。
 */
import { MENU, TITLES, SUB_TITLES } from './menu.js';

export const DEFAULT_PATHS = {
  overview: '/overview',
  datahub: '/datahub/ingest',
  spc: '/spc/chart',
  tightening: '/tightening/realtime',
  rootcause: '/rootcause/engine',
  trace: '/trace/backward',
  blockchain: '/blockchain',
  supplier: '/supplier/baolong',
  maintenance: '/maintenance/workshop',
  rectify: '/rectify',
  inspect: '/inspect/plan',
  knowledge: '/knowledge/graph',
  vision: '/vision/detect',
  qa: '/qa',
  alarm: '/alarm',
};

export function isBreadcrumbHidden(view, sub = '') {
  if (!view) return true;
  if (view === 'login') return true;
  if (view === 'qa') return true;
  if (view === 'maintenance' && sub === 'qa') return true;
  return false;
}

export function defaultPathFor(view) {
  if (DEFAULT_PATHS[view]) return DEFAULT_PATHS[view];
  const menu = MENU.find((item) => item.id === view);
  if (!menu) return `/${view}`;
  return menu.children?.length ? `/${menu.id}/${menu.children[0].id}` : `/${menu.id}`;
}

export function buildBreadcrumbs({ view, sub = '' } = {}) {
  if (isBreadcrumbHidden(view, sub)) return [];

  const menu = MENU.find((item) => item.id === view);
  let items;
  if (menu) {
    const parentKey = TITLES[view] || menu.titleKey;
    if (!parentKey) return [];
    items = [
      { key: 'home', labelKey: 'common.home', to: '/overview' },
      { key: view, labelKey: parentKey, to: defaultPathFor(view) },
    ];
    if (sub && SUB_TITLES[sub]) {
      items.push({
        key: `${view}/${sub}`,
        labelKey: SUB_TITLES[sub],
        to: null,
      });
    }
  } else {
    // 独立路由挂在某个一级菜单的子菜单下（例如 /alarm 在设备预测性维护下）
    const nested = MENU.find((item) =>
      (item.children || []).some((child) => child.to === `/${view}` || child.id === view));
    const child = nested?.children?.find((c) => c.to === `/${view}` || c.id === view);
    if (nested && child) {
      items = [
        { key: 'home', labelKey: 'common.home', to: '/overview' },
        {
          key: nested.id,
          labelKey: TITLES[nested.id] || nested.titleKey,
          to: defaultPathFor(nested.id),
        },
        {
          key: child.id,
          labelKey: TITLES[child.id] || child.titleKey,
          to: null,
        },
      ];
    } else {
      // 顶部入口隐藏的一级路由（如 spc）没有实际 MENU 项，仍按 TITLES 生成面包屑
      const parentKey = TITLES[view];
      if (!parentKey) return [];
      items = [
        { key: 'home', labelKey: 'common.home', to: '/overview' },
        { key: view, labelKey: parentKey, to: defaultPathFor(view) },
      ];
      if (sub && SUB_TITLES[sub]) {
        items.push({
          key: `${view}/${sub}`,
          labelKey: SUB_TITLES[sub],
          to: null,
        });
      }
    }
  }

  return items.map((item, index) => {
    const current = index === items.length - 1;
    return {
      ...item,
      to: current ? null : item.to,
      current,
    };
  });
}
