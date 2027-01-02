/**
 * 菜单树与页面标题（对齐《功能点说明 V4》）；路由路径与菜单一一对应。
 *
 * 双语改造后这里**只存 key**（`menu.*` / `title.*` / `sub.*`），
 * 具体文案在 `src/i18n/locales/`。视图渲染时用 `t(m.titleKey)`。
 */
export const MENU = [
  { id: 'overview', icon: '◆', titleKey: 'menu.overview', shortKey: 'menu.short.overview' },
  {
    id: 'datahub', icon: '▣', titleKey: 'menu.datahub', shortKey: 'menu.short.datahub', children: [
      { id: 'ingest', titleKey: 'sub.ingest', shortKey: 'sub.short.ingest' },
      { id: 'govern', titleKey: 'sub.govern', shortKey: 'sub.short.govern' },
      { id: 'service', titleKey: 'sub.service', shortKey: 'sub.short.service' },
    ],
  },
  // 质量分析（SPC/CPK）保留路由与顶部“质量”入口，但不再显示在左侧栏。
  // 拧紧质量分析：数据来自 ToolsNet（SQL Server），与上面的 MES 涂装参数是
  // 两条完全独立的链路，所以单独成组而不是塞进 spc 的子页。
  {
    id: 'tightening', icon: '⚙', titleKey: 'menu.tightening', shortKey: 'menu.short.tightening', children: [
      { id: 'realtime', titleKey: 'sub.realtime', shortKey: 'sub.short.realtime' },
      { id: 'cpk', titleKey: 'sub.cpk', shortKey: 'sub.short.cpk' },
      { id: 'stats', titleKey: 'sub.stats', shortKey: 'sub.short.stats' },
      { id: 'detail', titleKey: 'sub.detail', shortKey: 'sub.short.detail' },
      { id: 'rootcause', titleKey: 'sub.rootcause', shortKey: 'sub.short.rootcause' },
      { id: 'warnings', titleKey: 'sub.warnings', shortKey: 'sub.short.warnings' },
    ],
  },
  // 四维根因分析（/rootcause/*）在左侧栏展示为一级菜单
  {
    id: 'rootcause', icon: '◎', titleKey: 'menu.rootcause', shortKey: 'menu.short.rootcause', children: [
      { id: 'engine', titleKey: 'sub.engine', shortKey: 'sub.short.engine' },
      { id: 'suggest', titleKey: 'sub.suggest', shortKey: 'sub.short.suggest' },
    ],
  },
  {
    id: 'vision', icon: '◉', titleKey: 'menu.vision', shortKey: 'menu.short.vision', children: [
      { id: 'detect', titleKey: 'sub.detect', shortKey: 'sub.short.detect' },
      { id: 'samples', titleKey: 'sub.samples', shortKey: 'sub.short.samples' },
    ],
  },
  {
    id: 'supplier', icon: '⊞', titleKey: 'menu.supplier', shortKey: 'menu.short.supplier', children: [
      { id: 'baolong', titleKey: 'sub.baolong', shortKey: 'sub.short.baolong' },
      // 全量供应商五维画像：从数据库画像快照按公司名称/编码搜索
      { id: 'full', titleKey: 'sub.full', shortKey: 'sub.short.full' },
    ],
  },
  {
    id: 'trace', icon: '⇄', titleKey: 'menu.trace', shortKey: 'menu.short.trace', children: [
      { id: 'forward', titleKey: 'sub.forward', shortKey: 'sub.short.forward' },
      { id: 'backward', titleKey: 'sub.backward', shortKey: 'sub.short.backward' },
      { id: 'chain', titleKey: 'sub.chain', shortKey: 'sub.short.chain' },
    ],
  },
  // 区块链存证（/blockchain）保留路由，不再在左侧栏单独展示一级菜单（由“质量数据存证与追溯”承接）。
  {
    id: 'maintenance', icon: '✦', titleKey: 'menu.maintenance', shortKey: 'menu.short.maintenance', children: [
      { id: 'workshop', titleKey: 'sub.workshop', shortKey: 'sub.short.workshop' },
      { id: 'health', titleKey: 'sub.health', shortKey: 'sub.short.health' },
      { id: 'tsanomaly', titleKey: 'sub.tsanomaly', shortKey: 'sub.short.tsanomaly' },
      { id: 'warnings', titleKey: 'sub.warnings', shortKey: 'sub.short.warnings' },
      { id: 'foundation', titleKey: 'sub.foundation', shortKey: 'sub.short.foundation' },
      { id: 'qa', titleKey: 'sub.qa', shortKey: 'sub.short.qa' },
      // 报警中心页面仍保持 /alarm 独立路由，作为设备维护下的入口标签。
      { id: 'alarm', titleKey: 'menu.alarm', shortKey: 'sub.short.alarm', to: '/alarm' },
    ],
  },
  { id: 'rectify', icon: '✎', titleKey: 'menu.rectify', shortKey: 'menu.short.rectify' },
  {
    id: 'inspect', icon: '⏱', titleKey: 'menu.inspect', shortKey: 'menu.short.inspect', children: [
      { id: 'plan', titleKey: 'sub.plan', shortKey: 'sub.short.plan' },
      { id: 'run', titleKey: 'sub.run', shortKey: 'sub.short.run' },
      { id: 'result', titleKey: 'sub.result', shortKey: 'sub.short.result' },
    ],
  },
  {
    id: 'knowledge', icon: '❖', titleKey: 'menu.knowledge', shortKey: 'menu.short.knowledge', children: [
      { id: 'graph', titleKey: 'sub.graph', shortKey: 'sub.short.graph' },
      { id: 'fmea', titleKey: 'sub.fmea', shortKey: 'sub.short.fmea' },
    ],
  },
  { id: 'qa', icon: '✧', titleKey: 'menu.qa', shortKey: 'menu.short.qa' },
];

/** 一级页面大标题（与菜单文案略有差异，例如 spc/maintenance） */
export const TITLES = {
  overview: 'title.overview', datahub: 'title.datahub', spc: 'title.spc',
  tightening: 'title.tightening',
  rootcause: 'title.rootcause', trace: 'title.trace', blockchain: 'title.blockchain',
  supplier: 'title.supplier',
  maintenance: 'title.maintenance', rectify: 'title.rectify', knowledge: 'title.knowledge',
  qa: 'title.qa', alarm: 'title.alarm', inspect: 'title.inspect',
  vision: 'title.vision',
};

/** 二级页面标题（面包屑与页面小标题共用） */
export const SUB_TITLES = {
  ingest: 'sub.ingest', govern: 'sub.govern', service: 'sub.service',
  foundation: 'sub.foundation',
  chart: 'sub.chart', alarm3: 'sub.alarm3', report: 'sub.report',
  engine: 'sub.engine', suggest: 'sub.suggest',
  forward: 'sub.forward', backward: 'sub.backward', chain: 'sub.chain',
  profile: 'sub.profile', portrait: 'sub.portrait',
  risk: 'sub.risk', spc: 'sub.spc', baolong: 'sub.baolong', full: 'sub.full',
  workshop: 'sub.workshop', health: 'sub.health', tsanomaly: 'sub.tsanomaly',
  warnings: 'sub.warnings', qa: 'sub.qa',
  graph: 'sub.graph', fmea: 'sub.fmea',
  plan: 'sub.plan', run: 'sub.run', result: 'sub.result',
  realtime: 'sub.realtime', cpk: 'sub.cpk', stats: 'sub.stats',
  detail: 'sub.detail', rootcause: 'sub.rootcause',
  detect: 'sub.detect', samples: 'sub.samples',
};
