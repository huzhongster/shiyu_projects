/**
 * 菜单树与页面标题（对齐《功能点说明 V4》）；路由路径与菜单一一对应。
 *
 * 双语改造后这里**只存 key**（`menu.*` / `title.*` / `sub.*`），
 * 具体文案在 `src/i18n/locales/`。视图渲染时用 `t(m.titleKey)`。
 */
export const MENU = [
  { id: 'overview', icon: '◆', titleKey: 'menu.overview' },
  {
    id: 'datahub', icon: '▣', titleKey: 'menu.datahub', children: [
      { id: 'ingest', titleKey: 'sub.ingest' },
      { id: 'govern', titleKey: 'sub.govern' },
      { id: 'service', titleKey: 'sub.service' },
      { id: 'foundation', titleKey: 'sub.foundation' },
    ],
  },
  {
    id: 'spc', icon: '∿', titleKey: 'menu.spc', children: [
      { id: 'chart', titleKey: 'sub.chart' },
      { id: 'alarm3', titleKey: 'sub.alarm3' },
      { id: 'report', titleKey: 'sub.report' },
    ],
  },
  {
    id: 'rootcause', icon: '◎', titleKey: 'menu.rootcause', children: [
      { id: 'engine', titleKey: 'sub.engine' },
      { id: 'suggest', titleKey: 'sub.suggest' },
    ],
  },
  {
    id: 'trace', icon: '⇄', titleKey: 'menu.trace', children: [
      { id: 'forward', titleKey: 'sub.forward' },
      { id: 'backward', titleKey: 'sub.backward' },
      { id: 'chain', titleKey: 'sub.chain' },
    ],
  },
  {
    id: 'supplier', icon: '⊞', titleKey: 'menu.supplier', children: [
      { id: 'profile', titleKey: 'sub.profile' },
      { id: 'portrait', titleKey: 'sub.portrait' },
      { id: 'risk', titleKey: 'sub.risk' },
      { id: 'spc', titleKey: 'sub.spc' },
    ],
  },
  {
    id: 'maintenance', icon: '✦', titleKey: 'menu.maintenance', children: [
      { id: 'health', titleKey: 'sub.health' },
      { id: 'tsanomaly', titleKey: 'sub.tsanomaly' },
    ],
  },
  { id: 'rectify', icon: '✎', titleKey: 'menu.rectify' },
  {
    id: 'inspect', icon: '⏱', titleKey: 'menu.inspect', children: [
      { id: 'plan', titleKey: 'sub.plan' },
      { id: 'run', titleKey: 'sub.run' },
      { id: 'result', titleKey: 'sub.result' },
    ],
  },
  {
    id: 'knowledge', icon: '❖', titleKey: 'menu.knowledge', children: [
      { id: 'graph', titleKey: 'sub.graph' },
      { id: 'fmea', titleKey: 'sub.fmea' },
    ],
  },
  { id: 'qa', icon: '☰', titleKey: 'menu.qa' },
];

/** 一级页面大标题（与菜单文案略有差异，例如 spc/maintenance） */
export const TITLES = {
  overview: 'title.overview', datahub: 'title.datahub', spc: 'title.spc',
  rootcause: 'title.rootcause', trace: 'title.trace', supplier: 'title.supplier',
  maintenance: 'title.maintenance', rectify: 'title.rectify', knowledge: 'title.knowledge',
  qa: 'title.qa', alarm: 'title.alarm', inspect: 'title.inspect',
};

/** 二级页面标题（面包屑与页面小标题共用） */
export const SUB_TITLES = {
  ingest: 'sub.ingest', govern: 'sub.govern', service: 'sub.service',
  foundation: 'sub.foundation',
  chart: 'sub.chart', alarm3: 'sub.alarm3', report: 'sub.report',
  engine: 'sub.engine', suggest: 'sub.suggest',
  forward: 'sub.forward', backward: 'sub.backward', chain: 'sub.chain',
  profile: 'sub.profile', portrait: 'sub.portrait',
  risk: 'sub.risk', spc: 'sub.spc',
  health: 'sub.health', tsanomaly: 'sub.tsanomaly',
  graph: 'sub.graph', fmea: 'sub.fmea',
  plan: 'sub.plan', run: 'sub.run', result: 'sub.result',
};
